"""Exercise the Todo web service with isolated files and loopback HTTP."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import todo
import todo_web


JSON_HEADERS = {"Content-Type": "application/json; charset=utf-8"}


class TodoWebTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_file = self.root / "isolated.json"
        self.web_dir = self.root / "static"
        self.web_dir.mkdir()
        self.server = todo_web.create_server("127.0.0.1", 0, self.data_file, self.web_dir)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        client = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.request(method, path, body=body, headers=headers or {})
            response = client.getresponse()
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            content = response.read()
            if response.getheader("Content-Type") == "application/json; charset=utf-8":
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                if method != "HEAD":
                    content = json.loads(content)
            return response.status, response.headers, content
        finally:
            client.close()

    def assert_json(self, response, status, payload):
        code, headers, body = response
        self.assertEqual(code, status)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(body, payload)

    def create_task(self, title):
        return self.request("POST", "/api/todos", json.dumps({"title": title}), JSON_HEADERS)

    def test_health_and_empty_list_are_read_only(self):
        self.assert_json(self.request("GET", "/health"), 200, {"status": "ok"})
        self.assert_json(self.request("GET", "/api/todos"), 200, {
            "tasks": [], "stats": {"total": 0, "completed": 0, "incomplete": 0},
        })
        self.assertFalse(self.data_file.exists())

    def test_lifecycle_stats_and_compatibility_with_cli_storage(self):
        todo.save(self.data_file, {
            "next_id": 2, "tasks": [{"id": 1, "title": "Existing task", "done": False}],
        })
        task = {"id": 2, "title": "\u6574\u7406\u8bb0\u5f55", "done": False}
        self.assert_json(self.create_task("  " + task["title"] + "  "), 201, task)
        completed = dict(task, done=True)
        self.assert_json(self.request("POST", "/api/todos/2/done"), 200, completed)
        with patch("todo.save", wraps=todo.save) as save:
            self.assert_json(self.request("POST", "/api/todos/2/done"), 200, completed)
            save.assert_not_called()
        self.assert_json(self.request("GET", "/api/todos?refresh=1"), 200, {
            "tasks": [{"id": 1, "title": "Existing task", "done": False}, completed],
            "stats": {"total": 2, "completed": 1, "incomplete": 1},
        })
        self.assert_json(self.request("DELETE", "/api/todos/2"), 200, {
            "deleted": True, "task": completed,
        })
        self.assert_json(self.create_task("Next"), 201, {"id": 3, "title": "Next", "done": False})
        self.assertEqual(todo.load(self.data_file), {
            "next_id": 4,
            "tasks": [
                {"id": 1, "title": "Existing task", "done": False},
                {"id": 3, "title": "Next", "done": False},
            ],
        })

    def test_concurrent_creates_are_serialized(self):
        titles = [f"Task {index}" for index in range(12)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(self.create_task, titles))
        self.assertEqual([code for code, _, _ in responses], [201] * len(titles))
        saved = todo.load(self.data_file)
        self.assertEqual(saved["next_id"], len(titles) + 1)
        self.assertEqual([item["id"] for item in saved["tasks"]], list(range(1, len(titles) + 1)))
        self.assertCountEqual([item["title"] for item in saved["tasks"]], titles)

    def test_bad_titles_and_invalid_json(self):
        for body in (b"{", b"[]", b"null", b"{}", b'{"title":1}', b'{"title":"  "}',
                     b'{"title":"\xff"}', b'{"title":"\\ud800"}', b'{"title":"x","extra":NaN}'):
            with self.subTest(body=body):
                code, headers, payload = self.request("POST", "/api/todos", body, JSON_HEADERS)
                self.assertEqual(code, 400)
                self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
                self.assertEqual(payload.keys(), {"error"})
        self.assertFalse(self.data_file.exists())

    def test_content_length_and_body_size_limit(self):
        for length in ("abc", "-1", "1, 1"):
            with self.subTest(length=length):
                self.assert_json(self.request("POST", "/api/todos", b"{}", {
                    **JSON_HEADERS, "Content-Length": length,
                }), 400, {"error": "invalid Content-Length"})
        task_json = b'{"title":"At limit"}'
        at_limit = task_json.ljust(64 * 1024, b" ")
        self.assert_json(self.request("POST", "/api/todos", at_limit + b" ", JSON_HEADERS), 413, {
            "error": "request body too large",
        })
        self.assertFalse(self.data_file.exists())
        self.assert_json(self.request("POST", "/api/todos", at_limit, JSON_HEADERS), 201, {
            "id": 1, "title": "At limit", "done": False,
        })

    def test_all_writes_reject_cross_origin_headers(self):
        self.assertEqual(self.create_task("Original")[0], 201)
        before = self.data_file.read_bytes()
        port = self.server.server_port
        rejected_headers = (
            {"Origin": "https://untrusted.example"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Referer": "https://untrusted.example/todos"},
            {"Referer": "http://[invalid/todos"},
            {"Host": f"untrusted.example:{port}"},
            {"Origin": f"http://localhost:{port}"},  # HTTPConnection sends 127.0.0.1 as Host.
        )
        mutations = (
            ("POST", "/api/todos", b'{"title":"Blocked"}'),
            ("POST", "/api/todos/1/done", None),
            ("DELETE", "/api/todos/1", None),
        )
        for headers in rejected_headers:
            for method, path, body in mutations:
                with self.subTest(headers=headers, method=method, path=path):
                    self.assert_json(
                        self.request(method, path, body, {**JSON_HEADERS, **headers}),
                        403, {"error": "forbidden origin"},
                    )
                    self.assertEqual(self.data_file.read_bytes(), before)

    def test_duplicate_origin_headers_are_rejected(self):
        self.assertEqual(self.create_task("Original")[0], 201)
        before = self.data_file.read_bytes()
        origin = f"http://127.0.0.1:{self.server.server_port}"
        client = HTTPConnection(*self.server.server_address, timeout=5)
        self.addCleanup(client.close)
        client.putrequest("DELETE", "/api/todos/1")
        client.putheader("Origin", origin)
        client.putheader("Origin", origin)
        client.endheaders()
        response = client.getresponse()
        self.assertEqual(response.status, 403)
        self.assertEqual(json.loads(response.read()), {"error": "forbidden origin"})
        self.assertEqual(self.data_file.read_bytes(), before)

    def test_create_requires_json_media_type(self):
        self.assertEqual(self.create_task("Original")[0], 201)
        before = self.data_file.read_bytes()
        for media_type in (None, "text/plain", "application/x-www-form-urlencoded"):
            with self.subTest(media_type=media_type):
                headers = {} if media_type is None else {"Content-Type": media_type}
                self.assert_json(self.request("POST", "/api/todos", b'{"title":"Blocked"}', headers),
                                 415, {"error": "Content-Type must be application/json"})
                self.assertEqual(self.data_file.read_bytes(), before)

    def test_same_origin_writes_allow_either_loopback_name_with_matching_host(self):
        port = self.server.server_port
        for task_id, host in enumerate(("127.0.0.1", "localhost"), 1):
            with self.subTest(host=host):
                authority = f"{host}:{port}"
                origin = f"http://{authority}"
                headers = {"Host": authority, "Origin": origin, "Sec-Fetch-Site": "Same-Origin"}
                create_headers = {**headers, "Content-Type": "Application/JSON; charset=utf-8"}
                task = {"id": task_id, "title": "Allowed", "done": False}
                self.assert_json(self.request("POST", "/api/todos", b'{"title":"Allowed"}',
                                              create_headers), 201, task)
                completed = dict(task, done=True)
                self.assert_json(self.request("POST", f"/api/todos/{task_id}/done",
                                              headers=headers), 200, completed)
                self.assert_json(self.request("DELETE", f"/api/todos/{task_id}", headers={
                    "Host": authority, "Referer": f"{origin}/", "Sec-Fetch-Site": "none",
                }), 200, {"deleted": True, "task": completed})

    def test_invalid_and_missing_ids(self):
        for method, suffix in (("POST", "/done"), ("DELETE", "")):
            for task_id in ("0", "-1", "abc", "1_0"):
                with self.subTest(method=method, task_id=task_id):
                    self.assert_json(self.request(method, f"/api/todos/{task_id}{suffix}"), 400, {
                        "error": "task ID must be a positive integer",
                    })
            self.assert_json(self.request(method, f"/api/todos/1{suffix}"), 404, {
                "error": "task not found",
            })
        self.assertFalse(self.data_file.exists())

    def test_unsupported_methods_and_unknown_api(self):
        cases = (
            ("POST", "/health", "GET"),
            ("DELETE", "/api/todos", "GET, POST"),
            ("PUT", "/api/todos", "GET, POST"),
            ("OPTIONS", "/api/todos/1/done", "POST"),
            ("GET", "/api/todos/1/done", "POST"),
            ("POST", "/api/todos/1", "DELETE"),
        )
        for method, path, allow in cases:
            with self.subTest(method=method, path=path):
                response = self.request(method, path)
                self.assert_json(response, 405, {"error": "method not allowed"})
                self.assertEqual(response[1]["Allow"], allow)
        status, headers, body = self.request("HEAD", "/health")
        self.assertEqual((status, headers["Allow"], body), (405, "GET", b""))
        for method in ("GET", "PATCH"):
            self.assert_json(self.request(method, "/api/unknown"), 404, {"error": "not found"})

    def test_corrupt_data_is_preserved_by_all_routes(self):
        corrupted = b'{"next_id":1,"tasks":[{"id":1,"title":"wrong","done":false}]}'
        self.data_file.write_bytes(corrupted)
        responses = [
            self.request("GET", "/api/todos"),
            self.create_task("Test"),
            self.request("POST", "/api/todos/1/done"),
            self.request("DELETE", "/api/todos/1"),
        ]
        for status, headers, body in responses:
            self.assertEqual(status, 500)
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(body.keys(), {"error"})
            self.assertNotIn(str(self.data_file), body["error"])
        self.assertEqual(self.data_file.read_bytes(), corrupted)

    def test_io_errors_preserve_original_data(self):
        self.create_task("Original")
        before = self.data_file.read_bytes()
        with patch("todo.load", side_effect=PermissionError("read failure")):
            self.assert_json(self.request("GET", "/api/todos"), 500, {
                "error": "could not read todo data",
            })
        with patch("todo.os.replace", side_effect=PermissionError("write failure")):
            self.assert_json(self.create_task("Unsaved"), 500, {"error": "could not save todo data"})
            self.assert_json(self.request("DELETE", "/api/todos/1"), 500, {
                "error": "could not update todo data",
            })
        self.assertEqual(self.data_file.read_bytes(), before)
        self.assertCountEqual(self.root.iterdir(), [self.data_file, self.web_dir])

    def test_static_files_and_missing_frontend(self):
        self.assert_json(self.request("GET", "/"), 404, {"error": "frontend asset not found"})
        response = self.request("POST", "/")
        self.assert_json(response, 405, {"error": "method not allowed"})
        self.assertEqual(response[1]["Allow"], "GET")
        (self.web_dir / "nested").mkdir()
        assets = (
            ("/", "index.html", "text/html; charset=utf-8"),
            ("/styles.css", "styles.css", "text/css; charset=utf-8"),
            ("/app.js?v=1", "app.js", "application/javascript; charset=utf-8"),
            ("/nested/info%20page.html", "nested/info page.html", "text/html; charset=utf-8"),
        )
        body = "\u6d4b\u8bd5".encode("utf-8")
        for url, file, content_type in assets:
            with self.subTest(url=url):
                (self.web_dir / file).write_bytes(body)
                status, headers, content = self.request("GET", url)
                self.assertEqual((status, headers["Content-Type"], content), (200, content_type, body))
        for path in ("/absent.js", "/nested/"):
            self.assert_json(self.request("GET", path), 404, {"error": "not found"})
        response = self.request("POST", "/app.js")
        self.assert_json(response, 405, {"error": "method not allowed"})
        self.assertEqual(response[1]["Allow"], "GET")

    def test_static_paths_reject_unsafe_names(self):
        for path in ("/../missing.txt", "/%2e%2e/missing.txt", "/bad%00.js",
                     "/folder%5cfile.js", "/folder\\file.js"):
            with self.subTest(path=path):
                self.assert_json(self.request("GET", path), 403, {"error": "forbidden"})

    def test_static_resolved_path_must_stay_in_web_dir(self):
        sibling = self.root / "static-sibling"
        sibling.mkdir()
        (sibling / "fixture.txt").write_text("outside static directory", encoding="utf-8")
        link = self.web_dir / "alias"
        try:
            link.symlink_to(sibling, target_is_directory=True)
        except OSError as exc:
            if os.name != "nt" or exc.winerror != 1314:
                raise
            # A Windows directory junction needs no symlink privilege.
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(sibling)],
                           check=True, capture_output=True)
        self.assert_json(self.request("GET", "/alias/fixture.txt"), 403, {"error": "forbidden"})

    def test_binding_a_live_port_fails(self):
        with self.assertRaises(OSError):
            todo_web.create_server(*self.server.server_address, self.data_file, self.web_dir)


class TodoWebCliTest(unittest.TestCase):
    script = Path(todo_web.__file__).resolve()

    def test_defaults_and_overrides(self):
        self.assertEqual(todo_web.parse_args([]), argparse.Namespace(
            host="127.0.0.1", port=8765, data_file=Path("todos.json"),
        ))
        args = todo_web.parse_args(["--host", "localhost", "--port", "0",
                                    "--data-file", "other tasks.json"])
        self.assertEqual((args.host, args.port, args.data_file),
                         ("localhost", 0, Path("other tasks.json")))
        self.assertEqual(todo_web.parse_args(["--port", "65535"]).port, 65535)
        for port in ("-1", "65536", "abc"):
            with self.subTest(port=port), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exit_result:
                    todo_web.parse_args(["--port", port])
                self.assertEqual(exit_result.exception.code, 2)

    def test_cli_start_reports_actual_port_and_data_path(self):
        with tempfile.TemporaryDirectory() as temp:
            data_file = Path(temp).resolve() / "isolated tasks.json"
            options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
            with subprocess.Popen(
                [sys.executable, "-B", str(self.script), "--port", "0", "--data-file", str(data_file)],
                cwd=temp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", **options,
            ) as process:
                try:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        def read_startup():
                            return process.stdout.readline().rstrip(), process.stdout.readline().rstrip()

                        ready = pool.submit(read_startup)
                        try:
                            line, data_line = ready.result(timeout=5)
                        except TimeoutError:
                            process.kill()
                            raise
                    self.assertRegex(line, r"^Listening on http://127\.0\.0\.1:[1-9][0-9]*$")
                    self.assertEqual(data_line, f"Data file: {data_file}")
                    client = HTTPConnection("127.0.0.1", int(line.rpartition(":")[2]), timeout=5)
                    try:
                        client.connect()
                    finally:
                        client.close()
                    sig = signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM
                    process.send_signal(sig)
                    code = process.wait(timeout=5)
                    stderr = process.stderr.read()
                    self.assertEqual(code, 0, stderr)
                    self.assertEqual(stderr, "")
                    self.assertFalse(data_file.exists())
                finally:
                    if process.poll() is None:
                        process.kill()


if __name__ == "__main__":
    unittest.main()

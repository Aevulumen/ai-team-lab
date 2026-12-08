"""Integration tests for the real Todo Web UI static assets and backend API."""

from http.client import HTTPConnection
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

import todo_web


class TodoWebUIIntegrationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_file = self.root / "webui-integration.json"
        self.server = None
        self.thread = None
        self._start_server()

    def _start_server(self):
        self.server = todo_web.create_server("127.0.0.1", 0, self.data_file)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        self.thread.start()

    def _stop_server(self):
        if self.server is not None:
            self.server.shutdown()
            self.thread.join(timeout=5)
            self.server.server_close()
            self.server = None
            self.thread = None

    def tearDown(self):
        self._stop_server()

    def request(self, method, path, body=None, headers=None):
        client = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.request(method, path, body=body, headers=headers or {})
            response = client.getresponse()
            return response.status, response.headers, response.read()
        finally:
            client.close()

    def test_real_frontend_assets_are_served_without_external_dependencies(self):
        status, headers, html_bytes = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        html = html_bytes.decode("utf-8")
        for marker in (
            'href="/styles.css"',
            'src="/app.js"',
            'id="stat-total"',
            'id="stat-completed"',
            'id="stat-incomplete"',
            'id="todo-form"',
            'id="todo-list"',
            'id="empty-state"',
            'id="feedback-banner"',
        ):
            self.assertIn(marker, html)
        self.assertIsNone(re.search(r'(?:href|src)\s*=\s*["\'](?:https?:)?//', html, re.IGNORECASE))

        status, headers, css_bytes = self.request("GET", "/styles.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/css; charset=utf-8")
        css = css_bytes.decode("utf-8")
        self.assertIn("--paper:", css)
        self.assertIsNone(re.search(r'url\(\s*["\']?(?:https?:)?//|@import\s+["\']?(?:https?:)?//', css, re.IGNORECASE))

        status, headers, js_bytes = self.request("GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/javascript; charset=utf-8")
        js = js_bytes.decode("utf-8")
        self.assertIn("/api/todos", js)
        self.assertIn("/health", js)
        self.assertIn("textContent", js)
        for unsafe_sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(unsafe_sink, js)

    def test_real_web_dir_blocks_path_traversal_to_repo_files(self):
        for path in ("/../todo.py", "/%2e%2e/todo_web.py", "/..\\todo.py"):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 403)
                self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
                self.assertEqual(json.loads(body), {"error": "forbidden"})

    def test_end_to_end_crud_xss_text_and_restart_persistence(self):
        xss_title = '<script>window.__xss=1</script><b>安全渲染校验</b>'
        status, _, body = self.request(
            "POST",
            "/api/todos",
            json.dumps({"title": xss_title}).encode("utf-8"),
            {"Content-Type": "application/json; charset=utf-8"},
        )
        self.assertEqual(status, 201)
        created = json.loads(body)
        self.assertEqual(created, {"id": 1, "title": xss_title, "done": False})

        status, _, body = self.request(
            "POST",
            "/api/todos",
            json.dumps({"title": "第二条任务"}).encode("utf-8"),
            {"Content-Type": "application/json; charset=utf-8"},
        )
        self.assertEqual(status, 201)

        status, _, body = self.request("POST", "/api/todos/1/done")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["done"], True)

        # Restart server against the same isolated data file to verify persistence.
        self._stop_server()
        self._start_server()

        status, _, body = self.request("GET", "/api/todos")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["stats"], {"total": 2, "completed": 1, "incomplete": 1})
        self.assertEqual(payload["tasks"][0]["title"], xss_title)
        self.assertTrue(payload["tasks"][0]["done"])

        status, _, body = self.request("DELETE", "/api/todos/1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["deleted"], True)

        status, _, body = self.request("GET", "/api/todos")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["stats"], {"total": 1, "completed": 0, "incomplete": 1})
        self.assertEqual([t["id"] for t in payload["tasks"]], [2])


if __name__ == "__main__":
    unittest.main()

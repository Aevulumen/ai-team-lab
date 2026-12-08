"""Serve a local Todo web UI and JSON API."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import signal
import socket
import sys
import threading
from urllib.parse import unquote, urlsplit

import todo


DEFAULT_WEB_DIR = Path(__file__).resolve().parent / "web"
JSON_TYPE = "application/json; charset=utf-8"
MAX_BODY_SIZE = 64 * 1024
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}
TASK_ROUTE = re.compile(r"/api/todos/([^/]+)(/done)?")


def reject_json_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


class TodoServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = False

    def __init__(self, address, data_file, web_dir):
        self.data_file = Path(data_file).absolute()
        self.web_dir = Path(web_dir).resolve()
        self.data_lock = threading.Lock()
        super().__init__(address, TodoHandler)

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
        host, port = self.server_address
        self.write_authorities = {f"{host}:{port}"}
        if host == "127.0.0.1":
            self.write_authorities.add(f"localhost:{port}")


class TodoHandler(BaseHTTPRequestHandler):
    timeout = 5

    def _respond(self, status, body, content_type, allow=None):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if content_type == JSON_TYPE:
            self.send_header("Cache-Control", "no-store")
        if allow:
            self.send_header("Allow", allow)
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, payload, allow=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._respond(status, body, JSON_TYPE, allow)

    def _error(self, status, message, allow=None):
        self._json(status, {"error": message}, allow)

    def send_error(self, code, message=None, explain=None):
        if code == 501:  # BaseHTTPRequestHandler has no do_* method for this verb.
            self._dispatch()
        else:
            self._error(code, self.responses[code][0])

    def _dispatch(self):
        raw_path = self.requestline.split()[1].partition("?")[0]
        path = unquote(raw_path)
        for candidate in (raw_path, path):
            if ".." in candidate.split("/") or "\\" in candidate or "\x00" in candidate:
                return self._error(403, "forbidden")

        try:
            if path == "/health":
                if self.command == "GET":
                    return self._json(200, {"status": "ok"})
                return self._error(405, "method not allowed", "GET")
            if path == "/api/todos":
                if self.command == "GET":
                    return self._list_tasks()
                if self.command == "POST":
                    return self._create_task()
                return self._error(405, "method not allowed", "GET, POST")
            if match := TASK_ROUTE.fullmatch(path):
                return self._change_task(*match.groups())
            if path == "/api" or path.startswith("/api/"):
                return self._error(404, "not found")
            return self._serve_static(path)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    do_GET = do_POST = do_DELETE = _dispatch

    def _serve_static(self, path):
        missing = "frontend asset not found" if path == "/" else "not found"
        if path == "/" and self.command != "GET":
            return self._error(405, "method not allowed", "GET")
        try:
            asset = self.server.web_dir / ("index.html" if path == "/" else path.lstrip("/"))
            asset = asset.resolve()
            contained = asset.is_relative_to(self.server.web_dir)
            is_file = contained and asset.is_file()
        except (OSError, RuntimeError):
            return self._error(500, "could not read frontend asset")
        if not contained:
            return self._error(403, "forbidden")
        if not is_file:
            return self._error(404, missing)
        if self.command != "GET":
            return self._error(405, "method not allowed", "GET")
        try:
            body = asset.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            return self._error(404, missing)
        except OSError:
            return self._error(500, "could not read frontend asset")
        content_type = STATIC_TYPES.get(asset.suffix.lower())
        if content_type is None:
            content_type = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
        self._respond(200, body, content_type)

    def _list_tasks(self):
        try:
            with self.server.data_lock:
                tasks = todo.load(self.server.data_file)["tasks"]
        except (ValueError, OSError):
            return self._error(500, "could not read todo data")
        completed = sum(task["done"] for task in tasks)
        stats = {"total": len(tasks), "completed": completed, "incomplete": len(tasks) - completed}
        self._json(200, {"tasks": tasks, "stats": stats})

    def _allows_write(self):
        hosts = self.headers.get_all("Host")
        authorities = self.server.write_authorities
        if hosts is not None:
            if len(hosts) != 1 or hosts[0].lower() not in authorities:
                return False
            authorities = {hosts[0].lower()}
        allowed_origins = {f"http://{authority}" for authority in authorities}

        fetch_sites = self.headers.get_all("Sec-Fetch-Site")
        if fetch_sites is not None and (
            len(fetch_sites) != 1 or fetch_sites[0].lower() not in {"same-origin", "none"}
        ):
            return False

        origins = self.headers.get_all("Origin")
        if origins is not None:
            return len(origins) == 1 and origins[0] in allowed_origins

        referers = self.headers.get_all("Referer")
        if referers is None:
            return True
        if len(referers) != 1:
            return False
        try:
            referer = urlsplit(referers[0])
        except ValueError:
            return False
        return f"{referer.scheme}://{referer.netloc}" in allowed_origins

    def _create_task(self):
        if not self._allows_write():
            return self._error(403, "forbidden origin")
        content_types = self.headers.get_all("Content-Type", [])
        if (len(content_types) != 1
                or content_types[0].partition(";")[0].strip().lower() != "application/json"):
            return self._error(415, "Content-Type must be application/json")
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1
                or not re.fullmatch(r"[0-9]+", lengths[0])):
            return self._error(400, "invalid Content-Length")
        length = lengths[0].lstrip("0") or "0"
        limit = str(MAX_BODY_SIZE)
        if (len(length), length) > (len(limit), limit):
            return self._error(413, "request body too large")

        try:
            size = int(length)
            body = self.rfile.read(size)
            if len(body) != size:
                return self._error(400, "incomplete request body")
            payload = json.loads(
                body.decode("utf-8"), object_pairs_hook=todo.unique_object,
                parse_constant=reject_json_constant,
            )
        except (ValueError, RecursionError, TimeoutError):
            return self._error(400, "invalid JSON body")
        title = payload.get("title") if isinstance(payload, dict) else None
        if not isinstance(title, str) or not (title := title.strip()):
            return self._error(400, "title must be a non-blank string")
        try:
            title.encode("utf-8")
        except UnicodeEncodeError:
            return self._error(400, "title must be valid UTF-8")

        try:
            with self.server.data_lock:
                data = todo.load(self.server.data_file)
                task = {"id": data["next_id"], "title": title, "done": False}
                data["next_id"] += 1
                data["tasks"].append(task)
                todo.save(self.server.data_file, data)
        except (ValueError, OSError):
            return self._error(500, "could not save todo data")
        self._json(201, task)

    def _change_task(self, raw_id, done_route):
        method = "POST" if done_route else "DELETE"
        if self.command != method:
            return self._error(405, "method not allowed", method)
        if not self._allows_write():
            return self._error(403, "forbidden origin")
        try:
            task_id = int(raw_id) if re.fullmatch(r"[0-9]+", raw_id) else 0
        except ValueError:
            task_id = 0
        if task_id <= 0:
            return self._error(400, "task ID must be a positive integer")

        try:
            with self.server.data_lock:
                data = todo.load(self.server.data_file)
                tasks = data["tasks"]
                task = next((item for item in tasks if item["id"] == task_id), None)
                if task is not None:
                    if not done_route:
                        tasks.remove(task)
                        todo.save(self.server.data_file, data)
                    elif not task["done"]:
                        task["done"] = True
                        todo.save(self.server.data_file, data)
        except (ValueError, OSError):
            return self._error(500, "could not update todo data")
        if task is None:
            return self._error(404, "task not found")
        self._json(200, task if done_route else {"deleted": True, "task": task})


def create_server(host, port, data_file, web_dir=None):
    return TodoServer((host, port), data_file, DEFAULT_WEB_DIR if web_dir is None else web_dir)


def parse_args(argv=None):
    def port_number(value):
        try:
            port = int(value)
        except ValueError:
            port = -1
        if not 0 <= port <= 65535:
            raise argparse.ArgumentTypeError("port must be an integer from 0 to 65535")
        return port

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=port_number, default=8765)
    parser.add_argument("--data-file", type=Path, default=Path("todos.json"))
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    stopping = False

    def stop_on_signal(signum, frame):
        nonlocal stopping
        stopping = True

    try:
        with create_server(args.host, args.port, args.data_file) as server:
            server.timeout = 0.5
            stop_signals = [signal.SIGINT, signal.SIGTERM]
            if os.name == "nt":
                stop_signals.append(signal.SIGBREAK)
            previous_handlers = {sig: signal.signal(sig, stop_on_signal) for sig in stop_signals}
            try:
                port = server.server_address[1]
                print(f"Listening on http://{args.host}:{port}", flush=True)
                print(f"Data file: {server.data_file}", flush=True)
                while not stopping:
                    server.handle_request()
            finally:
                for sig, handler in previous_handlers.items():
                    signal.signal(sig, handler)
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"Could not start Todo Web on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

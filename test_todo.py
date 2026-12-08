import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import todo


CLI = Path(__file__).with_name("todo.py").resolve()


class TodoTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "my tasks.json"

    def cli(self, *args, custom=True):
        command = [sys.executable, "-X", "utf8", str(CLI)]
        if custom:
            command.extend(["--file", str(self.path)])
        return subprocess.run(
            [*command, *args], cwd=self.directory, capture_output=True,
            encoding="utf-8", timeout=10
        )

    def successful(self, *args, custom=True):
        result = self.cli(*args, custom=custom)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout.strip()

    def failed(self, message, *args, exit_code=1):
        result = self.cli(*args)
        self.assertEqual(result.returncode, exit_code, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn(message, result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_default_file_and_read_only_empty_list(self):
        path = self.directory / "todos.json"
        self.assertEqual(self.successful("list", custom=False), "No tasks.")
        self.assertFalse(path.exists())
        self.assertEqual(self.successful("add", "First", custom=False), "Added: 1 First")
        self.assertEqual(self.successful("list", custom=False), "[ ] 1 First")
        self.assertTrue(path.is_file())
        self.assertEqual(self.successful("list"), "No tasks.")
        self.assertFalse(self.path.exists())

    def test_task_lifecycle_across_processes(self):
        title = "\u6d4b\u8bd5"
        self.assertEqual(self.successful("add", f" {title} "), f"Added: 1 {title}")
        self.assertEqual(self.successful("list"), f"[ ] 1 {title}")
        self.assertEqual(self.successful("done", "1"), f"Done: 1 {title}")
        self.assertEqual(self.successful("list"), f"[x] 1 {title}")
        original = self.path.read_bytes()
        self.assertIn(title.encode("utf-8"), original)
        self.assertEqual(json.loads(original), {
            "next_id": 2, "tasks": [{"id": 1, "title": title, "done": True}]
        })
        self.assertEqual(self.successful("done", "1"), f"Already done: 1 {title}")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.successful("delete", "1"), f"Deleted: 1 {title}")
        self.assertEqual(self.successful("list"), "No tasks.")
        self.assertEqual(self.successful("add", "Next"), "Added: 2 Next")
        self.assertEqual(self.successful("list"), "[ ] 2 Next")
        self.assertEqual(json.loads(self.path.read_bytes()), {
            "next_id": 3, "tasks": [{"id": 2, "title": "Next", "done": False}]
        })
        self.assertEqual(list(self.directory.iterdir()), [self.path])

    def test_stats_empty_task_list(self):
        original = b'{"next_id":1,"tasks":[]}'
        self.path.write_bytes(original)
        self.assertEqual(self.successful("stats"), "Total: 0, Completed: 0, Incomplete: 0")
        self.assertEqual(self.path.read_bytes(), original)

    def test_stats_mixed_task_list(self):
        original = json.dumps({
            "next_id": 9,
            "tasks": [
                {"id": 1, "title": "First", "done": True},
                {"id": 3, "title": "Second", "done": False},
                {"id": 8, "title": "Third", "done": False},
            ],
        }).encode("utf-8")
        self.path.write_bytes(original)
        self.assertEqual(self.successful("stats"), "Total: 3, Completed: 1, Incomplete: 2")
        self.assertEqual(self.path.read_bytes(), original)

    def test_stats_invalid_json(self):
        original = b'{"next_id":'
        self.path.write_bytes(original)
        self.failed("Error: invalid data file", "stats")
        self.assertEqual(self.path.read_bytes(), original)

    def test_missing_task(self):
        self.failed("task ID 1 not found", "done", "1")
        self.assertFalse(self.path.exists())
        self.successful("add", "First")
        original = self.path.read_bytes()
        self.failed("task ID 2 not found", "delete", "2")
        self.assertEqual(self.path.read_bytes(), original)

    def test_invalid_parameters(self):
        self.failed("title must not be blank", "add", "   ", exit_code=2)
        for command, value in [("done", "0"), ("done", "abc"), ("delete", "-1")]:
            with self.subTest(command=command, value=value):
                self.failed("task ID must be a positive integer", command, value, exit_code=2)
        self.assertFalse(self.path.exists())

    def test_damaged_data_stays_unchanged(self):
        invalid_files = {
            "invalid JSON": b'{"next_id":',
            "invalid UTF-8": b"\xff",
            "invalid top level": b"[]",
            "invalid tasks array": b'{"next_id":1,"tasks":{}}',
            "invalid next ID": b'{"next_id":true,"tasks":[]}',
            "invalid item": b'{"next_id":2,"tasks":[3]}',
            "invalid done field": b'{"next_id":2,"tasks":[{"id":1,"title":"A","done":1}]}',
            "invalid title": b'{"next_id":2,"tasks":[{"id":1,"title":" ","done":false}]}',
            "invalid ID": b'{"next_id":1,"tasks":[{"id":1,"title":"A","done":false}]}',
            "duplicate key": b'{"next_id":1,"next_id":2,"tasks":[]}',
        }
        for label, original in invalid_files.items():
            with self.subTest(file=label):
                self.path.write_bytes(original)
                for args in [("list",), ("add", "New"), ("done", "1"), ("delete", "1")]:
                    self.failed("invalid data file", *args)
                    self.assertEqual(self.path.read_bytes(), original)

    def test_read_error_preserves_data(self):
        original = b'{"next_id":1,"tasks":[]}'
        self.path.write_bytes(original)
        errors = io.StringIO()
        with patch.object(Path, "open", side_effect=PermissionError("read denied")):
            with contextlib.redirect_stderr(errors):
                status = todo.main(["-f", str(self.path), "add", "New"])
        self.assertEqual(status, 1)
        self.assertIn("Error: read denied", errors.getvalue())
        self.assertEqual(self.path.read_bytes(), original)

    def test_failed_replacement_preserves_data_and_cleans_temporary_file(self):
        self.successful("add", "First")
        original = self.path.read_bytes()
        errors = io.StringIO()
        with patch.object(todo.os, "replace", side_effect=PermissionError("replace denied")):
            with contextlib.redirect_stderr(errors):
                status = todo.main(["-f", str(self.path), "add", "New"])
        self.assertEqual(status, 1)
        self.assertIn("Error: replace denied", errors.getvalue())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.directory.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()

"""A command-line todo list backed by a UTF-8 JSON file."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def validate(data):
    if not isinstance(data, dict) or data.keys() != {"next_id", "tasks"}:
        raise ValueError("expected an object with next_id and tasks")
    next_id = data["next_id"]
    if type(next_id) is not int or next_id < 1 or not isinstance(data["tasks"], list):
        raise ValueError("expected a positive integer next_id and a tasks array")

    seen = set()
    for index, task in enumerate(data["tasks"], start=1):
        if not isinstance(task, dict) or task.keys() != {"id", "title", "done"}:
            raise ValueError(f"task {index} must have id, title and done fields")
        task_id = task["id"]
        if type(task_id) is not int or not 0 < task_id < next_id or task_id in seen:
            raise ValueError(f"task {index} has an invalid or duplicate ID")
        title = task["title"]
        if not isinstance(title, str) or not title.strip() or type(task["done"]) is not bool:
            raise ValueError(f"task {index} needs a non-blank title and a boolean done value")
        title.encode("utf-8")
        seen.add(task_id)


def load(path):
    try:
        with path.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=unique_object)
        validate(data)
    except FileNotFoundError:
        # Opening a dangling symlink also raises FileNotFoundError.
        if path.is_symlink():
            raise
        return {"next_id": 1, "tasks": []}
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"invalid data file {str(path)!r}: {exc}") from exc
    return data


def save(path, data):
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temp_path = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def positive_id(value):
    try:
        task_id = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("task ID must be a positive integer") from None
    if task_id < 1:
        raise argparse.ArgumentTypeError("task ID must be a positive integer")
    return task_id


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-f", "--file", type=Path, default=Path("todos.json"),
                        help="data file path (default: ./todos.json)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add", help="add a task").add_argument("title")
    commands.add_parser("list", help="list tasks")
    commands.add_parser("stats", help="show task counts")
    commands.add_parser("done", help="mark a task done").add_argument("id", type=positive_id)
    commands.add_parser("delete", help="delete a task").add_argument("id", type=positive_id)
    args = parser.parse_args(argv)
    if args.command == "add" and not args.title.strip():
        parser.error("task title must not be blank")

    try:
        data = load(args.file)
        tasks = data["tasks"]
        if args.command == "stats":
            total = len(tasks)
            completed = sum(task["done"] for task in tasks)
            print(f"Total: {total}, Completed: {completed}, Incomplete: {total - completed}")
            return 0
        if args.command == "list":
            if not tasks:
                print("No tasks.")
            for task in tasks:
                status = "x" if task["done"] else " "
                print(f"[{status}] {task['id']} {task['title']}")
            return 0

        if args.command == "add":
            task = {"id": data["next_id"], "title": args.title.strip(), "done": False}
            tasks.append(task)
            data["next_id"] += 1
            result = "Added"
        else:
            task = next((task for task in tasks if task["id"] == args.id), None)
            if task is None:
                raise ValueError(f"task ID {args.id} not found")
            if args.command == "done":
                if task["done"]:
                    print(f"Already done: {task['id']} {task['title']}")
                    return 0
                task["done"] = True
                result = "Done"
            else:
                tasks.remove(task)
                result = "Deleted"

        save(args.file, data)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"{result}: {task['id']} {task['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

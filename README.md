# Todo CLI

使用 Python 3 标准库管理本地待办事项。在本项目目录运行以下命令。

```sh
python todo.py add "整理会议纪要"
python todo.py list
python todo.py stats
python todo.py done 1
python todo.py delete 1
```

`add` 输出新任务的 ID 和标题。`list` 用 `[ ]` 和 `[x]` 显示任务状态。删除任务后，新增任务的 ID 继续递增。对已完成的任务再次执行 `done` 会提示其状态并返回成功。

`stats` 依次输出任务总数、已完成数和未完成数，例如 `Total: 3, Completed: 1, Incomplete: 2`。数据文件缺失时三项均为 `0`。该命令只读，不会创建或修改数据文件。

默认数据文件是当前工作目录下的 `todos.json`。使用自定义文件时，将 `--file` 或 `-f` 放在子命令前，并确保其父目录已存在。

```sh
python todo.py --file "work tasks.json" add "发送会议纪要"
python todo.py -f "work tasks.json" list
```

数据使用 UTF-8 JSON 保存。数据文件缺失时，`list` 显示空列表且不会创建文件。写入时先在同一目录生成临时文件，完整写入后再替换数据文件。请依次执行使用同一个文件的写命令。

空白标题、非法 ID、找不到任务、数据损坏或文件读写错误会将提示输出到 stderr，并返回非零退出码。读取失败或数据校验失败时保留原文件。

运行测试会使用临时目录，并通过独立 Python 进程验证命令和持久化。

```sh
python -B -m unittest -v
```

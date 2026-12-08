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

## Todo Web

Todo Web 默认监听 `127.0.0.1:8765`。使用 Python 3.12 或更高版本，并通过
`--data-file` 指定仓库外的专用数据文件。先创建数据文件所在的目录。

```powershell
python -B todo_web.py --host 127.0.0.1 --port 8765 --data-file "$env:TEMP/todo-web-drill/todos.json"
```

在浏览器访问 `http://127.0.0.1:8765/` 即可打开原生 Todo Web UI（`web/index.html`、`web/styles.css`、`web/app.js`），不依赖任何外部 CDN 或第三方框架。

Web UI 支持以下功能：

- 顶部实时服务健康状态指示（`GET /health`）与手动刷新
- 全部、已完成、未完成三项统计卡片与完成率进度条实时更新
- 任务新增、标记完成、删除以及全部/待办/已完成视图筛选
- 页面刷新后自动从本地 JSON 数据文件恢复状态
- 空状态提示、错误反馈横幅及基于 `textContent` 的纯文本安全渲染（不将任务标题解析为 HTML）

同源 API 使用 UTF-8 JSON：

| 请求 | 用途 |
| --- | --- |
| `GET /health` | 检查服务是否响应 |
| `GET /api/todos` | 读取任务和统计 |
| `POST /api/todos` | 发送 `{"title":"待办事项"}` 创建任务，返回 201 |
| `POST /api/todos/<id>/done` | 将指定任务标为已完成 |
| `DELETE /api/todos/<id>` | 删除指定任务 |

本地演练的启动、更新与验收步骤见 [部署规范](docs/ai/DEPLOY.md)。

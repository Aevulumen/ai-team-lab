# Todo Web 本地演练部署

## 1. 部署目标与环境

本项目仅在本机进行部署演练，监听 `127.0.0.1`，默认端口为 `8765`。端口被占用时，改用空闲的本地端口。测试环境和生产环境均不在本项目部署范围内。

## 2. 构建与语法校验

使用 Python 3.12 或更高版本、Python 标准库和原生静态资源。无需安装依赖或构建前端。运行以下命令，将显式编译生成的字节码放在系统临时目录，避免污染主仓库。

```powershell
$oldCachePrefix = $env:PYTHONPYCACHEPREFIX
$env:PYTHONPYCACHEPREFIX = Join-Path ([IO.Path]::GetTempPath()) ("todo-web-pycache-" + [guid]::NewGuid())
try {
    python -B -m py_compile todo.py todo_web.py
    if ($LASTEXITCODE -ne 0) { throw "Python 语法校验失败" }
} finally {
    $env:PYTHONPYCACHEPREFIX = $oldCachePrefix
}
```

## 3. 测试

```powershell
python -B -m unittest discover -v
if ($LASTEXITCODE -ne 0) { throw "测试失败，停止本次演练" }
```

## 4. 启动、停止与更新

获得用户授权后，从已同步且洁净的主仓库 `D:/Projects/ai-team-lab` 启动。禁止从待清理的开发 Worktree 启动。每次演练使用新的仓库外目录保存数据、日志、进程记录和部署前提交记录。运行服务期间，避免让另一个服务进程或 CLI 同时写入同一个数据文件。

```powershell
Set-Location 'D:/Projects/ai-team-lab'
if ((git branch --show-current) -ne 'master' -or (git status --porcelain)) {
    throw "请先确认当前为洁净的主仓库 master"
}
$stableCommit = git rev-parse HEAD
git fetch origin
if ($LASTEXITCODE -ne 0) { throw "同步远程引用失败" }
git merge --ff-only origin/master
if ($LASTEXITCODE -ne 0 -or (git rev-parse HEAD) -ne (git rev-parse origin/master) -or (git status --porcelain)) {
    throw "主仓库必须与 origin/master 同步且保持洁净"
}
$runDir = Join-Path ([IO.Path]::GetTempPath()) ("todo-web-drill-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $runDir | Out-Null
$dataFile = Join-Path $runDir 'todos.json'
$stableCommit | Set-Content -LiteralPath (Join-Path $runDir 'previous-commit.txt')
$port = 8765
if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
    throw "端口 $port 已占用，请修改端口后重新检查"
}
```

在主仓库完成第 2、3 节验证后，从以下两种方式中选择一种启动。前台运行时，在服务自身的终端按 `Ctrl+C` 触发优雅停止。

```powershell
python -B todo_web.py --host 127.0.0.1 --port $port --data-file $dataFile
```

后台运行时，记录启动的 PID 和启动时间，标准输出包含实际监听 URL 和数据文件路径。

```powershell
$pythonExe = (Get-Command python -CommandType Application).Source
$proc = Start-Process -FilePath $pythonExe -WorkingDirectory 'D:/Projects/ai-team-lab' `
    -ArgumentList "-B todo_web.py --host 127.0.0.1 --port $port --data-file `"$dataFile`"" `
    -RedirectStandardOutput (Join-Path $runDir 'stdout.log') `
    -RedirectStandardError (Join-Path $runDir 'stderr.log') -WindowStyle Hidden -PassThru
$pidFile = Join-Path $runDir 'process.json'
@{ Id = $proc.Id; Started = [string]$proc.StartTime.ToFileTimeUtc(); Port = $port } |
    ConvertTo-Json | Set-Content -LiteralPath $pidFile
```

后台按 PID 停止前核验启动时间，防止 PID 被复用。Windows 的 `Stop-Process` 会直接终止进程，正常演练优先在前台使用 `Ctrl+C`。后台正常停止前先结束发往该服务的请求。

```powershell
$record = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
$running = Get-Process -Id $record.Id -ErrorAction SilentlyContinue
if ($running) {
    if ([string]$running.StartTime.ToFileTimeUtc() -ne $record.Started) {
        throw "PID 已被复用，停止操作已取消"
    }
    Stop-Process -InputObject $running -ErrorAction Stop
    Wait-Process -InputObject $running -Timeout 10 -ErrorAction Stop
}
```

更新时先停止本次演练进程并确认其已退出。在主仓库重新执行本节的同步步骤，记录更新前的稳定提交。执行 `git fetch origin` 和 `git merge --ff-only origin/master`，完成语法校验及测试后再启动并重做健康检查。若更新中断，保留原数据和日志。

## 5. 健康检查与验收

在 PowerShell 中用实际端口执行以下检查。若采用后台启动，再将监听记录的 `OwningProcess` 与 `process.json` 中的 `Id` 核对；前台启动可在另一个终端执行检查。服务进程启动只是验收的第一步，全部探针通过后才算部署成功。

```powershell
$port = 8765  # 若使用其他端口，填写启动时记录的实际端口
$listener = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
if ($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') {
    throw "监听地址或端口不符合要求"
}
$listener | Select-Object LocalAddress, LocalPort, OwningProcess

$base = "http://127.0.0.1:$port"
$health = Invoke-WebRequest -UseBasicParsing "$base/health" -TimeoutSec 5
if ($health.StatusCode -ne 200 -or ($health.Content | ConvertFrom-Json).status -ne 'ok') {
    throw 'GET /health 必须返回 200 和 {"status":"ok"}'
}
$homePage = Invoke-WebRequest -UseBasicParsing "$base/" -TimeoutSec 5
if ($homePage.StatusCode -ne 200 -or $homePage.Headers['Content-Type'] -notlike 'text/html*') {
    throw "首页检查失败"
}
$initial = Invoke-RestMethod "$base/api/todos" -TimeoutSec 5
$created = Invoke-WebRequest -UseBasicParsing -Method Post "$base/api/todos" -TimeoutSec 5 `
    -ContentType 'application/json; charset=utf-8' -Body '{"title":"Deployment probe"}'
$task = $created.Content | ConvertFrom-Json
if ($created.StatusCode -ne 201 -or $task.id -le 0 -or $task.done -cne $false) {
    throw "创建探针任务失败"
}
$done = Invoke-RestMethod -Method Post "$base/api/todos/$($task.id)/done" -TimeoutSec 5
$listed = Invoke-RestMethod "$base/api/todos" -TimeoutSec 5
$found = $listed.tasks | Where-Object { $_.id -eq $task.id }
if ($done.done -cne $true -or $found.done -cne $true -or
    $listed.stats.completed -ne ($initial.stats.completed + 1)) {
    throw "完成、列表或统计检查失败"
}
$deleted = Invoke-RestMethod -Method Delete "$base/api/todos/$($task.id)" -TimeoutSec 5
$final = Invoke-RestMethod "$base/api/todos" -TimeoutSec 5
if ($deleted.deleted -cne $true -or $deleted.task.id -ne $task.id -or
    $final.stats.total -ne $initial.stats.total -or
    ($final.tasks | Where-Object { $_.id -eq $task.id })) {
    throw "删除探针任务后校验失败"
}
```

## 6. 失败处理与回滚

- 端口冲突时用 `Get-NetTCPConnection -State Listen -LocalPort $port` 查看占用情况，换用空闲本地端口，并用新端口重做验证。只停止本次启动且身份已核验的进程。
- 健康检查失败时立即停止本次启动的服务。保存实际端口、HTTP 状态、响应体、启动提交和标准错误日志。若首页返回 `404`，检查待部署提交是否包含前端资源。
- API 返回数据文件错误时，保留损坏文件原样并停止对该文件的写入尝试。备份原始文件，排查格式或文件权限。重新演练时可指定新的隔离数据文件。
- 更新后探针失败且短时间内无法恢复时，以 `previous-commit.txt` 中记录的已知稳定提交为回滚锚点。获得回滚授权并确认主仓库洁净后，可在同一主仓库用 `git switch --detach <稳定提交>` 临时切换，保留 `master` 的分支指针。确认该提交具备所需 Web 功能，再重新执行校验并使用隔离数据重做探针。下次正常更新前先停止服务，再在洁净主仓库执行 `git switch master`。

## 7. 权限与用户授权

本地演练部署须获用户明确授权。禁止默认绑定 `0.0.0.0`，禁止通过防火墙放行、端口转发或其他方式对外网暴露服务。使用仓库外的专用演练数据，禁止污染主仓库工作区或已有 Todo 文件。禁止未经授权执行测试环境或生产环境部署，或终止无关进程。

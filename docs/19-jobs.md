# SH-02 会话后台任务

在 macOS Build 和 workspace 模式中启用 Shell。任务 ID 仅在本次会话有效，最多八项。切换权限模式、停用 Shell 或正常退出时，Yoke 终止该会话的进程组。后台默认超时 1800 秒，可使用 `[shell]` 下的 `background_timeout` 修改。

| 用户命令 | 模型工具 | 用途 |
|---|---|---|
| `/jobs` | `process_list` | 查看 ID、状态、启动时长和服务 URL |
| `/jobs logs ID` | `process_logs` | 查看两条流各自最后 1400 个字符，不消费增量输出 |
| `/jobs wait ID` | `process_wait` | 最多等待 5 秒，返回状态及日志，未结束可再次等待 |
| `/jobs stop ID` | `process_stop` | 终止进程组，释放 ID。已退出的任务也可以这样回收 |

`process_start` 启动离线命令。`process_poll` 获取增量输出，消费一次终态后 ID 失效。`process_write` 可发送标准输入。等待与查看无需新增审批，启动、写入和模型请求停止仍需审批。

## 预览 Python Web 应用

例如在工作区保存 `main.py`，导出 WSGI 函数 `application(environ, start_response)`，让 Yoke 启动预览并用浏览器核对标题。模型调用 `process_serve(app="main:application", port=0)` 会分配空闲端口，也可指定 1024–65535。首次返回仅代表进程已启动，请检查日志中的 WSGI ready 和实际网页内容。

父进程将只绑定 127.0.0.1 的监听套接字交给受限子进程。服务沿用离线 Shell 的文件权限，不允许新增网络绑定和外连。用户审批后本机其他进程也能访问预览，请避免展示私密数据。此服务只用于本地开发，验收后及时停止，并确认该端口已关闭。

## 意外退出

后台命令和 WSGI 服务各自拥有独立进程组。启动器在组内创建监视进程，仅 Yoke 持有监视管道的写端。若 Yoke 遭强制终止，监视进程读到 EOF 后清理专用临时目录，并终止自己所在的进程组。常规退出与主动停止仍由 Yoke 回收。这项保护适用于组内进程，不承诺回收自行脱离进程组的程序。

使用 `YOKE_SHELL_TEST=1 python -m pytest -q tests/test_jobs.py` 可验证。强杀用例分别启动长时命令和本地服务，确认服务已响应后强制结束测试父进程，检查两个 PID 消失、临时目录移除、端口无法再连接。

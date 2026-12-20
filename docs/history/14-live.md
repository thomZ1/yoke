# 独立工作流真机验收

macOS，设计 f4b1734，实现 eea8045。用户指定网关的 gpt-6.1-terra low 在检查、yoke run、流式请求中均为 503，返回 model_not_found。经用户确认，本轮实际任务使用同网关 gpt-6.3-astra low。普通启动用现有配置，隔离测试用独立临时配置和 --standalone，未使用 Codex 推理或 Computer Use MCP 驱动 Yoke。

**可视验收受阻。** 已打开专用 Terminal.app，验收侧 Computer Use 因应用安全限制拒绝操作该终端。下列界面观察均来自真实 Yoke 进程的 PTY。不能据此确认 Terminal.app 的颜色、实际焦点和退出后的画面。表中结果仅指列出的链路，不代表全场景通过。

| 地图 ID | 首试、复验及独立证据 | 结论 |
|---|---|---|
| UI-01、MOD-03、POL-01 | 直接启动 yoke，/status、斜杠菜单、下箭头、Esc、Tab 切 Plan 再回 Build，/computer 显示观察授权 0，/effort low 底栏从 high 切换到 low。自然语言要求把 sample.txt 的 blue 改为 green 并报告 id.txt 编号。首次拒绝后磁盘未变。验收脚本最初误按 JSON 读审批，改为检查屏幕中的文件名及增删行后重跑。批准后磁盘逐字匹配，随机编号正确，实际调用 edit_file 和 file_diff，/exit 退出码 0。 | PTY 成功，可视受阻 |
| FILE-02 | 临时 Python 项目 add 误用减法。首次已完成修复，后续统计串入另一会话，按 session_id 隔离后重测。实测 shell 退出 1 → read_file → 批准 apply_patch → shell 退出 0 → file_diff，6 步约 31 秒。再批准 rollback_file，外部按字节确认恢复。 | 真实任务成功，明确要求工具 |
| CTX-03、CTX-04 | 父子 AGENTS 各放一个随机码，/memory add 第三个。/compact 后 /fork，新分支返回三个码。新进程恢复原会话仍可读记忆。清空记忆并删除两份测试快照。 | 真实任务成功 |
| AGT-01 | 明确委派两个子任务，分别读两份随机文件。两次 agent.start 均早于第一条 agent.end，父回答包含两个码。单支失败、取消、禁止递归与写入另见独立测试。 | 只读并发成功 |
| EXT-01 | 真实 Python 插件记录启动、工具前后、错误、结束。指定 clock_now 前置退出 2，工具被拒，记录顺序为启动、前置、错误、结束。 | 真实拦截成功 |
| MAC-03 授权、诊断 | 用户开启两项系统授权，签名 Helper 返回辅助功能、录屏和模拟输入均为真。系统设置首次启动后窗口丢失，复测系统返回 Launch failed / Operation already in progress。改为 computer_apps 直接读取权限，真实自然语言请求触发工具并完成，另用 Helper 状态独立核对。 | 权限查询成功，系统设置页面读取受阻 |
| MAC-03 计算器 | 首次窗口关闭，重新启动后清零使控件引用变化。按新控件标签审批，从已输入的 1 继续完成 (128+256)×3。AX 独立读到 1,152，模型返回一致。另验证单窗截图有数据。 | 需引导，未验证所有鼠标动作 |
| WEB-01、MAC-03 文本编辑 | 搜索 Python docs pathlib，将带随机码的中文摘要写入专用 TextEdit。首次 AX 有结果但磁盘尚未更新，Cmd+S 遇到旧帧。稍后磁盘确有标记。将保存后的字节复制到新临时目录，通过 computer_open_item 打开，首次观察未获批准，限定新窗口和结构化读取后重试，模型正确返回编号，AX 复核一致。 | 写入和副本读回成功，原文件显式保存关闭重开未完整验证 |
| MAC-03 Finder | 首次焦点变化阻止新建。复测打开空工作区，批准 Cmd+Shift+N，磁盘出现未命名文件夹。输入名称时 stale_frame，未完成改名。 | 部分失败。下轮优先复测焦点变化、重命名及旧帧拒绝，不能放松窗口校验或自动重放输入 |

## 回归和收尾

独立验收 Agent [16 个用例](14-qa.md)已纳入全量测试。开启 Shell、Playwright MCP 和回环测试后 386 项通过、16 项跳过、42 个子测试通过。首轮三个失败涉及老会话兼容和名单外应用错误分类，修复后复验。Ruff 检查与格式检查通过。跳过覆盖旧计算器 AX、三个 DraftPad、ChatGPT 直连及搜索、两个 Codex 实测、DeepSeek、Brave、OpenAI Responses、Docker 实验室及两个视觉任务、本地模型与 PyPI 安装。没有把这些路径算作 Astra 实测。

验收侧另用 Computer Use 核验三个测试文档的窗口标题和随机码并关闭，Helper 确认原窗口 ID 消失。清理临时项目、测试配置及标记文件。因终端操作受限，专用空终端窗口可能仍在。保留用户授权的 YokeControl 和用户配置，未更改默认模型强度。没有启动 Qwen 服务。地图更新包含上述 ID、失败条件和后续任务。

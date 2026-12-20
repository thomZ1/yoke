# macOS 独立控制

## 默认桌面 MCP

安装 Cua Driver 和 Yoke 的 macos 依赖，授予 Cua Driver 设备控制和录屏权限。使用原始系统 HOME，直接启动 `yoke`，在 Build + workspace 下输入 `/computer`。本轮真机默认显示 task 和 15 个工具。指定窗口时隐藏两项剪贴板工具，工具数还取决于驱动版本。没有驱动时仍可使用其他功能。显式 MCP 配置优先，旧的 [静态白名单](../examples/cua.toml) 继续逐次审批。自定义配置要使用新机制，请写 `[computer]` 下的 `driver = "cua"` 并省略同名 MCP。非交互和 JSON 模式拒绝动态桌面访问。

## 任务授权

例如“把访达窗口 Test 下的文件名写到文本编辑已经打开的 notes.txt，替换全文并核对”。一次申请可包含 1–8 个应用。核对应用标识和能力再按 Y，N 或回车拒绝。模型可能分开申请。窗口标题、控件和截图可能发送给模型。按 Esc 可中断运行中的任务，审批框中的 Esc 表示拒绝。中断无法撤回已经发给驱动的动作。

| 命令 | 行为 |
|---|---|
| `/computer apps Calculator` | 按应用名或 Bundle ID 的一部分查找，最多显示 8 个结果 |
| `/computer mode` | 方向键和回车选择。切换时清空临时授权 |
| `/computer mode task` | 默认。一次用户消息结束即收回临时授权 |
| `/computer mode session` | 同一会话内复用，切换模型重建会话需重新授权 |
| `/computer mode always` | 每个实际动作和观察都确认 |
| `/computer mode auto` | 自动复用明确保存的授权。未保存的应用仍按任务询问 |
| `/computer permissions` | 查看临时、持久、禁止和上限 |
| `/computer allow Calculator control` | 预授权下一次任务，session 下用于本会话。省略能力时仅观察 |
| `/computer deny Calculator` 或 `/computer revoke Calculator` | 禁止此应用至本会话结束 |
| `/computer save Calculator observe` | 保存到用户配置。可选 observe、navigate、control 或 deny |
| `/computer forget Calculator` | 删除该应用的保存和临时规则。用户显式配置的能力上限请直接编辑配置 |
| Ctrl+G 或 `/computer takeover` | 立即接管并禁用桌面，切换对话和模型后保持。用 `/computer resume` 清空临时授权并交还 |
| `/computer stop` | 运行时取消当前任务。已送达的动作需重新核实 |
| `/computer revoke` | 本会话停用桌面 MCP，`/mcp computer-use` 可重新启用，不修改 macOS 系统授权 |

## 可选用户配置

```toml
[computer]
driver = "cua"
approval = "task"
max_actions = 100
task_timeout_sec = 600

[computer.apps."com.apple.calculator"]
access = "observe"
approval = "always_allow"
```

这里保存的只读权限在 auto 下自动生效，在其他模式下仍限制最高权限。应用项省略 approval 时只设上限。临时测试可在 `[computer.windows]` 下按 Bundle ID 指定正整数窗口号。设置后仅允许这些应用及指定窗口，禁止启动；窗口号不能跨重启复用。

- observe 可列出授权应用的窗口并观察首个目标窗口。navigate 增加方向键和有限的导航控件。control 还允许无启动参数地打开应用、编辑已观察的普通多行文本框、在已编辑的首窗保存。快捷键可能临时把目标切到前台。
- 同应用其他窗口、无法确定后果的点击、快捷键、敏感交互仍会触发单独确认或拒绝。检查锁定进程和窗口、单次快照、操作后核验。只在声明并观察到预期结果时记录核验成功。显式发送前请核对目标，模型可能误判。
- 仅查找常规应用安装目录及 Utilities。签名无法验证或身份不唯一时拒绝。已知终端、系统权限工具和密码管理器等受限，常见浏览器仅观察，网页任务优先浏览器 MCP。内置风险列表无法覆盖所有第三方应用，涉及支付、交易或私密数据请自行设置 deny。不能把图形界面当作文件沙箱。
- 动态桌面会话使用同用户进程锁，首次实际动作获取，任务结束释放。预算从首次实际调用开始，超限阻止下次调用。模型自身也有步数与工具次数上限。审计位于 `~/.local/state/yoke/events.jsonl`，按 session_id 和 turn_id 关联审批和动作。

### 窗口动作

- 开启视觉模型后，`get_window_state` 的 `visual_only=true` 仅发送窗口图像、进程与窗口编号和像素尺寸。图中仍可能含敏感内容。点击、滚动和拖拽使用窗口截图像素，左上角为原点。拖拽两端均须在图内。移动、缩放窗口后重新观察。真实双屏尚未验收。
- 滚动可复用导航授权。拖拽和调用菜单需要 control 和额外确认。全局剪贴板只允许纯文本，每次单独审批，读会把内容发送给模型，写会覆盖原内容。指定窗口或静态白名单时不提供这两个工具。
- 普通文件、Shell、MCP 和子代理共享 Policy 的可见性与审批检查。Shell 的 T 只在当前用户轮次复用同一命令，A 可在会话中复用。用 `/permissions revoke` 清除临时授权。应用保存规则不会授权任意文件改写或其他 MCP 工具。

参见[真机桌面复测](19-qa.md)、[授权实测](18-desktop-grants.md)和[上一轮多窗口核验](17-desktop-recovery.md)。

## 显式启用旧版 AX 适配器

若仍要使用旧版 AX，设置 `[computer]` 下的 `enabled=true`、`local_apps=true` 和 `app="TextEdit"`。

Yoke 直接使用 macOS 原生接口。模型可以来自独立的兼容端点，结构化观察不需要视觉模型和宿主桌面插件。若使用订阅或网络模型，批准读取的内容会发送给当前模型。请用可丢弃的测试窗口，勿打开含私密信息的文档。命名会话还可能将截图和读数写入本地存档。

## 启用与诊断

在 Yoke 虚拟环境安装 `python -m pip install -e '.[macos]'`。在 `yoke doctor` 和终端 `/status` 查看实际可用条件。用 `/tools` 查看模型此刻可见的工具。Build + workspace 下可逐次审批操作，Plan、read-only、strict 或关闭 computer 插件会挡住电脑工具。工具已列出仅代表适配器已注册。

| 条件 | 用途 |
| --- | --- |
| ax_backend | 可导入 PyObjC ApplicationServices。 |
| accessibility | 当前运行进程具有辅助功能信任，用于读取控件和发送 AX 动作。 |
| screen_capture | 允许截取 TextEdit 窗口画面。 |
| post_event | 允许向已核对的 TextEdit 进程投递按键和鼠标事件。 |

普通预检不触发系统授权。只在需要时，从运行 Yoke 的同一个终端执行 `yoke doctor --request-ax` 发起系统提示。CLI 通常不对应独立的 Yoke.app，不需要寻找项目文件授权。在这台 macOS 27.2.1 上进入“系统设置 → 隐私与安全性 → 设备控制和数据访问”，允许实际启动 Yoke 的应用，例如“终端”。按提示重开该应用，再运行 `yoke doctor`，检查 accessibility 是否为 true。AX 控件操作不要求打开“录屏与系统录音”。[Apple 的权限变更说明](https://developer.apple.com/news/?id=oqng0zjk)和[中文名称对照](https://learn.microsoft.com/zh-cn/purview/endpoint-dlp-macos-27-changes)可供核对。

不同启动环境的结果可能不同。工具不会复制宿主的会话授权，也不会自动切换到全屏截图。

## 结构化路径

[macos.py](../yoke/macos.py) 只检查系统路径下的 Calculator 与 TextEdit，校验 bundle ID 和可见窗口数量。`computer_app_status` 查看是否运行，`computer_open_app` 通过固定应用路径在后台启动并检查进程。这两项操作不读取窗口内容。

[ax.py](../yoke/ax.py) 使用 [Apple Accessibility](https://developer.apple.com/documentation/applicationservices/1462085-axuielementcopyattributevalue) 读取标准窗口及受限控件。扫描最多 240 个节点，嵌套深度到 12 层，最多输出 40 个控件。跳过标为安全输入的控件、未知容器、菜单和工具栏。窗口不唯一、有对话框、控件不可识别或未授权时停止。不支持跨任意应用执行脚本、快捷键或保存文件。

| 工具 | 可批准的范围 |
| --- | --- |
| computer_ax_read | 只返回当前读数或未命名文本区前 200 字符。不会提供控件引用，并清除上一帧。适合只需要读数的任务。 |
| computer_ax_observe | 检查 Calculator 的可识别数字、运算键与数字读数，或 TextEdit 未命名文档中唯一文本区的前 200 字符。返回临时 frame_id 和控件 ref。 |
| computer_ax_press | 仅对本帧标记为 press 的 Calculator 键执行 AXPress。 |
| computer_ax_fill | 仅在空白、可写、未命名的 TextEdit 文本区内设置 1 至 200 个可打印字符。遇到已有内容、文件路径或无法判断文档属性时拒绝。 |

观察与动作分别审批。动作引用 90 秒内有效，只能提交一次。提交前重取快照，比对进程、窗口、位置、控件引用与可见读数，变化则要求重新观察。提交后重新批准观察并核对结果。系统没有提供将快照校验与操作合并为原子步骤的机制。收到未知结果时请先检查实际内容，勿盲目重试。

## 原生草稿测试窗口

[DraftPad](../tests/DraftPad.swift) 是可丢弃的 AppKit 测试窗口，保留在测试目录中。Docker 的 `--desktop lab` 仍独立运行。

## 可选视觉路径

当已启用带图像输入的路由时，可用 `computer_observe` 按 ID 截取单个 TextEdit 窗口。截图可能包含文档内容、窗口标题和控件。单帧允许一次 `computer_click`、`computer_type` 或 `computer_key`，操作前复查窗口和像素。坐标以图像左上角为原点。文本限 200 个可打印字符，按键只开放 Tab 与方向键。光标闪烁会导致校验失败。系统可能忽略后台事件，结果仍需重新观察。此路径按窗口检查，无法保证输入焦点一定落在文档正文，请只在空白测试窗口使用。

## 验收

- 系统计算器只保留一个已清零的普通窗口，关闭历史面板。向 Yoke 发送“仅用 AX 观察计算器，确认读数为 0 才按一次 7，重新观察后报出屏幕读数”。依次核对观察、按键和回读审批。另有显式测试 `YOKE_AX_TEST=1 python -m pytest -q tests/test_ax.py -k live`，它会直接调用驱动并尝试按一次数字 7，仅在愿意修改当前计算器读数时执行。
- TextEdit 只保留一个全新空白文档。让 Yoke 用 AX 填入临时短语并回读，禁止保存。拒绝操作时应无输入。审批时主动移动窗口，旧引用应无法执行。观察到已有文本后再次要求填入，旧文本不可覆盖。
- 常规测试 `python -m pytest -q tests/test_ax.py tests/test_macos.py` 使用合成窗口和控件验证安全边界。实测记录见[验收故事](08-macos-stories.md)。无权限时，能验证拒绝路径以及自有测试窗口的行为，不能据此认定跨应用写入已通过。

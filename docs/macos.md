# macOS 独立控制

## 默认桌面 MCP

安装 Cua Driver 和 Yoke 的 macos 依赖。使用系统账户原始 HOME 且无显式桌面配置时，默认聊天入口从 /Applications/CuaDriver.app 启动受限 MCP。只允许文本编辑和访达。打开目标窗口后再用 `/computer`、`/tools` 确认，核对每次审批。窗口内容可发送给模型。缺少驱动时其余工具仍可用，不会自动借用终端权限。

按[示例](../examples/cua.toml)自定义应用标识和工具。迁移时替换旧的 `[computer]` 与同名 MCP 表。显式禁用 `[mcp_servers.computer-use]` 会阻止自动发现。`/computer revoke` 仅禁用当前会话。系统权限由 Cua Driver 单独持有，在系统设置中管理。

窗口快捷键若标明 foreground，批准后目标窗口可能临时切到前台。请先核对应用、窗口和按键。操作支持 `expect` 时可声明期望的控件值、窗口关闭或指定应用新窗口的准确标题。后续读取单独审批。收到 `unknown_effect` 时先核查，避免重复执行。控件树中的值无法证明文件已落盘。详见[多窗口实测](17-desktop-recovery.md)。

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

# YokeControl 独立电脑控制

YokeControl 是可选的原生窗口执行器，适用于 macOS 14 以上且已安装 Xcode Command Line Tools 的机器。Python 负责应用范围、审批和会话。Swift 应用通过 Apple AX 读取控件，用 ScreenCaptureKit 获取单个窗口画面，向指定进程投递按键和鼠标事件。它不需要 Codex 会话、订阅或托管 MCP。

## 安装和授权

从旧版本升级时运行一次下方 build，新的签名应用名为 YokeControl2，应用和密钥与旧版分开。需要在系统设置中给新版重新授权。确认切换完成后可在系统设置中撤销旧应用权限。Yoke 的生产控制链路只使用新版。

在 Yoke 的虚拟环境内运行以下命令。安装依赖的步骤在项目根目录执行。

```sh
python -m pip install -e '.[macos]'
python -m yoke.mac_native build
python -m yoke.mac_native status
python -m yoke.mac_native request-ax
python -m yoke.mac_native request-screen
python -m yoke.mac_native status
```

- 只需构建一次。生成的应用在 `~/.config/yoke/YokeControl2.app`。在 Finder 按 ⌘⇧G 输入 `~/.config/yoke/` 即可定位。设置中选择 **YokeControl2**，无需定位 Python 解释器。
- 在这台 macOS 27 的“隐私与安全性 → 设备控制和数据访问”中授予读取控件与模拟输入权限。只在使用截图时打开“录屏与系统录音”。系统要求退出并重新打开时，完成后重新运行 status。观察、输入、截图分别看 accessibility、post_event 和 screen_capture。
- 启动帮助程序的设备授权与 Terminal.app 自身的授权独立。用上述 status 检查应用自身的权限。首次运行的系统弹窗可能延后返回。如果已看到弹窗，先处理授权，再单独检查状态。
- 采用本机临时签名。Swift 源文件变化后需迁移旧应用和配对文件、重新构建，可能还要重新授权。构建命令不会覆盖现有文件。配对文件是 `~/.config/yoke/keys/mac-control-v2`，权限 0600，勿分享或提交。

在用户 TOML 中添加或修改以下设置，重启 Yoke。可根据需要缩小名单。若只需计算器，保留 Calculator 即可。

```toml
[computer]
enabled = true
native = true
apps = ["Calculator", "TextEdit", "Finder", "System Settings"]
title_only = ["System Settings"]
```

也可在 apps 数组中添加可信的绝对应用包路径，例如 `/Applications/Example.app`，调用时使用 Example。不要添加可执行任意命令的终端、脚本编辑器或未受信任的应用。系统设置具有很高的操作权限，建议只在专门的只读任务中临时开启。省略 apps 时使用上例四项。使用视觉功能要在所用服务商表中启用 `vision = true`，并确认该端点支持图像输入。

## 真实使用

在 Build 和 workspace 下查看 `/tools`、`/computer`。从简单任务开始，例如“只使用电脑工具读取计算器显示值，先确认运行状态，若未打开则启动计算器”。隐藏应用或窗口被最小化时要先恢复可见。每次输入后重新观察，核对任务结果。

| 工具 | 使用方法 |
| --- | --- |
| computer_apps | 列出配置的应用及其运行状态，并直接查询 Helper 三项权限。无需打开系统设置。 |
| computer_launch | 启动或激活允许的应用。 |
| computer_open_item | Finder 打开工作区目录（根目录用 .），TextEdit 打开已存在的普通 .txt 文件，最大 128 KiB。禁止隐藏路径和链接。打开后重新列出窗口核对目标。 |
| computer_name_new_folder | 仅限用 Finder 打开工作区目录后新增的唯一可见空文件夹。单独核准源、目标和目录身份。通过 macOS 文件系统排他改名，随后在 Finder 显示并再次核对。 |
| computer_windows | 查看指定应用屏幕上可见的窗口 ID 和几何范围，不返回标题或图像。 |
| computer_window_observe | 传入应用名、窗口 ID 和 visual 开关。默认建议使用 false，仅检查 AX 控件。需要坐标操作时使用 true。每帧返回一次性的 frame_id。 |
| computer_window_act | 使用 focus 激活窗口。press、fill 使用控件 ref，fill 会替换整个控件值。key 使用 cmd+s、cmd+shift+n、return 等组合。type 输入可打印文本。click、double_click、right_click、drag、scroll 需要截图，坐标相对于返回图像左上角，滚动量使用 end_y，正数向上。 |

每次观察可单独批准，也可按 A 对同一应用路径、PID、窗口 ID 和观察模式复用本会话授权。切换到图像、其他窗口或重启应用后需重新批准。`/computer revoke` 撤销复用权限。持续观察获批后，每次输入提交成功且窗口仍存在时会尝试自动回读同一窗口。检查结果中的新 frame_id，回读失败只提示重新观察，不重复输入。持续观察可能看到同窗口后来打开的其他文档。输入、聚焦、启动和可能发送、保存、删除内容的操作始终单独审批。敏感行为需由用户根据目标、按键和文本判断。

## 限制和恢复

1. 工具使用一次性请求文件和 `open -n -g -W` 启动签名应用，无后台监听端口。应用核对本机配对密钥，密钥不会发给模型。该机制无法隔离拥有同一用户文件读取权限的本地进程。外部 MCP 和 Hook 仍须信任其代码。
2. AX 树限制为 360 个节点、18 层、60 条记录，发送前再次按大小裁剪。跳过已标识的安全输入框。自绘控件、菜单、弹窗和文件选择器可能无法访问。窗口几何范围必须能与 AX 窗口唯一匹配。截图可包含其他私人内容，请先清理测试窗口。
3. 新观察替换旧帧。动作帧在 90 秒后失效，提交前核对 PID、窗口、位置、可见控件摘要及可选图像。输入通过进程定向，按键要求目标窗口取得焦点。键鼠审批显示 restore foreground 时，签名应用仅激活对应进程并抬起指定窗口，最多等待约 300 毫秒复核焦点。此后再次比对控件摘要、可用的文档标识与可选像素，投递前再检查是否仍为焦点窗口。单纯的应用前后台变化不再影响帧摘要。无法保证焦点一直停在同一文本框，也无法将验证和输入做成原子操作。
4. 窗口关闭、控件变化或光标闪烁会引发 stale_frame。重新列出窗口、确认目标并获取新帧。操作回执仅表示提交和复检时窗口状态，不能证明最终效果。出现 unknown_effect 时先人工检查，避免重复输入。
5. 旧的两应用受限适配器仍可通过 `native = false` 使用，参见[原生 AX 与 DraftPad](macos.md)。涉及个人文件、账号、发送、购买或删除的任务需要额外谨慎。推荐先在临时文档和测试目录中验收。

运行 `python -m pytest -q tests/test_mac_native.py tests/test_native_workflows_qa.py` 可复查策略边界。测试中用模拟对象替换桌面连接，无法验证系统对实际输入的响应。

System Settings 仅可打开和观察，不允许窗口动作。观察结果附带 Helper 的三项权限状态。title_only 可选，名单内应用只向模型返回窗口标题等窗口信息，禁止截图，适合减少侧栏信息暴露。该选项不会禁止 Finder 的快捷键等输入，仍需核对每次操作。


## Finder 改名和 TextEdit 保存

- 用“请在 Finder 中打开当前工作区，新建文件夹并命名为 Review”测试。YokeControl2 负责窗口和新建快捷键。电脑控制和文件工具均开启时可以使用 computer_name_new_folder，避免在模型思考和审批期间维持行内编辑焦点。审批框会显示源、目标和目录。该工具只能识别打开后出现的新增项，无法判断创建者，目录有其他人同时使用时务必核对。
- 该操作使用 macOS renameatx_np 的排他选项。目标存在、旧目录移入、目录非空、软链接和多个新增可见条目均应停止。确认前后检查目录身份，显示结果一秒后再复核。目录项的检查与重命名无法组成单一原子操作。遇到 unknown_effect 先查看实际磁盘，禁止自动重试。任意已有文件夹的纯按键改名仍可能受焦点影响。
- TextEdit 请使用现有的工作区 .txt 文件。通过无图 AX 帧执行 fill，审批 Cmd+S，再验证原路径内容。关闭后需要重新列举窗口。观察授权绑定窗口，重开后需要再次批准。系统可能自动保存，不能仅凭窗口标题推断落盘。

# macOS 独立控制

## 默认桌面 MCP

安装 Cua Driver 和 Yoke 的 macos 依赖，授予 Cua Driver 设备控制和录屏权限。使用原始系统 HOME，直接启动 `yoke`，在 Build + workspace 下输入 `/computer`。本轮真机默认显示 task 和 15 个工具。指定窗口时隐藏两项剪贴板工具，工具数还取决于驱动版本。没有驱动时仍可使用其他功能。显式 MCP 配置优先，旧的 [静态白名单](../examples/cua.toml) 继续逐次审批。自定义配置要使用新机制，请写 `[computer]` 下的 `driver = "cua"` 并省略同名 MCP。非交互和 JSON 模式拒绝动态桌面访问。

## 任务授权

例如“把访达窗口 Test 下的文件名写到文本编辑已经打开的 notes.txt，替换全文并核对”。一次申请可包含 1–8 个应用。核对应用标识、能力与授权期限。全屏审批默认拒绝，按 → 选择允许，按 Enter 确认。N 或 Esc 拒绝。模型可能分开申请。窗口标题、控件和截图可能发送给模型。按 Esc 可中断运行中的任务，审批框中的 Esc 表示拒绝。中断无法撤回已经发给驱动的动作。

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

参见[真机桌面复测](history/19-qa.md)、[授权实测](history/18-desktop-grants.md)和[上一轮多窗口核验](history/17-desktop-recovery.md)。

## 从旧配置迁移

移除 `--desktop lab` 和 `[desktop.*]`。原来的 `[computer]` 如使用 app、local_apps、native 或单独的 enabled=true，请删除旧字段，经复核后指定 `driver = "cua"`。要关闭自动发现，设置 `enabled = false`。显式配置的同名 MCP 另行管理。旧授权不会转成新授权，Yoke 不再请求终端的 AX 权限。

动作要使用最近一次在同一窗口获得的观察。90 秒过期，窗口移动后像素坐标失效，动作发送后原观察不可重用。出现 stale_frame 请重新观察。写入状态不明时先核实结果，不盲目重发。

使用 `yoke doctor` 检查声明，再在交互会话输入 `/computer` 核对实际工具。缺驱动、授权不足或没有匹配窗口时停下检查，勿尝试通过 Shell 改写桌面。参见 [v1 观察及拒绝证据](history/24-cua.md)。

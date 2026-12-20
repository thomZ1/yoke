# macOS Computer Use 与独立运行设计

基线 ae0a376。目标是让工具执行、审批和验证全部留在 Yoke，替换模型时无需更换桌面实现。保留默认入口兼容已有配置，另设显式独立模式，用户不必安装 Codex 或购买 ChatGPT 订阅。

## 对照与取舍

| 参考实现与公开材料 | 关键机制 | Yoke 的实现决定 |
| --- | --- | --- |
| [OpenAI Computer Use](https://developers.openai.com/api/docs/guides/tools-computer-use) 和 [桌面产品](https://developers.openai.com/codex/app/computer-use/) | 模型提出动作，宿主执行后再次观察。权限可按应用收窄。 | 不使用私有宿主会话。Yoke 管理一次性引用和逐动作审批，禁止未授权应用。工具协议保持普通函数调用。 |
| [Anthropic Computer Use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool) | 客户端循环、截图反馈、虚拟显示和隔离环境 | 真实 Mac 与 Docker/Xvfb 分开验收。看图是可选能力，文本模型依然可做结构化操作。 |
| [Peekaboo](https://github.com/openclaw/Peekaboo) | 检查权限、获取 UI 元素及快照，再对指定元素操作 | 从当前应用的 AX 树产生短引用，快照内寻址，禁止模型传入任意 PID、AppleScript 或系统命令。 |
| [Cua](https://github.com/trycua/cua) 和 [Mac 示例](https://github.com/trycua/cua/blob/main/blog/build-your-own-operator-on-macos-1.md) | 模型与计算机驱动分层，独立环境评测 | 同一套 Session 与 Tool 支持真机、受控原生应用和容器，断言来自回读与日志。 |
| Apple [AX 信任检查](https://developer.apple.com/documentation/applicationservices/1460720-axisprocesstrusted)、[读取属性](https://developer.apple.com/documentation/applicationservices/1462085-axuielementcopyattributevalue)、[执行动作](https://developer.apple.com/documentation/applicationservices/1462091-axuielementperformaction) | 辅助功能的信任、读取、操作是独立步骤 | 开机不主动弹授权框。检查运行进程实际权限。授权丢失、歧义窗口、过期引用或不可支持的动作均拒绝。 |

## 分层

1. 配置确定模型、搜索、技能目录、MCP、Mac 及浏览器。显式 --standalone 或 standalone=true 禁止读取 Codex 的偏好、插件和工具，拒绝订阅模型与宿主检索，不隐式切换计费。非订阅模型支持 DeepSeek、OpenAI API、兼容接口和只绑定回环的无密钥本地模型。Brave 可独立检索。保留显式 Yoke 配置及本地 Skill、MCP。
2. /status 和 doctor 提供只读诊断。Build + workspace 控制电脑，Plan、只读、strict 和关闭 computer 组都不允许桌面动作。每次读取屏幕或操作包括实际目标的审批，动作后重新观察，不将“提交”视作成功。可见工具与执行检查共用 Policy。
3. Mac 先试结构化 AX。限制默认应用和可执行动作，过滤安全字段，限制树深、元素量与文本量。一次观察对应至多一次操作，重验进程、窗口和元素。单窗口视觉路径保留，截图串行、一次性校验，不将整屏作为回退。
4. 无 TCC 跨应用权限时仍用原生 AppKit 自有窗口做真实控件、输入、保存与重读，不控制其他应用，不申请或绕过系统授权。这一层与跨进程 AX、全桌面截图和 Docker 的证据分开报告。
5. 发布前必须分别记录真实 API、兼容协议、本机应用、受控实验和替身测试。诊断只打印开关和非敏感状态。未提供付费密钥的测试保留原始门槛，尽可能用 Terra 复测相同业务断言，不能把替代路径记作原厂 API 通过。

## 落地后的接口

- [runtime.py](../../yoke/runtime.py) 在建立连接前解析独立模式。模型目录和失败后的恢复菜单共用相同配置。登录、兼容模型、宿主发现和搜索互相独立。独立模式保留用户显式声明的外部服务，不能替代操作系统级隔离。
- [ax.py](https://github.com/thomZ1/yoke/blob/ae16fb8030bff5067a5cff693545d2edea485f2e/yoke/ax.py) 用固定系统应用的 AX 树区分只读与可操作的观察。只读请求返回文本并使旧引用失效，降低小模型重复观察的概率。交互请求保留控件句柄在本地，模型只见引用和可见标签。中文计算器的加减乘除和等号按 AXIdentifier 映射。
- [cocoa.py](https://github.com/thomZ1/yoke/blob/ae16fb8030bff5067a5cff693545d2edea485f2e/yoke/cocoa.py) 与 [cocoa_worker.py](https://github.com/thomZ1/yoke/blob/ae16fb8030bff5067a5cff693545d2edea485f2e/yoke/cocoa_worker.py) 通过标准输入输出串行交换消息。只传入预打开的目标目录描述符、文件名和视觉开关。测试窗口使用自己的 AppKit 控件和 PNG。没有跨应用权限时也能练习观察和重读。
- [desktop.py](https://github.com/thomZ1/yoke/blob/ae16fb8030bff5067a5cff693545d2edea485f2e/yoke/desktop.py) 给 Docker 传入 --init，让 Xvfb 的启动脚本收到就绪信号。12 秒内没有下一帧时停止等待并关闭通道。受控实验禁用网络，限制内存与进程数量，用户工作区不挂入容器。
- [release.py](../../yoke/release.py) 在演示流程中把两种草稿窗口交给同一套核验逻辑，阻止普通文件写入、通用电脑操作和额外 MCP。它不会自动约束普通聊天中的其他任务。

# macOS 控制和独立模式黑箱验收

## 基线与约定

沿用 [M1 至 M6](08-macos-stories.md)。初始主干 ae0a376 上启动 `yoke chat --standalone` 时，命令解析器拒绝参数并返回 2。旧版桌面入口依赖宿主插件，本轮必须证明在没有插件、身份凭据和云模型密钥时也可以向本地模型发送工具目录并执行真实操作。

验收程序 [test_standalone_acceptance.py](../../tests/test_standalone_acceptance.py) 不导入 Yoke 业务对象，不替换推理或工具实现。使用临时 HOME、子进程、伪终端、回环 HTTP 服务和真实库存 MCP。HTTP 服务给出固定的 Chat Completions 兼容回答，以便可重复地构造审批拒绝和过期工具调用。此层不证明模型推理质量或厂商在线 API 可用性。

## 测试边界

- 临时 HOME 含 Codex 模型与工具配置、专属技能、故意损坏的 ChatGPT 登录记录。子进程审计钩子在访问这些目录、启动未许可进程或连接非指定地址时留痕并拒绝。另用 HTTP 记录核对路径、模型名和请求头。
- 默认入口读取 `standalone=true` 与显式 `chat --standalone` 分别运行。工作区文件内容每轮随机产生，验证首次请求未包含该值。工具调用必须读到真实内容、按需加载本地技能、发起一次库存 RPC；确认写入前目标不存在，确认后独立读取新文件。
- 在 macOS 的 Build 工作区，审批框必须显示 Calculator 目标。拒绝后检查审计没有 tool.start。再由 HTTP 对端在 Plan、read-only、strict 和关闭 computer 后故意请求同一应用，核对模型可见目录、拒绝状态和子进程审计。
- 独立模式主动选择 chatgpt 或 codex 时应拒绝，不能回退到其他计费路径。
- 原生 AX、受控 AppKit 窗口、桌面实验和真实模型按不同证据记录。协议测试不计入外部 API 或实际桌面动作的完成数。

按项目虚拟环境执行 `.venv/bin/python -m pytest -q tests/test_standalone_acceptance.py`。需要本地 127.0.0.1 临时端口。当前沙箱阻止监听，已在允许本机回环的环境中复现基线。

## 集成后独立复测

上述黑箱文件 9 项通过，用时 7.03 秒。所有请求仅送到本机指定端口的 `/v1/chat/completions`，无 Authorization 头。该服务只验证 HTTP 合约，不执行神经网络推理。

| 项目 | 观察到的结果 |
| --- | --- |
| M1、M5 · 无配置诊断 | 删除临时测试配置后，`doctor --standalone` 返回 local，不读取诱饵，只有本地技能；AX 后端、辅助功能、屏幕录制、事件发送四项独立返回。 |
| M5 · 两种入口 | 两轮 PTY 都显示 qa-local，模型菜单不含 chatgpt 和 codex。每轮独立验证了随机文件内容、本地 Skill 正文、一次库存 RPC 返回 1.4.2 和审批后新建文件的真实内容。 |
| M4 · 动作拒绝 | Build 看到 Calculator 目标，拒绝调用；Plan、read-only、strict、关闭 computer 后不再暴露电脑工具。五次尝试均返回受阻状态，审计无 tool.start。 |
| M5 · 边界 | 显式选择两个宿主模型或两个宿主搜索后端时均停止，未触发模型服务。把回环地址改为公网 HTTPS 且未配置密钥时，初始化即拒绝。 |

额外直接检查了本机的 `yoke doctor --standalone` 和 `yoke tools list --standalone`。本次进程的 AX 后端已安装，但三项系统授权均为 false。当时目录有 5 个应用与 AX 工具，随后新加只读 computer_ax_read，文本模型没有像素输入操作；指定 `--desktop pad` 后可见 3 个受控工具，不出现跨应用操作。列出受控工具需要初始化用户草稿目录，不会打开窗口。

交叉复跑 `test_ax.py`、`test_cocoa.py`、`test_macos.py`、`test_policy.py` 共 30 项通过。未选择 4 项需显式授权的真实 GUI 测试（系统计算器按键 1 项、自有窗口 3 项）。这些数量仅作分组说明，不能与完整回归重复相加。代码复核还检查了 AXDocument 属性不可用时不填写、过期和变更快照失效、草稿文件替换保护。M2 已授权跨进程点击、M3 真模型操作和 M6 的线上服务应按[实际运行记录](08-macos-stories.md)判定。


## 第二次独立检查

复查发现三个问题。损坏的用户 TOML 会令模型列表尝试订阅查询，未成功连接时菜单会丢失独立模式，演示发布流程还可通过非库存 MCP 提交其他操作。已将配置解析集中到 route_config，损坏时返回 2，离线列表和恢复菜单共用配置。显式发布验收器只允许库存查询 MCP，其他 MCP 一律拒绝。回归见 [test_independence.py](../../tests/test_independence.py) 与 [test_provider_selection.py](../../tests/test_provider_selection.py)。

授权前的复查进程与授权后的系统终端是不同的启动环境。真实 AX 读写、模型和 Docker 的最终结果以[本轮实测](08-macos-stories.md)为准。

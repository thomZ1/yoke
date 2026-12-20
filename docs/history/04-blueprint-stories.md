# 核心故事与验收用例

先固定输入与可观察证据，再实现。正例检查实际工具副作用或服务请求，负例核对未发生调用。真实账号、真实桌面、模拟服务的结果分栏记录。

| 编号与用户故事 | 操作 | 验收标准及反例 |
|---|---|---|
| B1 新用户启动 chat | 本地偏好、指定 Codex Skill 和 MCP，列出工具，再询问测试库存与官网 | 无配置可直接开启已有登录的检索，打开限定域名单独审批。只加载声明的服务，禁用项、插件和未选服务不得启动。 |
| B2 接入第三方服务 | 本机 stdio 携带 cwd/env，回环 HTTP 使用合成令牌；调用只读和有副作用工具 | 名称与 RPC 一致。允许、拒绝、缺少授权三种情形分别核对执行次数，拒绝不产生副作用，日志不得泄密。 |
| B3 长任务 | 小窗口、多轮工具调用、手动压缩、服务报窗口溢出 | 历史缩短，目标与新信息保留，无孤立结果或重复执行。只恢复一次。压缩失败保留可用历史，硬上限仍生效。 |
| B4 退出后恢复 | 保存会话、重新打开并追问，对另一个工作区或服务尝试恢复 | 仅主动保存的内容可恢复。隔离会话、密钥与工作区。已执行动作不重放，未知写入状态不消失。 |
| B5 换模型 | 模拟接口采集请求并完成一次函数调用回填，分别选择 DeepSeek、OpenAI 与既有套餐 | 端点、角色、密钥来源和工具 ID 正确。不兼容参数、错误回退和跨服务历史泄露均为失败。 |
| B6 操作浏览器和电脑 | 临时页面读出随机标记并点击，受控桌面观察和操作 | 检查页面或软件实际状态变化。未授权、错误应用、过期观察、未知写入结果均不得执行新动作。真实 Mac 单独记证据。 |
| B7 阅读样板 | 追踪一轮请求到工具回填及答复 | 主循环可直接读懂且无服务商分支。保留旧故事、时钟、审批、异常收尾和直接登录的回归。 |

## 分层验收记录

本轮先提交设计及 B1 至 B7，再由两名开发 Agent 负责上下文与电脑控制、MCP 与导入。独立验收 Agent 先写 CLI 黑盒用例，在参数尚未支持时确认失败，集成后复跑。[独立验收报告](blueprint-qa.md)列出了发现与修复，不以模型自行声称成功作为唯一依据。

| 故事 | 可执行证据 | 结论和范围 |
|---|---|---|
| B1 | [CLI 黑盒](../../tests/test_blueprint_acceptance.py)、[真实模型](../../tests/test_chatgpt_live.py)、[官网](../../tests/test_native_web_live.py) | 本机默认 doctor 已显示 chatgpt 搜索。真实模型一次请求目录、四次推理，唯一子进程为库存 MCP。独立 RPC 日志只有一次查询。真实联网另行通过。 |
| B2 | [MCP 扩展](../../tests/test_mcp_extended.py) | 真实 stdio 和回环 Streamable HTTP 通过。使用合成令牌，核对环境、目录、请求数和审批。未验证外部 SaaS 或远端 OAuth。 |
| B3 | [上下文](../../tests/test_context.py)、[流式和 HTTP 错误](../../tests/test_chatgpt.py) | 真实交互 /compact 由 14 项、8,011 字节缩到 10 项、6,322 字节。此为单次测量。窗口溢出、连续错误与重试上限采用模拟请求。 |
| B4 | [会话与隔离](../../tests/test_blueprint_acceptance.py) | 跨进程恢复，原 RPC 不重放。工作区或提供方改变时拒绝恢复。普通读文件工具不能访问私有存档和硬链接。仅按正常轮末保存，强杀依赖审计提示。 |
| B5 | [协议适配](../../tests/test_routes.py)、[真实 DeepSeek 入口](../../tests/test_deepseek_live.py) | DeepSeek、Chat Completions 与切换依据合成 HTTP 请求。未配置 DEEPSEEK_API_KEY，未发起真实 DeepSeek 请求。 |
| B6 | [隔离浏览器](../../tests/test_browser_live.py)、[Mac 适配器](https://github.com/thomZ1/yoke/blob/ae16fb8030bff5067a5cff693545d2edea485f2e/tests/test_macos.py) | 真实 Chrome 和 Playwright MCP 0.0.88 依次导航、取快照、点击、重新取快照。按钮从 start 加随机标记变成 done 加相同标记，脚本模型驱动。Mac 的 Quartz 符号已核对，单窗口、坐标、授权、过期与拒绝只用合成窗口验证。 |
| B7 | [最小示例](../../examples/minimal.py)、[原有故事](../../tests/test_story.py)、[中断与上限](../../tests/test_acceptance.py) | 离线示例返回 1.4.2。模型选择与鉴权从会话循环移出，DraftPad 目标检查下放到桌面工具。回归覆盖拒绝、审计、打断和批次结算。 |

### 复现组合测试

按[浏览器说明](../mcp.md#隔离浏览器)安装本机依赖。前一条仅使用本地服务和模拟模型，后一条消耗已登录的 ChatGPT 额度。

```sh
YOKE_TEST_LOOPBACK=1 YOKE_PLAYWRIGHT_MCP="$PWD/.venv/browser/node_modules/@playwright/mcp/cli.js" python -m pytest -q -rs
YOKE_CHATGPT_TEST=1 YOKE_CHATGPT_WEB_TEST=1 python -m pytest -q -s tests/test_chatgpt_live.py tests/test_native_web_live.py
```

组合回归通过 146 项和 42 个子测试，跳过 10 项。两个 ChatGPT 实测单独通过。其余 8 项为真实 DeepSeek、旧 Codex 路径两项、Docker 隔离桌面及依赖 API Key、Brave 或 Docker 的旧综合测试。未计为通过。

### 从终端自行核验

运行 [README](../../README.md) 的临时样板配置，输入“请加载 registry-check 查询当前项目登记版本，再搜索 Python 3.12.0 的正式发布日期，打开 Python 官方页面核实并附链接”。核对搜索词和目标地址后分别确认。验收时观察到 load_skill、read_file、mcp__inventory__get_version、web_search 和 web_fetch 五项均成功。互相独立的检索和查库存可以交错执行。最终结果为 Orchid 1.4.2 与 [Python 3.12.0 发布页](https://www.python.org/downloads/release/python-3120/)所列的 2023 年 10 月 2 日。

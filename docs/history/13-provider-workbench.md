# 服务商、思考强度与 MCP 配置

## 实现约定

1. 用户目录 `~/.config/yoke/config.toml` 为默认入口，显式 `--config` 替换。支持 `[providers.NAME]` 与 Codex 风格 `[mcp_servers.NAME]`，保留旧 `[mcp.NAME]`。忽略项目里的自动配置以免启动不可信命令。MCP 默认逐次批准，禁用声明优先，工具白名单、黑名单取交集。
2. 自定义 API 直连，无订阅鉴权。显式导入当前 Codex 自定义提供方时仅选取 HTTPS 地址、协议、模型及思考偏好，使用环境变量或私有本机密钥文件，不写入仓库、终端记录、MCP 或模型历史。配置可独立运行。模型可从配置或显式远程查询获得，网络错误保留手动选择。
3. `--effort`、`/effort` 支持 default 与模型可选档位，切换强度不清历史。`/provider` 切换，`/model` 选模型，`/settings save` 保存工作区偏好。状态栏和 `/status` 展示当前选择。服务商管理、导入、连接检查通过命令入口提供。运行时显式参数优先，独立模式不隐式接入订阅。

## 验收故事（先于实现固定）

- 用户直接启动 yoke，能看到目标 API、模型、强度、工具数。调整强度，验证同一会话真实请求字段。保存并重开，验证 CLI 覆盖、服务商切换、无效值失败且原会话可用。
- 用临时 HOME 模拟网关，记录实际请求并验证工具结果回填、默认档位、未配置与非法密钥处理。真机只发送无隐私的短测试与随机临时数据。单独检查接口连通、可用模型与工具调用。
- 添加、修改、切换、导入服务商不损坏原有配置。用户配置禁止输出凭据，服务商地址变化不复用原密钥。模型不直接管理配置。
- 使用 `[mcp_servers]` 连接真实进程，验证列出工具、逐次批准、禁用和冲突处理。核对本机 MCP 能力边界，记录不可用项。执行默认回归及开发与验收分离的专项测试。

## 真机验证记录 · 2026-12-20

独立验收使用真实终端与 MCP 子进程，模型服务由回环 HTTP 模拟，详见[六项黑盒测试](provider-qa.md)。下表为另外启动本机 `yoke` 进程的结果。临时工作区只放随机数据。使用用户指定的自定义 Responses API，模型目录未列出 Terra，选用配置中的 `gpt-6.3-astra`。服务商计费独立于订阅。

| 操作 | 实际结果 |
| --- | --- |
| 不带参数启动，查看 `/status`、`/mcp`、`/provider models` | 默认为 high，加载 15 项技能、2 个可用 MCP。接口列出 38 个模型。未逐个请求这些模型 |
| `/model` 切到 `gpt-6.1-sol`，再切回 Astra | 两次均创建空白对话。仅验证前一个模型的切换，未用其发起推理 |
| `/effort low`，读取随机文件，再批准 Node REPL 计算 | 3 步完成，随机串匹配，返回 `17 × 23 = 391`。另用 `yoke provider check --effort low` 验证了随机工具回填 |
| `/effort medium`，要求浏览器读取临时网页标题 | 首次仅导航时拿不到标题，补充了缺内容时读取快照的说明。用自然语言重试，逐次批准导航和快照，随机码正确 |
| `/effort low`，搜索 `Python docs pathlib` 后打开官网结果 | `web_search` 与 `web_fetch` 分别审批并成功，返回 `docs.python.org/3/library/pathlib.html` 和 `Path` 用法。检索由同一 API 提供，不需要 Brave 或订阅 |
| 设置 `CODEX_HOME` 为不存在的路径，在临时目录运行 `yoke run --standalone --sandbox strict` | 默认 high，调用 `read_file` 并准确返回新随机串。未启动本地 Qwen 模型服务 |
| 电脑控制 | `computer-use` 能列出工具，调用返回错误，单独复查得到 `bootstrapTimedOut`。保留声明并禁用。测试进程的 macOS 原生 AX、录屏和模拟输入权限均未授予。未宣称跨应用操作通过 |

`low`、`medium`、`high` 的任务成功只说明 API 接受请求。协议测试另行检查实际发送的字段，无法判断服务商内部使用的推理量。配置文件与托管密钥分离，内置文件读取工具对私有目录拒绝访问。外部 MCP 进程独立运行，审批时仍要检查具体参数。

回归结果为 326 项通过、16 项按条件跳过，另有 42 个子测试通过。启用 macOS Shell、已安装的 Playwright MCP 和回环测试。跳过项涉及需单独授权的原生界面与桌面实验、订阅和其他厂商的真实网络请求、本地模型服务及 PyPI 安装测试。独立验收计入回归总数。复跑命令如下。

```sh
YOKE_SHELL_TEST=1 YOKE_PLAYWRIGHT_MCP="$PWD/.venv/browser/node_modules/@playwright/mcp/cli.js" YOKE_TEST_LOOPBACK=1 .venv/bin/python -m pytest -q -rs
```

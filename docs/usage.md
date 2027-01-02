# Yoke 使用手册

[返回项目首页](../README.md) · [文档地图](README.md) · [功能地图](feature-map.md)

以下命令均在仓库根目录执行。首次使用可先完成[离线实验](history/harness-lab.md)，再连接模型服务。

[直接使用自己的 API](#直接使用自己的-api) · [不使用订阅](#不使用订阅) · [macOS 原生 Shell](#macos-原生-shell) · [需要跨轮执行的任务](#需要跨轮执行的任务) · [macOS 电脑控制](#macos-电脑控制) · [终端工作台](#终端工作台) · [从最小循环到真实任务](#从最小循环到真实任务) · [可选的 ChatGPT 套餐直连](#可选的-chatgpt-套餐直连) · [可选的 Codex CLI 兼容模式](#可选的-codex-cli-兼容模式) · [使用 API Key 调用 Responses API](#使用-api-key-调用-responses-api)

## 快速使用

在项目根目录执行。已有 .venv 时可以直接激活。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
yoke doctor
yoke tools list
yoke skills list
```

当前机器的依赖版本保存在 [requirements.lock](../requirements.lock)。复现时可以先运行 `python -m pip install -r requirements.lock`，再运行 `python -m pip install --no-deps -e .`。构建时使用的 setuptools 版本见 [build-constraints.txt](../build-constraints.txt)。

### 直接使用自己的 API

默认配置位于 `~/.config/yoke/config.toml`。参照 [yoke.toml](../examples/yoke.toml) 设置模型、思考强度、检索与 MCP。若已在 Codex 里配置自定义 Responses API，可执行以下命令一次性导入。`gateway` 是新服务商名。已有默认服务商时可用 `/provider gateway` 切换。

```sh
yoke provider import gateway
yoke models --provider gateway
yoke --provider gateway --effort low
```

`/provider models` 查询接口模型，`/effort` 当场调整强度，`/settings save` 保存到当前工作区。`/provider check` 会用两次计费请求检查模型与函数回填。详见[服务商管理](providers.md)、[MCP 写法](mcp.md)及[验收记录](history/13-provider-workbench.md)。

### 不使用订阅

已有支持函数调用的本机 Chat Completions 服务时，可直接运行下列命令。未指定默认服务商时访问 `http://127.0.0.1:8080/v1` 的 `default_model`，用 `--model` 指定其他模型名。

```sh
yoke doctor --standalone
yoke models --standalone
yoke --standalone
```

也可在用户 TOML 顶层写入 `standalone = true`，以后直接运行 `yoke`。独立模式不自动发现 Codex 的工具或读取订阅凭据，保留 Yoke 自己的技能、MCP 和电脑工具。独立不等于离线，远程 API、搜索和 MCP 仍可能联网。详见[本地模型与服务配置](providers.md)。

### macOS 原生 Shell

在要编辑的项目目录启动 `yoke`，或在本机模型服务运行时使用 `yoke --standalone`。用 `/status` 查看 Shell，`/tools shell` 看说明。Build + workspace 下可以提出“运行 python3 test_fee.py，根据失败信息修复 billing.py，再运行相同测试，不改测试文件”。请按实际项目替换文件名。

默认使用项目已有的 `.venv`，可执行 Python 和测试，普通命令无法写入虚拟环境。`git status --short`、`git diff`、`git log --oneline` 等精确匹配的查询自动运行，支持 linked worktree。普通命令不能写 Git 元数据。批准 Shell 命令可改删项目文件。切换模式、权限或 Shell 插件会撤销授权并回收后台任务。

**全屏审批默认拒绝。** 核对命令和目录后，按 → 选「仅本次」，按 Enter 确认。普通 Shell 命令还可继续按 → 选择「本任务同命令」或「本会话同命令」。← 回退，Esc 或 N 直接拒绝。输入普通文字或粘贴会重置为拒绝，Y、T、A 不再授予权限。纯文本模式仍按 `[y/N]` 提示操作。

前台默认 120 秒，后台默认 1800 秒。普通 Shell 离线。安装依赖请明确要求“用 pip_install 安装 colorama==0.4.6”。访问白名单里的单个地址请要求“用 shell_network 获取指定 URL，再用 `curl -fsS "$YOKE_URL"` 读取”。两者都需逐次审批。以下为可选配置，合并到 `~/.config/yoke/config.toml`，只填写可信域名和端口。

```toml
[shell]
approval = "on-request"  # always 逐条询问，auto 额外放行固定测试和检查命令
timeout = 120
background_timeout = 1800
allowed_domains = ["docs.python.org"]
localhost_ports = [8000]
```

只读时切换到 Plan 或 read-only。`/plugins shell` 只关闭这组工具，文件工具和 MCP 有各自的权限。

[设计与边界](history/11-project-shell.md) · [验收和复测方法](history/12-project-stories.md) · [独立测试记录](history/project-qa.md)

### 需要跨轮执行的任务

- `yoke chat --session demo` 启动后输入 `/task start 修复失败测试 | 复现 | 修复 | 复测`。同名会话可在同一目录、路由恢复。[检查点与重试](history/20-checkpoints.md)
- 开启自动学习后，`/task start` 可在当前分支留下待办。用 `/memory cancel T1` 撤下待办会保留命名任务的进度。在原分支且学习开启时，用 `/task clear` 清除任务会一并取消仍关联的待办。
- `/jobs` 查看当前会话的后台进程，`/jobs logs ID` 读日志，`/jobs stop ID` 关闭。可在本机回环地址运行 [WSGI 预览](history/19-jobs.md)。
- 在可信 Git 仓库根目录输入 `/worktree start 目标和文件路径`，独立开发和只读审查后，先 `/worktree diff` 核对，再手动确认应用。[隔离开发和撤销](history/22-worktree.md)
- [14 项验收基准](history/23-benchmark.md)记录实际任务、受阻路径与复跑入口。

### macOS 电脑控制

在 macOS 安装 Cua Driver 和 `python -m pip install -e '.[macos]'`，将设备控制、录屏权限授予 Cua Driver。直接启动 `yoke`，在 Build + workspace 下查看 `/computer` 和 `/tools`。默认按一次用户任务联合申请应用权限，敏感或不确定的操作另行确认或拒绝。按 Ctrl+G 接管，输入 `/computer resume` 交还。用 `/computer mode` 选择策略，详见[桌面授权](macos.md)。窗口内容可能发送给当前模型。

[控制范围与授权](macos.md) · [技术设计](history/07-macos-design.md) · [实测记录](history/08-macos-stories.md)

### 终端工作台

```sh
yoke                   # 与 yoke chat 相同
yoke chat --mode plan --sandbox read-only
yoke chat --plain      # 保留行式输入
```

直接运行 `yoke`，输入 `/status` 检查实际工具，输入 `/model` 选择可用模型。默认交互会读取个人 Codex 配置并启动兼容的已启用 MCP。自动发现的服务每次调用均需批准。可通过 `[imports.codex]` 下的 `enabled = false` 关闭。使用显式 `--config` 或 `yoke run` 时保留独立配置。参见[无参数启动与真实任务实测](history/06-default.md)。

Plan 与 Build 在 workspace 下均支持审批联网，核对搜索词和页面地址后逐次选择批准。read-only 和 strict 继续隐藏联网工具。电脑操作需切至 Build。终端使用原生背景，无需调整系统主题。

首次使用 ChatGPT 套餐先运行 `yoke login`。全屏工作台显示当前工作区、模型、模式、工具和上下文用量。执行时显示当前步骤、工具名、审批、耗时及结果。输入 `/` 或按 Ctrl+P 打开命令面板。↑↓ 选择，Enter 执行。Tab 在正文切换 Build / Plan，在菜单补全。Esc 关闭面板或中断当前任务。审批用 ←→ 选择，Enter 确认。Ctrl+D 或 /exit 退出。

- 输入框为空时，按 Esc 后可立即输入 `/memory` 等本地命令，斜杠会保留。
- `/new` 或 `/clear` 开启新对话。如有正在进行的记忆提炼，界面会显示进度。期间可按回车暂存一条追问，记忆按提交时刻判断先后，切换成功且范围一致时自动发送。详见[切换与召回](automatic-memory.md#切换与召回)。
- `/model` 切换模型，`/permissions` 选择工具级沙箱，`/plugins` 管理内置工具组，`/mcp` 切换已连接服务的工具可见性。权限范围详见[工具限制](terminal-policy.md)。macOS Shell 使用系统进程沙箱，MCP 不在该边界内。
- `/settings` 调整详情和自动压缩。`/settings save` 为当前工作区和配置文件保存服务商、模型、思考强度和终端偏好。
- 非交互管道、`--json`、`TERM=dumb` 或 `--plain` 使用原有文本路径。更多见[终端设计和快捷键](history/05-terminal.md)与[独立终端验收](history/terminal-qa.md)。

### 从最小循环到真实任务

1. 离线运行 `python examples/minimal.py`。这个[短样板](../examples/minimal.py)只替换模型决策，实际执行工具和回填。终端显示两次 model.request 和一次 inventory，最终版本应为 1.4.2。
2. 已登录后直接执行 `yoke` 或 `yoke chat`。默认 ChatGPT 路由提供读写、时间、Skill 加载和需审批的检索。输入 `/tools` 查看当前目录，`/skills` 和 `/mcp` 查看可用扩展。
3. 下列[配置生成器](../examples/demo_config.py)会填入当前项目路径。示例配置单独存放，不改用户设置。进入 chat 后输入“加载 registry-check 查当前项目的登记版本”，应观察到 Skill、文件与真实本地 MCP 调用，结果为 Orchid 1.4.2。

```sh
python examples/demo_config.py > .venv/example.toml
yoke chat --config .venv/example.toml --workspace examples
```

| 想尝试的能力 | 入口 |
|---|---|
| 换成 DeepSeek 或自定义兼容服务 | 设置 DEEPSEEK_API_KEY 后使用 `yoke chat --provider deepseek`。用 `/model` 查看，`/model chatgpt` 开始新会话。详见[模型接入](providers.md)。 |
| 管理长对话 | 用 `/context` 查看估算值，`/compact` 整理历史。`yoke chat --session study` 在相同目录和路由保存与恢复明文历史。详见[上下文](context.md)。 |
| 导入 Codex MCP、Skill 或连接 HTTP 服务 | [按名称选择并配置权限](mcp.md)。默认交互入口会连接用户已启用的兼容 MCP，并逐次确认调用。 |
| 可控浏览器 | 按[隔离浏览器说明](mcp.md#隔离浏览器)安装依赖，执行 `python examples/demo_config.py --browser > .venv/browser.toml`，再执行 `yoke chat --config .venv/browser.toml --workspace examples`。 |
| Mac 桌面 | [受限应用控制和 TextEdit](macos.md)，任务级授权与操作核验。 |

### 可选的 ChatGPT 套餐直连

在 Mac 或 Linux 上首次使用时执行 `yoke login`，在本机浏览器里给 Yoke 授权。已有 Yoke 登录可跳过。运行模型和托管检索会消耗当前账号的套餐额度或积分，工作区里由工具读出的资料会送给模型。

```sh
yoke auth status
yoke models
yoke run --workspace examples '调用 read_file 读 project.json，告诉我项目名'
yoke chat --workspace examples
python examples/chatgpt_demo.py
```

最后一条使用临时工作区和测试库存服务。核对搜索词和目标 URL 后分别输入 `y`，末尾应显示 `Verified: load_skill → read_file → mcp__inventory__get_version → web_search → web_fetch`。这条演示自带检索配置。未配置 [web] 时，ChatGPT 直连默认注册搜索和网页读取，可逐次确认打开当次会话搜索返回的公开 HTTPS 域名页面。设 [web] 下 enabled = false 可关闭。要修改许可域名，可在 `~/.config/yoke/config.toml` 合并以下配置。顶层配置请写在首个表头之前。

```toml
provider = "chatgpt"
inherit_codex_preferences = true

[web]
provider = "chatgpt"
fetch_hosts = ["www.python.org"]
```

- [登录](../yoke/oauth.py)和[会话](../yoke/auth.py)使用[独立的 ChatGPT 授权](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)。凭据保存在 `~/.config/yoke/chatgpt/auth.json`，目录权限 0700，文件权限 0600。Yoke 自动刷新并轮换令牌。`yoke login --new` 添加账号，`yoke login --account 1` 重新授权指定账号，`yoke auth logout` 清除当前账号的令牌并尝试远端撤销。不会导入 Codex 凭据。
- [模型适配器](../yoke/chatgpt.py)调用[模型目录和流式 Responses 接口](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)。Yoke 自己管理对话、时间、Skill、工具审批、MCP 调度和结果回填。该路径无需安装 Codex CLI，也不会启动它。模型选择按 `--model`、`providers.chatgpt.model`、顶层 `model`、`YOKE_MODEL`、本机 Codex 偏好、账号目录首个可见模型依次确定。显式指定不可用模型时会报错。仅匹配到偏好模型时沿用其推理档位，顶层 `model_reasoning_effort` 可覆盖。
- 默认读取 `$CODEX_HOME/config.toml` 或 `~/.codex/config.toml` 的偏好，设 `inherit_codex_preferences = false` 可关闭。直连托管检索使用实时搜索，继承到 `web_search = "disabled"` 时拒绝开启。检索和打开网页分别审批，核对返回事件的查询或 URL。取回的是模型摘要 `model_summary`，许可域限制 Yoke 提交的目标，无法约束服务内部网络。依赖原始 HTML 的 `release-check` 仍需 Brave 配置。
- 旧环境若没有 Yoke 账号记录且已配置 API Key 和模型，默认沿用 OpenAI API。可以显式指定 `--provider chatgpt`。登录过期、退出或直连请求失败都不会触发 API Key 重试。详见[直连验收记录](history/native-acceptance.md)。

### 可选的 Codex CLI 兼容模式

本机 Codex 已用 ChatGPT 登录时，可直接使用以下命令。无需单独设置 OpenAI 或 Brave 的密钥。使用前确认终端中能找到 codex，且 codex login status 显示已登录。

```sh
yoke doctor --provider codex
yoke run --provider codex --workspace examples '读 project.json 并告诉我项目名'
yoke chat --provider codex --workspace examples
python examples/codex_demo.py
```

最后一条在临时目录创建 Skill 和测试 inventory MCP 服务，查询 Python 登记版本的官方发布日期。确认搜索词和网页 URL 后分别输入 y。它会使用登录账号的模型和搜索额度，退出时清除临时项目。示例登记版本来自测试服务，发布日期来自官网查询。

要常用这个后端，可在 ~/.config/yoke/config.toml 顶部设置 `provider = "codex"`。启用托管检索时使用以下配置替代后文的 Brave 配置。

```toml
provider = "codex"

[web]
provider = "codex"
mode = "live"
fetch_hosts = ["www.python.org"]
```

- [适配器](../yoke/codex.py)从本机 Codex 的 config.toml 选择模型和推理档位，通过 [codex exec](https://developers.openai.com/codex/noninteractive/) 使用现有登录。默认沿用 web_search 模式，未配置时取 cached。明确禁用时不能由 Yoke 打开。当前支持内置 OpenAI 提供方，未加载 Codex profile 和自定义网关。
- 每次决策启动独立的临时只读进程，使用结构化输出选择一个 Yoke 工具。Yoke 负责校验、审批、调用及结果回填。只传入当前会话和已注册工具的描述，子进程不从 Codex 配置加载工具。交互入口的工具目录由 Yoke 统一提供。每步均有 CLI 启动开销，适合小任务。模型可见输入会发送给 Codex 服务。
- web_search 使用实际搜索事件，web_fetch 校验打开事件与 URL 后返回模型提取摘要，标记为 model_summary。许可域控制 Yoke 提交给托管服务的 URL，无法约束远端检索服务内部网络。没有原始 HTML 时禁用依赖原文的 release-check 验收器。桌面图像仍使用 Responses 后端。
- 实测版本为 codex-cli 0.179.0-alpha.5.1。运行 `YOKE_CODEX_TEST=1 YOKE_CODEX_SEARCH_TEST=1 python -m pytest -q -s tests/test_codex_live.py` 可单独复测随机登记任务和官网检索。

### 使用 API Key 调用 Responses API

在终端环境中设置 `OPENAI_API_KEY` 和 `YOKE_MODEL`，使用支持 Responses 函数调用的模型。可选 `OPENAI_BASE_URL` 只应指向你信任的兼容服务。不要把凭据写入本仓库。模型会收到任务、技能和工具读到的资料，请只选择适合发送给该模型的工作区。

```sh
yoke run --provider openai --workspace examples '读 project.json，告诉我项目名和当前本地日期'
yoke run --provider openai --workspace examples --json '读 project.json 并返回项目名'
yoke chat --provider openai --workspace examples
```

旧参数 `--provider responses` 仍可使用。此模式独立按 API 计费。

chat 用 /exit 退出。run 仅执行一轮。工作区默认是当前目录。内置 read_file 仅访问工作区内非链接普通文件，私有登录和会话目录受保护，write_file 仅允许在已存在的 out/ 内独占创建文件。Shell 的写入范围见上文。终端在 Shell 退出码旁显示的耗时包含等待审批的时间。写入与联网按工具策略审批，桌面默认按任务联合授权，敏感动作另行确认。无交互终端或 --json 遇到审批时停止，未开放永久自动批准。日志在 ~/.local/state/yoke/events.jsonl，含调用 ID、参数摘要、状态，不保留完整对话。退出码 0 表示完成，2 配置问题，3 权限阻塞，4 执行或核验失败，5 预算耗尽，130 取消。

## 按需开启能力

配置文件位于 `~/.config/yoke/config.toml`。以下各段均可省略。将 /ABS/yoke 换成本项目实际绝对路径，示例域名换为可信官网。只连接你信任的 MCP 进程，启动它就意味着允许其以当前账户运行，工具白名单无法隔离子进程本身。

```toml
timezone = "Asia/Shanghai"
skill_roots = ["/ABS/yoke/examples/skills"]
max_steps = 16
max_calls = 24
turn_seconds = 1800
tool_seconds = 15
vision = true

[mcp.inventory]
command = "/ABS/yoke/.venv/bin/python"
args = ["/ABS/yoke/examples/inventory.py"]
tools = ["get_version"]
read_only = ["get_version"]
required = true

[web]
fetch_hosts = ["www.python.org", "releases.example"]
api_key_env = "BRAVE_SEARCH_API_KEY"
```

- Skill 目录采用 `<name>/SKILL.md`。扫描 ~/.config/yoke/skills。默认交互入口还发现本机已启用的 Codex 技能。自动路径先给模型索引，显式 `--skill 名称` 在第一步前加载。参考[示例](../examples/skills/release-check/SKILL.md)。
- MCP 支持本地 stdio 和 Streamable HTTP。只读工具可自动调用，ask 列表中的工具逐次确认，未分类的工具拒绝执行。示例 inventory 是测试服务，返回演示版本号。
- 上例的 [web] 未指定提供方，使用 Brave Search API 密钥。web_fetch 只接受搜索返回的结果 ID，目标必须使用 HTTPS、匹配许可域名并解析为公网地址。直接下载原文时拒绝代理重写的非公网地址和重定向。
- 显式 `--skill release-check` 会开启[示例验收器](../yoke/release.py)。输入必须符合演示协议，项目文件、inventory 返回及许可来源中的稳定版行缺一不可。仅接受 /<project>/stable 或 /downloads 路径，后一种必须以“项目名 stable”标题开头。多条候选按发布时间选择当天最新一条。页面行格式为 `1.4.4 2026-04-01T16:00:00Z`。该规则只适用于约定格式，普通网页调研勿指定这个示例 Skill。示例域名仅用于注入测试数据。

## 验证

```sh
python -m pytest -q
python -m pytest -q tests/test_story.py
```

[分层测试与回归命令](testing.md)覆盖本地测试、系统集成与可选真实任务。默认回归不需要模型密钥、Docker 或本地推理服务。桌面主路径使用 Cua Driver，见[窗口核验](history/19-qa.md)和[滚动与拖选](history/19-gestures.md)。离线测试仍覆盖桌面动作、权限和错误处理。

七项外部服务测试默认不选中。仅在需要验证对应服务并确认费用后开启。以下两项分别需要 Responses 模型配置和 Brave 搜索凭据。

```sh
YOKE_MODEL_TEST=1 python -m pytest -q tests/test_live.py -k auto_skill
YOKE_SEARCH_TEST=1 python -m pytest -q tests/test_live.py -k search
```

详见[验收记录](history/acceptance.md)、[原始用户故事](history/02-harness-acceptance.md)和[设计稿](history/01-python-cli-harness.md)。设计稿描述初始目标，实际支持范围以上述实现及验收证据为准。

## 二期 · Yoke 自我开发

[使用示例与真实验收](history/25-rsi.md) · [二期路线图](roadmap.md)

- 明确要求并行委派后，explorer、reviewer、tester 分别在只读会话取证，汇总成功、失败编号与工具次数。
- `/memory propose 来源 内容` 提交经验，用 `/memory confirm ID` 确认后按需召回。新开会话仍有效。用 `/memory forget ID` 删除。
- macOS 可信 Git 根目录可运行 `/worktree check tests/test_role_report.py yoke/roles.py 检查失败编号`。只读沙箱先执行 unittest，失败后限一次修复与复测。确认差异后才应用。
- 已授权订阅可运行 `yoke chat --provider chatgpt --model gpt-6.3-astra --effort high`，用 `/settings save` 保存当前工作区路由。仍支持独立 API。要让搜索随模型服务切换，在配置的 `[web]` 下设置 `provider = "auto"`，通过 `/status` 查看当前检索后端。见[双路实测](history/27-p0.md)。

### 项目记忆的检查与来源

在项目目录启动 `yoke` 后，可用 `/memory learn on` 一次开启自动学习。普通输入仅在本地暂存。同一分支和服务下，另一个主会话启动时才检查空闲满 6 小时的历史会话。立即续做用命名会话或 `/fork`。用 `/memory show #A1` 查来源和截止时间，`/memory preview A1 G1` 预览批量遗忘。预览会按库列出命令。项目自动经验和待办可用 `/memory forget A1 T1` 一起删除，个人偏好和手工经验分别操作。说「继续」有多项待办时，先从本地标题选一项，再说「继续 T2」。若任务或已送达的关联约定在审批时失效，当前动作停止。重新说「继续 T2」并核对新命令。临时改口只影响本轮。说「已完成」时若有多项待办，用 `/memory tasks` 核对后输入 `/memory done T1`。普通提问也会复核已送达且匹配的项目测试命令。明确重申原约定可续期，移除来源会重算期限。详见[提交、审批和续期](automatic-memory.md#提交审批和续期)、[六项改动怎么用](automatic-memory.md#六项改动怎么用)和[按编号查阅和撤销](automatic-memory.md#按编号查阅和撤销)。

- `/memory add 内容` 写入常驻笔记。开启召回时，每轮请求都会携带笔记。`/memory clear` 只清空笔记。
- `/memory propose 评审记录 团队偏好简短摘要` 提交项目经验。候选立即存入本地 SQLite，`/memory confirm 1 30` 确认后按相关性召回，有效期 30 天。删除用 `/memory forget 1`。
- 代码事实请显式绑定文件，例如 `/memory propose file:pyproject.toml 项目要求 Python 3.12`。来源也可直接写已有文件名。带路径分隔符、点前缀或扩展名的来源按文件处理。只接受工作区内不超过 2 MiB 的非私密普通文件，不接受链接。无文件绑定的普通标签只按有效期管理。
- `/memory capture` 绑定已验证并应用的提案文件和测试文件。确认和每次模型请求前核对内容摘要，隔离开发另查工作副本。文件变化、消失或无法核验时停止召回。核对新事实后另提候选，旧条目可用 forget 移除。文件恢复为原字节时原摘要重新匹配。
- `/memory audit` 检查当前目录的历史笔记和全部候选，只显示问题类型或编号。疑似敏感笔记整份暂停使用，经验按条隔离，旧库缺少摘要的文件来源与旧提案须重新核实。检查不删除用户内容。
- `/memory recall off` 暂停本会话所有记忆的后续注入，恢复用 `/memory recall on`。已经发出的请求、对话历史、快照以及 AGENTS.md 各自独立。要排除旧对话内容，请另开新会话。

可信用户配置可声明内部凭据的公共前缀。不要填写真实密钥。

```toml
[memory]
recall = true
secret_prefixes = ["example-internal-"]
```

保护覆盖记忆写入、历史展示和注入，检查常见凭据格式、部分编码及自定义前缀。任意秘密无法靠格式完整识别。笔记与经验在本机明文保存，切勿写入敏感信息。

# Yoke

一个 Python 3.12 CLI Agent。一次模型请求可以提出多个工具调用。Yoke 逐个检查权限、执行、按 call_id 回填结果，再让模型决定下一步。[循环和分发](yoke/core.py)不依赖某个应用或 MCP 服务。项目内的原始设计使用过临时名称 zetta，实际命令统一为 yoke。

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

当前机器的依赖版本保存在 [requirements.lock](requirements.lock)。复现时可以先运行 `python -m pip install -r requirements.lock`，再运行 `python -m pip install --no-deps -e .`。构建时使用的 setuptools 版本见 [build-constraints.txt](build-constraints.txt)。

### 默认使用 ChatGPT 套餐直连

在 Mac 或 Linux 上首次使用时执行 `yoke login`，在本机浏览器里给 Yoke 授权。已有 Yoke 登录可跳过。运行模型和托管检索会消耗当前账号的套餐额度或积分，工作区里由工具读出的资料会送给模型。

```sh
yoke auth status
yoke models
yoke run --workspace examples '调用 read_file 读 project.json，告诉我项目名'
yoke chat --workspace examples
python examples/chatgpt_demo.py
```

最后一条使用临时工作区和测试库存服务。核对搜索词和目标 URL 后分别输入 `y`，末尾应显示 `Verified: load_skill → read_file → mcp__inventory__get_version → web_search → web_fetch`。这条演示自带检索配置。日常会话要启用相同的联网能力，可在 `~/.config/yoke/config.toml` 合并以下配置。顶层配置请写在首个表头之前。

```toml
provider = "chatgpt"
inherit_codex_preferences = true

[web]
provider = "chatgpt"
fetch_hosts = ["www.python.org"]
```

- [登录](yoke/oauth.py)和[会话](yoke/auth.py)使用[独立的 ChatGPT 授权](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)。凭据保存在 `~/.config/yoke/chatgpt/auth.json`，目录权限 0700，文件权限 0600。Yoke 自动刷新并轮换令牌。`yoke login --new` 添加账号，`yoke login --account 1` 重新授权指定账号，`yoke auth logout` 清除当前账号的令牌并尝试远端撤销。不会导入 Codex 凭据。
- [模型适配器](yoke/chatgpt.py)调用[模型目录和流式 Responses 接口](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)。Yoke 自己管理对话、时间、Skill、工具审批、MCP 调度和结果回填。该路径无需安装 Codex CLI，也不会启动它。模型选择按 `--model`、顶层 `model`、`YOKE_MODEL`、本机 Codex 偏好、账号目录首个可见模型依次确定。显式指定不可用模型时会报错。仅匹配到偏好模型时沿用其推理档位，顶层 `model_reasoning_effort` 可覆盖。
- 默认读取 `$CODEX_HOME/config.toml` 或 `~/.codex/config.toml` 的偏好，设 `inherit_codex_preferences = false` 可关闭。直连托管检索使用实时搜索，继承到 `web_search = "disabled"` 时拒绝开启。检索和打开网页分别审批，核对返回事件的查询或 URL。取回的是模型摘要 `model_summary`，许可域限制 Yoke 提交的目标，无法约束服务内部网络。依赖原始 HTML 的 `release-check` 仍需 Brave 配置。
- 旧环境若没有 Yoke 账号记录且已配置 API Key 和模型，默认沿用 OpenAI API。可以显式指定 `--provider chatgpt`。登录过期、退出或直连请求失败都不会触发 API Key 重试。详见[直连验收记录](docs/native-acceptance.md)。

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

- [适配器](yoke/codex.py)从本机 Codex 的 config.toml 选择模型和推理档位，通过 [codex exec](https://developers.openai.com/codex/noninteractive/) 使用现有登录。默认沿用 web_search 模式，未配置时取 cached。明确禁用时不能由 Yoke 打开。当前支持内置 OpenAI 提供方，未加载 Codex profile 和自定义网关。
- 每次决策启动独立的临时只读进程，使用结构化输出选择一个 Yoke 工具。Yoke 负责校验、审批、调用及结果回填。只传入当前会话和已注册工具的描述，不读取 auth.json，不自动导入 Codex 的 MCP、插件或个人 Skill。每步均有 CLI 启动开销，适合小任务。模型可见输入会发送给 Codex 服务。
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

chat 用 /exit 退出。run 仅执行一轮。工作区默认是当前目录。读文件仅限工作区内非链接普通文件，新文件仅允许独占创建在已存在的 out/ 内。写入、联网、截图与桌面操作需逐次确认。无交互终端或 --json 遇到审批时停止，未开放永久自动批准。日志在 ~/.local/state/yoke/events.jsonl，含调用 ID、参数摘要、状态，不保留完整对话。退出码 0 表示完成，2 配置问题，3 权限阻塞，4 执行或核验失败，5 预算耗尽，130 取消。

## 按需开启能力

配置文件位于 `~/.config/yoke/config.toml`。以下各段均可省略。将 /ABS/yoke 换成本项目实际绝对路径，示例域名换为可信官网。只连接你信任的 MCP 进程，启动它就意味着允许其以当前账户运行，工具白名单无法隔离子进程本身。

```toml
timezone = "Asia/Shanghai"
skill_roots = ["/ABS/yoke/examples/skills"]
max_steps = 16
max_calls = 24
turn_seconds = 180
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

[desktop.lab]
app = "DraftPad"
transport = "isolated-worker"
```

- Skill 目录采用 `<name>/SKILL.md`。默认扫描 ~/.config/yoke/skills。自动路径先给模型索引，显式 `--skill 名称` 在第一步前加载。参考[示例](examples/skills/release-check/SKILL.md)。
- MCP 仅支持本地 stdio。工具通过白名单并被明确标为只读才可自动调用。示例 inventory 是测试服务，返回演示版本号。
- 上例的 [web] 未指定提供方，使用 Brave Search API 密钥。web_fetch 只接受搜索返回的结果 ID，目标必须使用 HTTPS、匹配许可域名并解析为公网地址。直接下载原文时拒绝代理重写的非公网地址和重定向。
- `--desktop lab` 仅在具备图像能力的模型、Docker 与本地测试镜像同时可用时使用。通过 Tk 控件事件操作隔离的 DraftPad，支持可打印 ASCII。不会控制 Mac 的其他应用。写入结果不确定时，该会话仍可观察，禁止再次输入和写文件。应先核查实际结果，再按需开始新会话。默认导出新草稿到 ~/.local/state/yoke/drafts/。
- 显式 `--skill release-check` 会开启[示例验收器](yoke/release.py)。输入必须符合演示协议，项目文件、inventory 返回及许可来源中的稳定版行缺一不可。仅接受 /<project>/stable 或 /downloads 路径，后一种必须以“项目名 stable”标题开头。多条候选按发布时间选择当天最新一条。页面行格式为 `1.4.4 2026-04-01T16:00:00Z`。该规则只适用于约定格式，普通网页调研勿指定这个示例 Skill。示例域名仅用于注入测试数据。

## 验证

```sh
python -m pytest -q
python -m pytest -q tests/test_story.py
```

主套件使用临时目录、模拟模型、本机回环 HTTP、真实 stdio 服务和受控替身。回环测试需要能监听 127.0.0.1 临时端口。仅在确认可调用相应服务后启用以下测试。真实模型测试会产生 API 费用，综合测试会向模型发送合成的项目资料及隔离应用截图。

```sh
YOKE_MODEL_TEST=1 python -m pytest -q tests/test_live.py -k auto_skill
YOKE_SEARCH_TEST=1 python -m pytest -q tests/test_live.py -k search
docker build -t yoke-draftpad:local -f Dockerfile.desktop .
YOKE_NATIVE_TEST=1 python -m pytest -q tests/test_desktop.py -k native
YOKE_STORY_TEST=1 python -m pytest -q tests/test_live.py -k 'six_runs or pixels_without_text'
```

最后一项要求模型从纯截图读出随机字符串，再用真实模型、真实 MCP、隔离桌面和固定网页数据跑三组正反例。真实搜索另行测试。详见[验收记录](docs/acceptance.md)、[原始用户故事](docs/02-harness-acceptance.md)和[设计稿](docs/01-python-cli-harness.md)。设计稿描述初始目标，实际支持范围以上述实现及验收证据为准。

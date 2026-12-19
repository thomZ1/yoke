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

在终端环境中设置 `OPENAI_API_KEY` 和 `YOKE_MODEL`，使用支持 Responses 函数调用的模型。可选 `OPENAI_BASE_URL` 只应指向你信任的兼容服务。不要把凭据写入本仓库。模型会收到任务、技能和工具读到的资料，请只选择适合发送给该模型的工作区。

```sh
yoke run --workspace examples '读 project.json，告诉我项目名和当前本地日期'
yoke run --workspace examples --json '读 project.json 并返回项目名'
yoke chat --workspace examples
```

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
- web_search 需要 Brave Search API 密钥。web_fetch 只接受搜索返回的结果 ID，目标必须使用 HTTPS、匹配许可域名并解析为公网地址。直连模式拒绝代理重写的非公网地址和重定向。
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

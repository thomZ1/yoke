# 从 chat 使用 MCP 与本机 Skill

Yoke 从 `~/.config/yoke/config.toml` 读取配置。修改后重新启动会话。`yoke doctor` 查看名称和配置，`yoke tools list` 会真正启动服务并协商工具目录。只有在确认命令、工作目录、环境和远端地址可信后才连接。工具白名单约束模型能发起的 RPC，子进程本身拥有启动用户的系统权限。

## macOS 桌面

自动发现不会从 Codex 引入同名 computer-use。默认使用 [Cua 任务授权](macos.md)。需要静态名单和逐次审批时，见 [Cua Driver 配置](../examples/cua.toml) 和 [实测边界](history/16-desktop-mcp.md)。保留模型设置，替换现有的同名表。电脑控制会把窗口截图、控件和标题发给当前模型，先核对应用与窗口。

## 直接使用 Codex 风格的服务声明

在用户 TOML 中写入下列表格，替换为可信的绝对路径。`yoke tools list` 检查实际连接结果。进入 `yoke` 后用 `/mcp` 区分已连接、会话关闭、配置禁用和连接失败。示例中的测试服务随仓库提供。

```toml
[mcp_servers.inventory]
command = "/ABS/yoke/.venv/bin/python"
args = ["/ABS/yoke/examples/inventory.py"]
enabled_tools = ["get_version"]
startup_timeout_sec = 10
required = false
```

- 也支持以 `url` 和 `bearer_token_env_var` 声明 Streamable HTTP，参见 [yoke.toml](../examples/yoke.toml)。`command` 可指定 PATH 中的已安装命令，拒绝从当前工作区自动解析可执行文件。进程参数可设 `args`、`cwd`、`env_vars`、`env`。
- 省略 `enabled_tools` 会发现所有兼容工具，空列表会关闭该服务。`disabled_tools` 优先。每次调用均需批准。启动失败默认给出警告，`required = true` 才会中止。`enabled = false` 同时阻止从 Codex 自动载入同名服务。显式声明在独立模式下仍然有效。
- 兼容以上字段子集。旧式 `[mcp.NAME]` 可细分只读授权。两种写法不要同名，也不要混用各自的授权字段。启用自配 Playwright 时可用 `[browser]` 下的 `enabled = false` 关闭额外的自动浏览器。

## 无参数入口

`yoke`、`yoke chat`、`yoke skills list`、`yoke tools list` 和 `yoke doctor` 在没有指定 --config 和 [imports.codex] 时读取用户的 Codex 配置。doctor 和技能清单不启动服务。聊天和工具清单实际启动已启用的兼容 MCP，每个自动发现服务启动超时上限 5 秒。服务启动本身会运行受信任的本机程序。自动发现的调用一律需要确认，模型不能自行把服务标为只读。源端禁用、工具名单和 Yoke 同名服务设置优先。关闭自动导入可在 `~/.config/yoke/config.toml` 加入

```toml
[imports.codex]
enabled = false
```

技能取自 ~/.agents/skills、Codex 用户和系统 skills 目录，以及启用插件缓存中最新数字版本的 skills 目录。尊重技能路径禁用项。仅发送名称和描述，加载后才发正文。不会扫描项目内的 MCP 配置，也不会批量执行插件脚本或复制登录态。自动导入 node_repl 时不会转发宿主浏览器授权变量。批准 JS 等同于允许运行所显示的代码，请核对全部参数。

启用浏览器插件时，Yoke 可以使用虚拟环境里已安装的 Playwright MCP，以独立 Chrome 配置启动。不会读取原用户的标签、登录态或插件私有管道。适配器安装位置为 `$VIRTUAL_ENV/browser/node_modules/@playwright/mcp/cli.js`，本次验证使用 0.0.88。新机器需具备 Node、Chrome 和该适配器。可用 `npm install --prefix "$VIRTUAL_ENV/browser" @playwright/mcp@0.0.88` 安装。仅开放导航、快照、点击、输入及关闭，每次操作单独确认。隔离浏览器配置不提供网络或系统隔离。

以下示例为手工覆盖。显式声明 [imports.codex] 后按指定名单处理。

## 先验证只读 stdio

下面的测试服务随项目提供。把 `/ABS/yoke` 替换为实际项目绝对路径。把表合并进配置文件，已有同名表时修改原表。

```toml
[mcp.inventory]
command = "/ABS/yoke/.venv/bin/python"
args = ["/ABS/yoke/examples/inventory.py"]
cwd = "/ABS/yoke"
tools = ["get_version"]
read_only = ["get_version"]
required = true
```

`yoke tools list` 应出现 `mcp__inventory__get_version`。进入 `yoke chat` 询问“请调用 inventory 查询 Orchid 登记的版本”。预期出现该工具的调用记录，结果为 `1.4.2`。这是测试库存中的登记值。

- `command` 和 `cwd` 要求绝对路径，可用 `~`。省略 cwd 时取命令所在目录。参数逐项传递，不做 shell 展开。
- `env_vars = ["SERVICE_TOKEN"]` 只从环境转交指定变量，缺失会启动失败。可用 `env = { REGION = "local" }` 追加静态值，静态值优先。SDK 还会保留一组基础环境变量。避免在文件里写入令牌。
- `startup_seconds` 默认为 10 秒，最大 120 秒。可选服务启动失败会警告，`required = true` 时停止。设 `enabled = false` 可直接跳过启动。
- `tools` 必须显式列出原始工具名。只把确认无需审批的只读工具放进 `read_only`。需要逐次确认的放进 `ask`。两组不得重叠。其余工具即使出现在目录中也会拒绝执行。不要仅凭服务自报的只读标签授予权限。

## 从本机 Codex 配置中选择服务

假设 Codex 的用户配置中已有 `[mcp_servers.inventory]`，可用以下内容替换上面的独立配置。选中服务后只在 Codex 中维护连接信息，Yoke 负责授权。

```toml
[imports.codex]
enabled = true
# config = "~/.codex/config.toml"
import_mcp = true
mcp_allowlist = ["inventory"]
import_skills = true
skill_allowlist = ["registry-check"]

[mcp.inventory]
tools = ["get_version"]
read_only = ["get_version"]
required = true
```

- 默认在 `$CODEX_HOME` 或 `~/.codex` 查找 config.toml。只读其中被选择的服务声明，忽略宿主插件、模型钥匙和授权缓存。命令是裸名称时通过当前 PATH 解析。支持 Codex 的 `startup_timeout_sec`。
- 缺省或空的 `mcp_allowlist` 不导入服务。源端 `enabled = false` 会阻止启动。工具名单与源端的 `enabled_tools` 取交集，再排除 `disabled_tools`。同名本地声明中不可混入新的命令、环境或 URL，以免误转发凭据。
- 只有显式开启 `import_skills` 才加入配置文件同目录的 `skills/` 和 `~/.agents/skills/`。省略 `skill_allowlist` 时扫描两处的所有有效 Skill，空数组则不导入。使用 `<name>/SKILL.md` 一层目录。遵循 [Codex 的停用配置](https://developers.openai.com/codex/skills/)中以完整 SKILL.md 路径标记的 `enabled = false`。重复名称全部禁用，符号链接不跟随。执行 `yoke skills list` 查看实际索引。
- 启用此功能即信任被选中的源配置，包括其后续变化。共享前检查环境变量名、程序路径和传入参数。需要固定服务定义时直接在 Yoke 中配置。

## 使用 Streamable HTTP

```toml
[mcp.tracker]
url = "https://mcp.example.org/mcp"
bearer_token_env_var = "TRACKER_TOKEN"
tools = ["lookup", "submit"]
read_only = ["lookup"]
ask = ["submit"]
```

替换为可信服务与真实工具名。在启动终端设置对应变量。公开服务可以省略令牌字段。只支持 HTTPS 或本机回环 HTTP，URL 不允许包含用户名、密码、查询参数或片段。SDK 负责握手、工具发现、调用、会话关闭和同源重定向。当前只接入工具，不支持 MCP OAuth 授权流程、自定义认证头、旧式独立 SSE 端点、资源和提示词。

`submit` 每次执行前都要确认，拒绝时不会向服务发送这一工具调用。非交互会话不会自动批准。执行中断导致结果未知时，先独立核对结果，避免重复提交。工具输出会进入模型上下文，只连接适合处理当前资料的服务。

## 验收

```sh
python -m pytest -q tests/test_mcp.py tests/test_mcp_extended.py tests/test_local.py
```

扩展测试使用临时 HOME、合成令牌和真实的本机回环 HTTP 端口。分别检查源端筛选、进程环境、目录、审批和服务收到的请求。未联系任何第三方 MCP 服务。

## 隔离浏览器

已用 [Playwright MCP](https://github.com/microsoft/playwright-mcp) 0.0.88 和本机 Chrome 验证。安装 Node 和 Chrome 后，在项目根目录运行 `npm install --prefix .venv/browser --ignore-scripts @playwright/mcp@0.0.88`。将以下两个路径换成 `command -v node` 和项目下的实际绝对路径。浏览器进程使用临时用户资料，不连接个人浏览器。隔离资料不能限制目标站点或操作范围，逐次检查 URL、页面内容与动作。

```toml
[mcp.browser]
command = "/opt/homebrew/bin/node"
args = ["/ABS/yoke/.venv/browser/node_modules/@playwright/mcp/cli.js", "--isolated", "--headless", "--browser", "chrome"]
tools = ["browser_navigate", "browser_snapshot", "browser_click"]
ask = ["browser_navigate", "browser_snapshot", "browser_click"]
startup_seconds = 30
required = true
```

在 `yoke chat` 用 `/mcp` 核对三个工具。页面跳转或点击可能只返回快照文件的链接，要求模型显式调用 browser_snapshot 读取操作前后的页面。截图、下载、执行 JavaScript 与连接已有浏览器均未包含在上例中。

回归入口为 `YOKE_PLAYWRIGHT_MCP="$PWD/.venv/browser/node_modules/@playwright/mcp/cli.js" python -m pytest -q tests/test_browser_live.py`。使用真实浏览器与 MCP、临时本机 HTTP 页和脚本模型。只在测试中批准这组针对本机页面的预定操作。

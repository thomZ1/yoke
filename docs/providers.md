# 模型接入

[路由](../yoke/runtime.py)决定用哪个提供方和模型。[协议转换](../yoke/providers.py)在请求边界进行，核心循环始终使用同一种消息和函数结果结构。未指定提供方时沿用旧版已配置的 API Key 环境，存在 Yoke 登录记录则优先用 ChatGPT。明确选择的路由发生错误后不会自动换服务。

| 提供方 | 如何选择 | 认证与协议 |
|---|---|---|
| ChatGPT | `yoke login` 后运行 `yoke chat` | 独立 OAuth，套餐，流式 Responses |
| DeepSeek | `yoke chat --provider deepseek` | DEEPSEEK_API_KEY，默认 deepseek-flash，非流式 Responses |
| OpenAI API | `yoke chat --provider openai --model <模型名>` | OPENAI_API_KEY，SDK Responses，可用 OPENAI_BASE_URL 覆盖。旧参数 responses 仍有效 |
| 自定义兼容服务 | `yoke chat --provider lab` | 按配置选择协议。HTTP 回环端点可以省略密钥 |
| Codex 兼容模式 | `yoke chat --provider codex` | 启动独立 CLI 进程，适用于旧场景 |

在 `~/.config/yoke/config.toml` 中按需选择。也可以通过 `--config PATH` 单独指定可信 TOML。它会替换用户配置，可能启动其中声明的命令。不要将密钥直接写入 TOML。

```toml
default_provider = "chatgpt"

[providers.deepseek]
model = "deepseek-flash"
protocol = "responses"

[providers.lab]
model = "your-local-model"
protocol = "chat_completions"
base_url = "http://127.0.0.1:8000/v1"
api_key_env = "LAB_API_KEY"
window_tokens = 32768
```

- 顶层 provider 优先于 default_provider。命令行 --provider 和 --model 优先于文件。切换到 DeepSeek 时忽略全局 OpenAI 模型、网关和密钥。提供方的 window_tokens 覆盖通用上下文设置。远程 URL 要求 HTTPS，本机回环可用 HTTP。只有使用 HTTP 的 localhost、127.0.0.1 和 [::1] 可省略 api_key_env。指定该字段后，缺少对应密钥仍会停止。
- 在 chat 内输入 `/model` 查看当前模型，`/model deepseek deepseek-v4-pro` 发起新会话。切换会丢弃未命名历史并重新连接工具。命名会话或有未确认动作时禁止切换。切换失败可用原命令重新启动。
- [DeepSeek 官方兼容表](https://api-docs.deepseek.com/zh-cn/guides/responses_api/)列出 Responses 字段、推理内容与模型间角色差异。适配器在该路径把 developer 映射为 system，省略 include 和 store，按原始结构回传服务生成的推理项。DeepSeek 自带的服务端联网工具未注册，联网可选 Brave 或单独配置 MCP。
- 自定义 responses 端点需支持标准函数输入和完成状态。chat_completions 适配文本与成组函数调用，将工具结果按 tool_call_id 送回。图片、厂商特有思考字段和特殊授权协议未做通用转换。DeepSeek 推荐使用默认 Responses 路径。
- 模拟协议测试可运行 `python -m pytest -q tests/test_routes.py tests/test_blueprint_acceptance.py`。设置 DEEPSEEK_API_KEY 后可显式运行 `YOKE_DEEPSEEK_TEST=1 python -m pytest -q tests/test_deepseek_live.py`。此项消耗 DeepSeek 账户额度，向模型发送一个临时随机标记，要求调用 read_file 并核对终答。


## 服务商管理与思考强度

默认入口是 `~/.config/yoke/config.toml`。参考[完整样例](../examples/yoke.toml)，合并所需配置。Yoke 不会自动加载当前项目里的 TOML。切换模型或服务商会开启空白对话。连接配置错误时保留原会话，远端是否接受请求需通过实测确认。

| 在交互终端里输入 | 效果 |
| --- | --- |
| `/provider`、`/provider help` | 选择服务商，查看管理命令 |
| `/provider add lab https://api.example.com/v1 my-model LAB_API_KEY responses` | 添加新名称。只填写环境变量名，密钥在启动 Yoke 前设置。修改时用 `edit` 替换 `add`，也支持 `chat_completions` |
| `/provider import gateway` | 从当前用户 Codex 配置中导入自定义 Responses 服务，已有名称不会覆盖 |
| `/provider lab`、`/model lab my-model` | 使用该服务的默认模型或指定模型。修改当前服务的配置后，执行 `/new` 重连 |
| `/provider models` | 查询当前 API 的 `/models`。列表用于选择，具体模型还要验证权限和函数调用。接口不支持列表时手动指定模型 |
| `/provider check` | 在独立的短会话中请求一次函数调用，再提交随机值验回填，会产生 API 用量 |
| `/effort`、`/effort low`、`/effort default` | 查看档位或立即调整，保留对话。`default` 省略 API 的强度字段 |
| `/settings save` | 只为当前工作区与配置路径保存偏好。保存的模型和强度不会跨普通模式、独立模式自动套用 |

启动参数 `--effort` 优先于交互终端保存的相同服务商和模型偏好，再依次取 `[providers.NAME]`、顶层 `model_reasoning_effort`、服务默认值。Responses 请求使用 `reasoning.effort`，Chat Completions 使用 `reasoning_effort`。不同模型支持的档位不同，可在服务商表中用 `efforts` 限制菜单和输入。只有 Responses 支持可选 `stream = true`。支持托管检索的 Responses API 可加 `[web]` 与 `provider = "responses"`，搜索和打开结果各自审批、单独请求、核验返回事件。网页内容是模型提取摘要。服务商不支持时关闭该配置。

### 搜索跟随模型服务

在用户配置中合并以下设置。已有 `[web]` 表时直接修改其中的字段。

```toml
[web]
provider = "auto"
```

用 `/model chatgpt gpt-6.3-astra` 切到已登录的订阅，再用 `/model lab my-model` 切回自己配置的服务。`/status` 显示当前检索后端。自动模式在 chatgpt 下使用订阅，在声明 Responses 协议或配置了默认 Responses 地址的 API 下使用当前 API，按该服务计费。协议匹配不保证网关支持托管搜索。若不支持，Yoke 不会转交其他服务。Chat Completions 和 Codex CLI 桥接在自动模式下不提供检索。固定后端和 `enabled = false` 仍有效。未设置 `[web]` 时原有默认行为不变。

Shell 中可以用 `yoke provider import gateway`、`yoke provider add ...`、`yoke provider edit ...`、`yoke models --provider gateway`、`yoke provider check --provider gateway --effort low`。管理命令写入用户配置，保留原有注释和其他表。首次添加且没有指定默认路由时设为默认。显式导入只读取 Codex 用户 TOML 中的自定义 API 配置，不复制订阅登录态。优先使用 `env_key`，否则把静态令牌保存到本机 `~/.config/yoke/keys/` 下的独立明文文件，目录权限 0700、文件权限 0600，按服务名和地址绑定。更换地址不会带上原来的托管密钥。不要把密钥目录加入版本控制或同步给他人。已授权启动的外部 MCP 进程有自己的系统权限。

## 独立模式与本地模型

`yoke --standalone` 是 `yoke chat --standalone` 的快捷入口。一次性执行用 `yoke run --standalone`。该模式跳过 Codex 发现和订阅鉴权，禁止切换到 chatgpt、codex 或使用其托管搜索。命令行直接选择其他 API 的例子是 `yoke chat --standalone --provider deepseek`，需要单独的密钥。独立模式下不带 `--provider` 的 `yoke models` 只列出配置路由，出现名称不代表服务已启动或有额度。`yoke login` 和 `yoke auth` 是单独的订阅账号管理命令。

一个可持续使用的独立配置如下，置于 `~/.config/yoke/config.toml`。默认的本地模型地址和名称可省略，命令行 `--model` 优先。显式 `--config` 仍可替换整个文件。

```toml
standalone = true
provider = "local"

[providers.local]
base_url = "http://127.0.0.1:8080/v1"
protocol = "chat_completions"
model = "default_model"

# 需要时启用已安装的隔离浏览器
[browser]
enabled = false
```

在 Apple Silicon 上，若已有 MLX 格式模型，可以在独立的推理环境运行以下服务。Yoke 本身不安装 MLX。示例关闭思考输出，仅监听本机端口，离线模式要求模型和分词文件已下载。

```sh
HF_HUB_OFFLINE=1 mlx_lm.server --model /absolute/path/to/model --host 127.0.0.1 --port 8080 --chat-template-args '{"enable_thinking":false}'
# 在另一个终端进入 Yoke 项目
yoke run --standalone --workspace examples --sandbox strict 'Call read_file with path project.json and return the value of the project field.'
```

本地模型需要能生成标准函数调用并正确处理工具回填。小模型的工具选择和多步任务能力需要逐项检查。Chat Completions 适配器只发送文本，可使用结构化 AX。macOS 视觉操作需图像兼容的 Responses 模型。手动配置的第三方 Responses 模型需显式声明 `vision = true`。独立检索可用 [Brave 配置](../README.md) 或自己的 MCP，默认不提供免费搜索服务。

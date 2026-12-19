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


## 独立模式与本地模型

`yoke --standalone` 是 `yoke chat --standalone` 的快捷入口。一次性执行用 `yoke run --standalone`。该模式跳过 Codex 发现和订阅鉴权，禁止切换到 chatgpt、codex 或使用其托管搜索。命令行直接选择其他 API 的例子是 `yoke chat --standalone --provider deepseek`，需要单独的密钥。独立模式下 `yoke models` 只列出路由，出现名称不代表服务已启动或有额度。`yoke login` 和 `yoke auth` 是单独的订阅账号管理命令。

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
YOKE_LOCAL_TEST=1 python -m pytest -q tests/test_independence.py -k random_file
```

本地模型需要能生成标准函数调用并正确处理工具回填。小模型的工具选择和多步任务能力需要逐项检查。Chat Completions 适配器只发送文本，可使用结构化 AX。macOS 视觉操作需图像兼容的 Responses 模型。手动配置的第三方 Responses 模型需显式声明 `vision = true`。独立检索可用 [Brave 配置](../README.md) 或自己的 MCP，默认不提供免费搜索服务。

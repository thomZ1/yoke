# ChatGPT 直连验收

## 真实订阅推理

已登录的 Yoke 账号使用 `gpt-6.3-astra` 首次运行通过，`1 passed in 18.56s`。测试默认跳过。运行以下命令会使用当前登录并消耗订阅额度。

```sh
YOKE_CHATGPT_TEST=1 .venv/bin/python -m pytest -q -s tests/test_chatgpt_live.py
```

测试通过常规 Auth 实例使用当前账号，在临时 HOME 下运行 CLI，隔离个人配置和工作区。技能正文、项目文件和库存服务分别提供随机核验标记、项目名和版本。模型仅从任务描述和可用技能索引开始，依次成功调用 `load_skill`、`read_file`、`mcp__inventory__get_version`。

- HTTPX 记录了对 `api.openai.com` 的一次模型目录请求和四次 Responses 推理请求。
- CLI 只启动了一个库存服务子进程。独立日志记录一次 `get_version` 调用，参数为 `{"project":"Iris5a0e1adbe6"}`。
- CLI 返回码为 0。终答逐字匹配 `Iris5a0e1adbe6 | 2.97.2973 | check-3b5717cf4bd2aaac`。

本机首次浏览器授权已单独完成，`yoke auth status` 返回已登录且套餐授权生效，`yoke models` 返回 9 个可见模型。上述独立验收使用已有登录。另用默认 CLI 读取 `examples/project.json`，返回 Orchid。仅对 `gpt-6.3-astra` 做了真实推理。

## 托管检索与完整演示

```sh
YOKE_CHATGPT_WEB_TEST=1 .venv/bin/python -m pytest -q tests/test_native_web_live.py
.venv/bin/python examples/chatgpt_demo.py
```

这两项也会消耗当前账号额度。网页测试首次在校验搜索事件时失败。实际响应把完整结果放在 `response.output_item.done` 中，最终 `response.completed` 的输出列表为空。适配器现在先暂存完整项，收到成功结束事件后才允许按索引重建空列表。断流、失败、缺号或重复索引均有拒绝测试。修复后真实搜索和打开页面测试通过，耗时 12.61 秒。

交互演示经两次联网确认，依次完成 `load_skill → read_file → mcp__inventory__get_version → web_search → web_fetch`，退出码 0。临时项目提供 Python，测试 MCP 提供版本 3.12.0。演示代码核对五个成功事件、独立 RPC 日志和最终链接。人工核对终答中的日期为 2023 年 10 月 2 日，与 [Python 3.12.0 发布页](https://www.python.org/downloads/release/python-3120/)一致。网页工具核实打开事件后返回摘要，未下载原始 HTML。

## 全量回归

`YOKE_TEST_LOOPBACK=1 .venv/bin/python -m pytest -q -rs` 通过 101 项测试及 42 项子测试，跳过 9 项。回环模式使用本机 TCP 回调和合成身份。跳过项中的 ChatGPT 推理与联网两项已在上面单独实测。其余 7 项依赖旧 Codex 模式、API Key、Brave 或 Docker 桌面环境，本次未运行。`python -m pip check` 未发现依赖冲突。

## 离线回归

在项目根目录执行以下命令。

```sh
.venv/bin/python -m pytest -q tests/test_native_acceptance.py
```

本次结果为 `3 passed, 3 subtests passed`，耗时 3.94 秒。测试使用临时 HOME，在私有目录写入合成登录记录，运行真实的 CLI 入口、Auth、Session、技能加载和本地 MCP 服务。HTTPX 传输层在进程内模拟[账户模型目录与流式推理](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)。未打开浏览器、读取个人登录或消耗订阅额度。

### 离线核对结果

| 情形 | 验收证据 |
| --- | --- |
| 正常查询 | 请求一次模型目录，完成四轮推理。依次成功调用 `load_skill`、`read_file` 和 `mcp__inventory__get_version`。每轮核对 `yoke` 命名空间下的函数定义、历史调用参数、对应的 `call_id` 和工具输出。 |
| 独立核验 | `examples/inventory.py` 的日志只有一条 `["get_version", {"project": "Orchid"}]`。最终 `turn.end` 输出 `Orchid \| 1.4.2 \| CHECK-47`。最终文本由模拟服务预设，日志和请求历史分别验证实际调用与结果回传。 |
| 缺少登录 | 即使环境中存在备用 API 密钥，显式选择 `--provider chatgpt` 仍提示登录并以非零状态退出，HTTP 请求数为零。 |
| 未完成的调用 | 在 `response.output_item.done` 之后分别模拟断流、`response.incomplete` 和订阅限额导致的 `response.failed`。三种情况均退出 4，只有一次推理请求，无工具调度事件或库存 RPC。 |

测试仅允许启动库存服务子进程。每条 HTTP 请求必须使用合成的订阅令牌，目标限定为 `GET https://api.openai.com/v1/models` 和 `POST https://api.openai.com/v1/responses`。环境中的 `OPENAI_BASE_URL` 指向无效测试地址。测试还检查推理使用 `stream=true`、`store=false`，标准输出和错误输出都不包含合成凭据。

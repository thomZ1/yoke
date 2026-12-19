# 本轮验收故事与判据

先固定基线和判据，实施后追加结果。每项需说明真实环境、模型、动作证据和未覆盖范围。

| 编号 | 用户故事 | 正例与反例 |
| --- | --- | --- |
| M1 | 我在终端看电脑控制条件 | 无参数启动 yoke，查看状态、模型和工具。能分别判断 AX、截屏、输入权限。拒绝授权时不能伪造成功。 |
| M2 | 我希望操作已有的 Mac 应用 | 固定可信应用，观察结构、按元素引用操作、重新观察。拒绝禁用应用、过期引用和不安全目标。若本机无权限，记录真实拒绝并单列未验收的动作。 |
| M3 | 我希望在安全环境验证完整的 Mac 控件操作 | Terra 从真实终端操作原生测试窗口，输入随机文本、保存并回读。用独立文件或控件读数比对；不发布，不碰用户文档。 |
| M4 | 我希望收紧模式立即生效 | 进入 Plan、关闭 computer、切到 read-only 或 strict 后不可调用，撤销或拒绝审批不触发真实输入。 |
| M5 | 我不用 Codex 和订阅 | 空白 HOME，禁用宿主发现，无订阅令牌，走独立 Provider。验证模型收到工具、实际调用有后果、工具结果回填。隔离协议测试与真实模型分列。 |
| M6 | 我希望验证旧的六个缺口 | DeepSeek 随机标记、Docker 双布局保存重开、OpenAI API Key 自动 Skill、Brave 原文、纯视觉随机数、三个项目各一正一反。正例只保存一次，反例不输入，任何情况不发布。保留原测试的模型、网络和环境分类。 |

## 本轮实测

先提交设计和判据，再由两名开发 Agent 分别完成 AX 与 AppKit，一名独立验收 Agent 做黑箱和复查。主线程在 macOS 27.2.1 的真实终端、隔离本机模型和容器内分别检验。审批由测试驱动逐条核对指定应用、目标键和测试短语，其他动作拒绝。结果不依赖模型自报。

| 项目 | 执行和独立证据 |
| --- | --- |
| M1 | 已授权的 Terminal.app 中直接执行 `yoke`，输入 `/model chatgpt gpt-6.1-terra` 和 `/status`。AX 与模拟输入开启，录屏关闭。另一启动环境三项均关闭，拒绝读取。没有额外要求全屏录制。 |
| M2 计算器 | 0 → 按一次 7 → 回读 7，4 步 15.2 秒。用系统标识适配本地化按键后，依次按加号、2、等号，每次重新观察，8 步 27.2 秒。首次校验只预期一行而失败。再次独立读出两个 AXStaticText，分别为 `7 + 2` 和 `9`，与最终回答一致。 |
| M2 文本编辑 | 本地检查 TextEdit 未运行，启动后确认是空白未命名窗口。Terra 观察、填入 `Yoke-AX-9c6331891a`、重新观察，4 步 16.4 秒。独立读回逐字一致，填入后的窗口不再提供 fill。未调用保存，未截图。 |
| M3 | 全屏终端执行 `yoke chat --desktop pad`，切换到 Terra。自有 AppKit 窗口依次观察、聚焦、输入、保存、重新打开、重新观察，7 步 21.7 秒。独立文件内容等于 `Yoke-b3d20ab476`。 |
| M4 | [独立终端验收](independent-macos-qa.md)覆盖拒批、Plan、read-only、strict 和关闭 computer。审计均无实际执行。单测还验证更换窗口、权限撤回、旧引用和安全输入控件。 |
| M5 隔离 | 临时 HOME、无订阅或 API 密钥，真实 PTY 和库存 MCP 加受控 HTTP 对端，九项黑箱通过。检查无订阅目录访问、无 Authorization、读写回填、技能和 MCP 的真实输出。 |
| M5 真模型 | 另用 MLX LM 0.32.2 与 [Qwen3 0.6B 4bit](https://huggingface.co/mlx-community/Qwen3-0.6B-4bit/tree/73e3e38d981303bc594367cd910ea6eb48349da8)，验证权重 SHA256 后断开模型下载，使用空白 HOME、`yoke --standalone`、127.0.0.1 服务。只读任务的提示里没有目标答案。两个会话各仅批准一次 computer_ax_read，分别读回 TextEdit 上述随机文本和计算器 `7 + 2 = 9`，2 步 1.6 秒、2 步 0.9 秒。已退出模型服务。 |

### 本地模型能力边界

早期测试给 0.6B 模型发送完整控件树时，它反复请求观察，未正确作答。只读接口只返回文本并使原控件引用失效。真实读数通过的两项任务均使用新接口。跨应用写入用 Terra 验证，本地小模型未完成同等写入验收。随机文件测试曾逐字通过一次，但连续三轮复测中都给正确标记加了说明，严格断言失败。另有一次中文提问跳过工具猜错项目名。打开模型思考时还出现参数错误和输出截断。保留严格测试，不宣称小模型稳定。

### M6 六项原缺口

| 验收 | 结果 |
| --- | --- |
| DeepSeek 在线随机标记 | 缺 DEEPSEEK_API_KEY，原厂未验。兼容协议和本机模型实测分开记。 |
| Docker 原生双布局 | 通过。位置偏移与缩放分别为 15 / 1.2 和 100 / 1.8。两轮均核对 PNG、输入、保存、导出、重开，保存一次且发布零次。原镜像逐包下载慢，本机用相同 Debian 基底和依赖清单，按 APT 签名索引核验 118 个包，离线安装，使用仓库的 worker 和入口。启动卡住后增加 --init 和读帧超时，专项 5 项通过。 |
| OpenAI API Key 自动 Skill | 缺 OPENAI_API_KEY，原厂未验。Terra 初测错选 registry-check。补充分工描述后保留原题，连续三次正确加载 release-check 并读出 Orchid，随后综合复测也通过。 |
| Brave 原文 | 缺 BRAVE_SEARCH_API_KEY，未验。模拟网站和已有套餐检索记录不能替代这一路径。 |
| 纯视觉随机数 | Terra 分别读取原生 AppKit 和 Docker 的 PNG。只发截图和提问，两次均逐字匹配随机生成的八位字符。没有采集其他应用画面。 |
| 三正三反 | Terra 分别在 AppKit 和 Docker 各跑六轮。Orchid、Lily、Rose 当天稳定版均只保存一次并重开核对，前一天的反例均在输入前停止且无文件。使用真实模型、Skill、临时文件、stdio MCP、窗口和磁盘，搜索结果与发行页为固定测试数据。 |

### 复测入口

在已安装依赖的项目根目录运行。原生窗口测试会打开临时窗口，Docker 需要 yoke-draftpad:local，Terra 测试会使用套餐额度。验收脚本仅向模型发送合成数据和实验窗口截图。

```sh
YOKE_COCOA_TEST=1 YOKE_NATIVE_TEST=1 python -m pytest -q tests/test_cocoa.py tests/test_desktop.py
YOKE_LIVE_PROVIDER=chatgpt YOKE_MODEL=gpt-6.1-terra YOKE_LIVE_DESKTOP=docker YOKE_MODEL_TEST=1 YOKE_STORY_TEST=1 python -m pytest -q tests/test_live.py -k 'auto_skill or pixels_without_text or six_runs'
```

将 YOKE_LIVE_DESKTOP 改成 pad 可用自有窗口。去掉 YOKE_LIVE_PROVIDER 会选择原始 API Key 路径，请先核对密钥和模型。真实终端复测前查看 [Mac 控制边界](macos.md) 和 [独立模型说明](providers.md)。

### 回归与单独验收

最终回归显式启用 AppKit、Docker、回环 HTTP 和隔离 Chrome，255 项通过，42 个子测试通过，11 项按开关跳过，耗时 59.10 秒。跳过项包括直接按键的 AX 测试、订阅直连、两项 Codex 兼容、DeepSeek、本地模型逐字断言、自动技能、视觉、Brave、六轮任务和原生联网。跳过数统计的是本次回归用例，独立实测另列。Docker 的 Terra 单独复测为 3 项与 6 个子测试通过，用时 215.37 秒。

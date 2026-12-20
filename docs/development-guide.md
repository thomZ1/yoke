# 从一个工具调用到 Yoke 开发自己

这份指南沿着项目实际遇到的问题读代码。主线以本地 Git 的第一父提交为准，讲解对应架构里程碑 `40d4de2`。只想运行产品看[快速使用](../README.md#快速使用)，查具体功能看[地图](feature-map.md)，准备二期开工看[路线图](roadmap.md)。

## 先用十分钟看见 Harness

最早的问题是「如果只保留模型、工具和执行循环，还需要写什么？」先把模型换成可预测的函数，就能把模型推理和程序行为分开观察。

在按 README 安装好依赖的仓库根目录运行以下命令。这个例子不访问模型服务。

```sh
python examples/minimal.py
```

打开 [minimal.py](../examples/minimal.py)，从末尾的 `session.turn("Orchid")` 逆着读。这里有两个同样重要的角色。脚本函数 `model` 只知道该问哪个工具，Python 函数 `inventory` 才持有项目与版本的对应关系。

| 终端事件 | 代码里发生了什么 | 自己可以核对什么 |
|---|---|---|
| turn.start → model.request 1 | 组装消息与工具描述，模型看到 Orchid 和 inventory 的参数格式 | 传给模型的是描述，函数对象留在本地 |
| model.response → tool.request | 模型返回 function_call，名称 inventory，参数是编码后的 JSON，call_id 为 demo | 此时还没查到版本 |
| policy.decision → tool.start → tool.end | 参数通过检查，策略允许读操作，调用 inventory | 示例把审批回调设为一律拒绝，依然成功，因为此读操作无需问人 |
| model.request 2 → model.response → turn.end | 运行时把工具输出和原调用配对，模型从最后一项的 output 解出版本 | 只有一次工具执行，两次模型决策，退出码 0，答案 1.4.2 |

**动手练习**　在临时副本里只改 inventory 的版本值再运行。观察最后一行断言为什么失败。同步更新预期值后，在 model 中将第二次请求的 `history[-1]` 打印出来，找出 `call_id` 和 `output`。只在离线示例打印上下文，真实历史可能含项目隐私。

## 开发轨迹与取舍

运行 `git log --first-parent --reverse --oneline` 能按顺序重走主线。用 `git show --stat 40d4de2` 查看最后一次收敛。早期设计记录保留当时的做法，今天可用的入口以功能地图为准。

| 当时遇到的问题 | 做了什么决定 | 回看代码和证据 |
|---|---|---|
| 怎样证明一个最小循环真的工作？ | 先写用户故事，再做有上限的循环、工具审计、stdio MCP 和按需加载的 Skill。用随机标记核对结果，防止模型猜答案 | `43ffcb3`、`841b9ce`、`2a0dd89` · [最初方案](history/01-python-cli-harness.md)和[验收](history/02-harness-acceptance.md) |
| 通过 codex exec 取得回答，究竟谁在调度工具？ | 分离登录、模型协议和调度。先直连模型，再支持用户自己的 API、思考强度和 MCP 配置。Yoke 决定哪些工具可见、谁能执行及何时停止 | `63b2113` → `a70546b` → `e421423` · [供应商实测](history/13-provider-workbench.md) |
| 纯聊天看不到正在做什么，联网失败也很难定位 | 把请求、审批和工具结果做成可观察事件。工作台负责展示模式、模型和动作。把获取搜索结果和读回网页分开验收 | `1251443`、`ae0a376` · [终端](history/05-terminal.md)和[默认启动](history/06-default.md) |
| 保护 .venv 和 .git 后，怎么完成真实开发？ | 区分普通 Shell、受控项目任务与后台进程。用测试先红后绿和工作区外写入被拒这两类证据一起验收 | `1d0e166`、`fc3cd27` · [项目沙箱](history/11-project-shell.md)和[后台任务](history/19-jobs.md) |
| Finder 改名和 TextEdit 重开时焦点漂移，难道给每个应用写工具？ | DraftPad 留作测试。桌面统一走 Cua Driver。Yoke 管授权范围、窗口观察和结果复核。连续任务复用有限授权，目标变化重新判断 | `fb6495e` → `58962c4` → `eb1b4e0` → `946381b` · [授权](history/18-desktop-grants.md)和[现行接入](macos.md) |
| 如何让 Yoke 接手自己的开发，又能中断和撤销？ | 先引入文件编辑、项目记忆和只读并行，再加检查点、后台任务、隔离开发和独立审查。最后统一配置和会话组装，去掉旧控制路径 | `781cfd9` → `f8f0e53` → `40d4de2` · [五阶段](history/19-five-stages.md)和[收敛结果](history/24-results.md) |

## 读懂主循环

下面是去掉异常分支的阅读提纲。实际调用见 [Session](../yoke/core.py)。建议依次在 record、authorize 和下一轮 request 打断点。

```text
cli.open_session  组装模型、策略、工具、项目和事件回调
  Session.turn    管理整轮时限、取消和收尾
    begin         写入指令、时钟、工作目录与用户输入
    loop
      catalog → Context.request → record
        有调用 → run_tools → dispatch → 写入配对结果 → 回到 catalog
        无调用 → finish → 返回答案或要求补充验证
```

### 1. 组装只做一次，工具目录每步刷新

[cli.py](../yoke/cli.py) 的 build 和 open_session 把外部依赖注入 Session。终端与非交互命令共享这条路径。[runtime.py](../yoke/runtime.py) 选择模型路由，[providers.py](../yoke/providers.py) 适配协议。独立模式排除 Codex 自动导入，显式配置的外部 API 仍会计费。

[SkillStore](../yoke/local.py) 先展示技能目录，命中后才加载正文。[MCP 桥](../yoke/mcp_bridge.py) 向服务协商可调用工具。Skill 可以教模型先查哪个字段，真正查询库存还需要工具权限。每步刷新目录让策略变化能及时反映到下一次请求。长轮次中，时钟间隔达到五分钟或日期、时区变化时补充时间。

### 2. 模型提议，运行时逐个执行

record 先查整批调用的 ID 和名称，空白、重复或已用过的 ID 会中止整批。随后 [tools.authorize](../yoke/tools.py) 逐个校验参数、作用类型、资源和授权。审批后再次准备资源，路径指向已经变化就拒绝。整批身份校验不提供事务回滚，第二个调用参数错误时第一个可能已经完成。

[policy.py](../yoke/policy.py) 判断当前能否使用工具与是否需要询问。[sandbox.py](../yoke/sandbox.py) 限制受控进程能访问的资源。审批一次命令并不会把所有外部 MCP 进程都装进同一沙箱。桌面输入还会改变后续观察条件，同批连续输入会受到限制。

### 3. 把失败当成状态处理

默认循环上限为 16 步、24 次工具调用，配置和任务预算还可以进一步约束。重点看 turn 尾部如何关闭 pending。已发出但结果未知的写操作需要保留未决标记。否则一次网络断开或进程退出就可能变成两次写入。

[真实中断案例](history/20-qa.md)中，验收器看到脚本已追加一行便强制退出。恢复时 Yoke 看到 unknown_effect，拒绝重复执行。人核对文件后才确认任务。这里最有价值的断言是磁盘仍只有一行。

### 4. 分清四种容易混淆的状态

| 想解决的问题 | 读哪段代码 | 生命周期 |
|---|---|---|
| 每次都遵守项目约定 | [project.instructions](../yoke/project.py) | 从 Git 根到工作目录读取 AGENTS 文件，受大小限制 |
| 下次新对话还记得我的决定 | [Project.change](../yoke/project.py) | /memory add 手动持久化，按工作目录真实路径隔离，最多 4096 个 UTF-8 字节。换工作树通常读不到原笔记 |
| 这一轮历史太长 | [Context.compact](../yoke/context.py) | 压缩对话，保留调用配对。Session.memory 指向这层上下文 |
| 进程退出后接着执行 | [sessions.py](../yoke/sessions.py) 和 [tasks.py](../yoke/tasks.py) | 具名会话恢复目标、步骤、预算与未决事项。新会话的项目笔记由 Session.project 提供 |

### 5. 两种子代理承担不同责任

[parallel_agents](../yoke/agents.py) 将一到四个明确的只读任务交给独立会话，适合并行找证据。[worktrees.develop](../yoke/worktrees.py) 从 HEAD 创建临时工作树，先由开发者编辑，再由只读审查者看补丁。开发者和审查者都没有 Shell。临时树随后移除，提案保留在当前会话，应用后仍需外部测试和 Git 提交。

[真实自我开发记录](history/22-qa.md)里，Yoke 在克隆中给自身增加思考强度轮转函数，验收者还主动制造冲突并检查撤销。这个实验验证了流程，不能据此认定实验函数已随产品发布。

## 想复用这个样板，先改哪里

1. 新增只读工具时仿照 inventory，声明 schema、effect 和执行函数。在独立模块实现，接入 build 后核对策略分组。先测非法参数和拒绝，再测成功回填。
2. 新增模型时先验证一次函数调用和一次结果回填。只得到一段自然语言回答，还无法证明协议适配成功。
3. 新增有副作用的能力时先写一条失败故事。审批过后目标被替换怎么办？执行一半进程退出怎么办？用独立观察者核对磁盘或服务状态。
4. 需要 Yoke 自己实现下一项功能时，按[二期实战手册](history/rsi-lab.md)分开发、审查、实测、人工合入四步。保持原验收条件独立于生成的补丁。

## 一期封存口径

`40d4de2` 是架构里程碑，包元数据仍为 0.1.0。[当时回归](history/24-results.md)为 475 通过、0 失败、0 跳过、7 项供应商测试未选。生产 Python 从 9198 行减到 8321 行。真实 PTY 记录不能证明 Terminal.app 的字体和色块表现，收敛轮桌面实测仅覆盖拒绝与批准观察。查具体覆盖范围请以各轮记录为准。

[架构速查](architecture.md) · [验收操作](testing.md) · [二期调研与路线图](roadmap.md)

"""Full-screen frontend. One queue serializes UI actions, never model or tool semantics."""

import asyncio
import time

from prompt_toolkit.application import Application
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import FormattedTextControl, HSplit, Layout, Window
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
from prompt_toolkit.widgets import TextArea

from . import commands, view
from .tools import Stop, dump
from .workbench import Route

ROUTE_COMMANDS = ("/provider", "/model", "/models", "/new", "/clear")

# Pure inspections are temporary. Changes, errors, approvals and tool results stay in history.
INSPECTIONS = {
    "/help",
    "/status",
    "/context",
    "/task",
    "/memory",
    "/memory stats",
    "/memory list",
    "/worktree",
    "/jobs",
    "/computer",
    "/skills",
    "/hooks",
    "/mcp",
    "/provider help",
}

STATUS = {
    "completed": "完成",
    "cancelled": "已中断",
    "failed": "失败",
    "blocked": "已阻止",
    "config": "检查配置",
    "limit": "达到上限",
}


class Terminal:
    def __init__(self, args):
        self.args = args
        self.session = self.route = self.next_skill = None
        self.task = self.decision = None
        self.queue = asyncio.Queue()
        self.draft = None
        self.changing = False
        self.started = time.monotonic()
        self.state = dict(
            mode="…",
            provider="",
            workspace=str(args.workspace.resolve()),
            history=[],
            busy=True,
            activity="正在启动",
            scroll=0,
            detail=True,
            step=0,
        )
        self.inspection = ""
        self.panel = ""
        self.editor = TextArea(
            height=2,
            multiline=True,
            history=InMemoryHistory(),
            prompt=[("class:prompt", "  ❯ ")],
            read_only=Condition(lambda: bool(self.decision or self.panel not in ("", "slash"))),
            input_processors=[
                ConditionalProcessor(
                    AfterInput([("class:placeholder", "输入任务，或按 / 选择命令")]),
                    Condition(lambda: not self.text and not self.decision and not self.panel),
                )
            ],
        )
        self.editor.buffer.on_text_changed += self.filter_commands
        body = Window(FormattedTextControl(self.draw), wrap_lines=False, always_hide_cursor=True)
        footer = Window(FormattedTextControl(lambda: view.footer(self.state, self.size()[0])), height=1)
        self.app = Application(
            layout=Layout(HSplit([body, self.editor, footer]), focused_element=self.editor),
            full_screen=True,
            style=view.STYLE,
            key_bindings=self.keys(),
            min_redraw_interval=0.025,
            terminal_size_polling_interval=0.3,
        )
        self.app.ttimeoutlen = 0.08
        self.app.timeoutlen = 0.2

    @property
    def text(self):
        return self.editor.buffer.text

    def size(self):
        size = self.app.output.get_size()
        return size.columns, max(1, size.rows - 3)

    def draw(self):
        self.state["elapsed"] = time.monotonic() - self.started
        return view.render(self.state, *self.size())

    def refresh(self):
        if self.session:
            s = self.session
            stats = s.memory.stats()
            self.state.update(
                provider=s.cfg["provider"],
                model=s.cfg.get("model") or s.cfg["provider"],
                effort=s.cfg.get("model_reasoning_effort") or "default",
                session=s.cfg.get("session"),
                mode=s.policy.mode,
                sandbox=s.policy.sandbox,
                tools=len(s.policy.visible_tools()),
                mcp=sum(s.policy.servers().values()),
                tokens=stats["estimated_tokens"],
                window=stats["window_tokens"],
            )
        self.app.invalidate()

    def note(self, text, kind="info"):
        if self.inspection and kind == "info":
            self.state["guide"] = self.inspection
            self.state.setdefault("details", []).append(text)
            self.app.invalidate()
            return
        self.close_guide()
        history = self.state["history"]
        history.append((kind, text))
        del history[:-300]
        self.state["scroll"] = 0
        self.app.invalidate()

    def warn(self, text):
        self.note(text, "error")

    def progress(self, text):
        self.state["activity"] = text
        self.app.invalidate()

    def observe(self, row):
        """Only show confirmed events. Don't copy tool payloads into the transcript."""
        kind = row["type"]
        if kind == "model.request":
            self.state["step"] = row["step"]
            self.progress("正在请求模型 · " + self.state["model"])
        elif kind == "model.retry":
            self.note(f"请求失败 {row['reason']} · 第 {row['attempt']} 次尝试 · {row['model']}")
        elif kind == "model.response":
            self.progress("正在处理模型响应")
        elif kind == "worktree.verify":
            outcome = "通过" if row["passed"] else "失败"
            self.note(f"隔离测试 · 第 {row['attempt']} 次 · {outcome}")
        elif kind == "memory.recall":
            self.note("已召回项目经验 " + " ".join(f"#{n}" for n in row["ids"]))
        elif kind in ("agent.start", "agent.end"):
            status = "开始" if kind == "agent.start" else "结束"
            role = row.get("role", "")
            self.note(f"子任务 {row['agent']} · {status}" + (f" · {role}" if role else ""))
            self.progress("并行分析中" if role else "隔离开发与审查")
        elif kind == "tool.request":
            self.progress("正在检查权限 · " + row["name"])
        elif kind == "tool.start":
            task = f"{row['app']} · 第 {row['action']} 次 · " if "action" in row else ""
            self.progress("正在执行 · " + task + row["name"])
            if self.state["detail"]:
                self.note(f"{row['name']}  ·  {row['source']}", "tool")
        elif kind == "tool.reviewed":
            self.note("窗口观察已核实预期结果", "ok")
        elif kind == "tool.end" and row["status"] == "awaiting_review":
            self.note(f"{row['name']}  ·  已发送，等待观察核实")
            self.progress("等待窗口核验")
        elif kind == "tool.end":
            ok = row["status"] == "ok"
            suffix = f"完成 {row['duration']:.2f}s" if ok else row["status"]
            if "exit_code" in row:
                ok = row["exit_code"] == 0
                suffix = f"退出码 {row['exit_code']} · {row['duration']:.2f}s"
            self.note(f"{row['name']}  ·  {suffix}", "ok" if ok else "error")
        elif kind == "context.compact":
            self.note(f"压缩上下文 · {row['before_bytes']:,} → {row['after_bytes']:,} B")
        elif kind == "context.retry":
            self.progress("上下文已缩减 · 正在重试")
        elif kind == "turn.end":
            if row["code"] == 0:
                self.note(row["answer"], "assistant")
            elif row["answer"] != "denied":
                self.warn(row["answer"])
            self.progress(
                f"{STATUS.get(row['status'], row['status'])} · {row['step']} 步 · {view.duration_text(time.monotonic() - self.started)}"
            )

    async def approve(self, tool, args, target):
        self.decision = asyncio.get_running_loop().create_future()
        info = f"{tool.name}  ·  {tool.source}  ·  {tool.effect}"
        if tool.source == "mcp:computer-use":
            info += "\n电脑控制 · 窗口内容或截图可能发送给当前模型，请核对目标"
            if tool.name == "desktop_request":
                desktop = self.session.policy.desktop
                info += f"\n授权模式 {desktop.mode} · observe 查看 · navigate 导航 · control 启动、编辑及保存（可能切换前台）"
                info += "\n允许读取所选应用的窗口列表和首个目标窗口。高风险操作另行确认或禁止。"
                if pins := self.session.cfg.get("computer", {}).get("windows"):
                    info += "\n窗口限制 " + dump(pins)
            if tool.name == "mcp__computer-use__hotkey":
                info += "\n发送快捷键可能触发 macOS 自动化授权，请核对请求方和目标应用"
        if tool.name in ("apply_patch", "edit_file", "rollback_file") and tool.source == "builtin":
            info += "\n文件  " + dump(args["path"]) + "\n" + target["diff"]
        elif tool.name == "write_file" and tool.source == "builtin":
            info += "\n新建  " + dump(args["path"]) + "\n内容  " + dump(args["text"])
        else:
            if target is not None:
                info += "\n目标  " + dump(target)
            info += "\n参数  " + dump(args)
        key = self.session.policy.grant_key(tool, args, target)
        reusable = bool(key)
        scope = self.session.policy.desktop.mode if tool.name == "desktop_request" else None
        self.state.update(approval=info, scroll=0, reusable=reusable, desktop_scope=scope)
        self.progress("等待批准")
        try:
            return await self.decision
        finally:
            self.decision = None
            self.state.update(approval="", scroll=0, reusable=False)
            self.app.invalidate()

    async def switch(self, args):
        route = Route(args, self)
        session = await route.open()
        if self.session:
            session.policy.takeover = self.session.policy.takeover
        old = self.route
        self.route, self.session, self.args = route, session, args
        self.next_skill = None
        self.state["detail"] = session.cfg["terminal"].get("detail", True)
        if old:
            self.state["history"].clear()
            pending_text = self.editor.buffer.document
            self.editor.buffer.history = InMemoryHistory()
            self.editor.buffer.reset(document=pending_text)
            self.draft = None
            await old.close()
            self.note("已开启新对话 · 未转发上一段历史")
        if len(session.history) > 1:
            self.note(f"已恢复 {session.cfg['session']} · {len(session.history)} 条上下文记录")
        self.refresh()

    def close_guide(self):
        if self.state.pop("guide", None):
            self.state.pop("details", None)
            self.state["scroll"] = 0

    def open_menu(self, name, title, rows):
        self.close_guide()
        self.panel = name
        self.state.update(menu=title, choices=rows, selected=0, scroll=0)

    def dismiss(self):
        self.panel = ""
        self.state.update(menu="", choices=[], selected=0)

    def filter_commands(self, buffer):
        if self.panel not in ("", "slash"):
            return
        text = buffer.text
        if text:
            self.close_guide()
        if text.startswith("/") and " " not in text and "\n" not in text:
            query = text[1:].lower()
            rows = [("/" + k, v) for k, v in commands.COMMANDS.items() if query in k or query in v]
            rows.sort(key=lambda row: row[0] != text)
            self.open_menu("slash", "命令", rows)
        elif self.panel == "slash":
            self.dismiss()

    def exit(self):
        self.app.exit(result=0)

    async def handle(self, text):
        self.close_guide()
        if text is None:
            await self.switch(self.args)
        elif text.startswith("/"):
            if text in INSPECTIONS or text.startswith("/memory search "):
                self.inspection = text.split()[0]
            try:
                await commands.execute(self, text)
            finally:
                self.inspection = ""
        elif self.session:
            session = self.session
            self.note(text, "user")
            session.cfg["skill"] = self.next_skill or self.args.skill
            self.next_skill = None
            await session.turn(text)
            session.memory.save()
        else:
            self.warn("未连接模型 · 使用 /model 或在终端执行 yoke login")

    async def worker(self):
        while True:
            text = await self.queue.get()
            self.started = time.monotonic()
            self.state.update(busy=True, step=0, activity="正在处理", scroll=0)
            self.task = asyncio.create_task(self.handle(text))
            try:
                await self.task
                if asyncio.current_task().cancelling():
                    return
                if not self.state["step"]:
                    self.progress("就绪")
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                self.progress("已中断")
            except Exception as exc:
                reason = (
                    exc.reason
                    if isinstance(exc, Stop)
                    else (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
                )
                if text:
                    self.state["command_failed"] = True
                self.warn(f"操作未完成 · {reason}")
                self.progress("保留原会话" if self.session else "未连接 · /model 选择模型")
            finally:
                if text and text.split()[0] in ROUTE_COMMANDS:
                    self.changing = False
                self.task = None
                self.state["busy"] = False
                if not self.panel and self.draft is not None and not self.text:
                    self.editor.buffer.document, self.draft = self.draft, None
                self.refresh()

    async def tick(self):
        while True:
            await asyncio.sleep(0.12)
            if self.state["busy"]:
                self.app.invalidate()

    def keys(self):
        keys = KeyBindings()
        buffer = self.editor.buffer

        @keys.add("t", filter=Condition(lambda: bool(self.decision and self.state.get("reusable"))))
        @keys.add("T", filter=Condition(lambda: bool(self.decision and self.state.get("reusable"))))
        def task_grant(event):
            if not self.decision.done():
                self.decision.set_result("task")

        @keys.add("a", filter=Condition(lambda: bool(self.decision and self.state.get("reusable"))))
        @keys.add("A", filter=Condition(lambda: bool(self.decision and self.state.get("reusable"))))
        def remember(event):
            if not self.decision.done():
                self.decision.set_result("session")

        @keys.add("y", filter=Condition(lambda: bool(self.decision)))
        @keys.add("Y", filter=Condition(lambda: bool(self.decision)))
        @keys.add("n", filter=Condition(lambda: bool(self.decision)))
        @keys.add("N", filter=Condition(lambda: bool(self.decision)))
        def decide(event):
            if not self.decision.done():
                self.decision.set_result(event.data.lower() == "y")

        @keys.add("enter")
        def submit(event):
            if self.decision:
                if not self.decision.done():
                    self.decision.set_result(False)
                return
            if self.changing:
                return
            text = self.text.strip()
            if text in ("/computer stop", "/computer takeover") and self.task:
                if text.endswith("takeover") and self.session:
                    self.session.policy.takeover = True
                    self.note("已接管 · /computer resume 交还控制")
                if self.session and self.session.policy.desktop:
                    self.session.policy.desktop.revoke()
                self.task.cancel()
                buffer.reset()
                return
            choices = self.state.get("choices")
            if self.panel and choices:
                key = choices[self.state["selected"]][0]
                text = key if self.panel == "slash" else f"/{self.panel} {key}"
            self.dismiss()
            buffer.reset(append_to_history=not text.startswith(("/provider ", "/memory ")))
            if text:
                if text.split()[0] in ROUTE_COMMANDS:
                    self.changing = True
                self.queue.put_nowait(text)

        @keys.add("tab")
        @keys.add("s-tab")
        def tab(event):
            if self.decision or self.state["busy"]:
                return
            if self.panel:
                if self.state["choices"]:
                    key = self.state["choices"][self.state["selected"]][0]
                    complete = key if self.panel == "slash" else f"/{self.panel} {key}"
                    self.dismiss()
                    buffer.text = complete
                    buffer.cursor_position = len(complete)
            elif self.session:
                mode = "build" if self.session.policy.mode == "plan" else "plan"
                self.queue.put_nowait("/mode " + mode)

        @keys.add("up")
        @keys.add("down")
        def select(event):
            if self.decision:
                return
            up = event.key_sequence[-1].key == "up"
            if self.panel:
                count = len(self.state["choices"]) or 1
                self.state["selected"] = (self.state["selected"] + (-1 if up else 1)) % count
            elif up:
                buffer.auto_up()
            else:
                buffer.auto_down()

        @keys.add("pageup")
        @keys.add("pagedown")
        def scroll(event):
            w, h = self.size()
            up = event.key_sequence[-1].key == "pageup"
            sign = 1 if up != bool(self.decision or self.state.get("guide")) else -1
            limit = view.scroll_limit(self.state, w, h)
            self.state["scroll"] = min(limit, max(0, self.state["scroll"] + sign * max(1, h - 4)))

        @keys.add("c-g")
        def takeover(event):
            if self.session and self.session.policy.desktop:
                self.session.policy.takeover = True
                self.session.policy.desktop.revoke()
                self.note("已接管 · /computer resume 交还控制")
                if self.task:
                    self.task.cancel()

        @keys.add("escape")
        @keys.add("c-c")
        def cancel(event):
            if self.decision:
                if not self.decision.done():
                    self.decision.set_result(False)
            elif self.panel:
                if self.panel == "slash":
                    buffer.reset()
                self.dismiss()
                if self.draft is not None:
                    buffer.document, self.draft = self.draft, None
            elif self.task:
                self.task.cancel()
            elif self.state.get("guide"):
                self.close_guide()
            elif self.text:
                buffer.reset()
            elif event.key_sequence[-1].key == "c-c":
                self.exit()

        @keys.add("c-p")
        def palette(event):
            if not self.decision and not self.panel and not self.state["busy"]:
                self.draft = buffer.document
                buffer.text = "/"
                buffer.cursor_position = 1

        @keys.add("c-d")
        def quit_app(event):
            if self.decision or self.task:
                cancel(event)
            else:
                self.exit()

        @keys.add("c-j")
        def newline(event):
            if not self.decision and not self.panel:
                buffer.insert_text("\n")

        return keys


async def launch(args):
    ui = Terminal(args)
    ui.queue.put_nowait(None)
    worker = asyncio.create_task(ui.worker())
    timer = asyncio.create_task(ui.tick())
    try:
        return await ui.app.run_async()
    except EOFError:
        return 0
    finally:
        worker.cancel()
        timer.cancel()
        await asyncio.gather(worker, timer, return_exceptions=True)
        if ui.route:
            await ui.route.close()

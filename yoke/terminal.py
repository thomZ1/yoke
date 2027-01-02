"""Full-screen frontend. One queue serializes UI actions, never model or tool semantics.

Key bindings live in `terminal_keys.py` and session-event rendering in
`terminal_events.py`; both are imported here so this module stays the thin
assembly point for the prompt_toolkit Application.
"""

import asyncio
import sqlite3
import time
from collections import deque

from prompt_toolkit.application import Application
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.layout import FormattedTextControl, HSplit, Layout, Window
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
from prompt_toolkit.widgets import TextArea

from . import commands, handoffs, view
from .memory_flow import Submission
from .terminal_events import dispatch_event
from .terminal_keys import MODEL_COMMANDS, ROUTE_COMMANDS, build_keybindings
from .tools import Stop, dump
from .workbench import Route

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


class Terminal:
    def __init__(self, args):
        self.args = args
        self.session = self.route = self.next_skill = None
        self.task = self.decision = None
        self.queue = asyncio.Queue()
        self.draft = None
        self.switch_drafts = deque()
        self.changing = None
        self.held_question = None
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
            read_only=Condition(
                lambda: bool(self.decision or self.held_question or self.panel not in ("", "slash"))
            ),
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

    def keys(self):
        return build_keybindings(self)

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
        return dispatch_event(self, row)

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
        self.state.update(
            approval=info, approval_index=0, scroll=0, reusable=reusable, desktop_scope=scope
        )
        self.progress("等待批准")
        try:
            return await self.decision
        finally:
            self.decision = None
            self.state.update(approval="", approval_index=0, scroll=0, reusable=False)
            self.app.invalidate()

    def submitted(self, text, *, new_chat=False):
        try:
            return Submission.collect(self.session, text, new_chat=new_chat)
        except handoffs.Unavailable as error:
            self.warn(str(error))
        except (OSError, ValueError, sqlite3.Error):
            self.warn("无法核对记忆范围，输入已保留，请稍后重试")

    def hold_question(self):
        if self.session and not self.held_question:
            self.held_question = self.submitted(self.text.strip(), new_chat=True)
            self.state["question_held"] = bool(self.held_question)

    def hold_switch_draft(self):
        # A different provider must never receive type-ahead automatically.
        buffer = self.editor.buffer
        if self.draft is not None:
            if self.draft.text:
                self.switch_drafts.appendleft(self.draft)
            self.draft = None
        if buffer.text:
            self.switch_drafts.append(buffer.document)
            self.dismiss()
            buffer.reset()

    def next_switch_draft(self):
        if self.switch_drafts and not self.text and not self.panel and not self.changing:
            self.editor.buffer.document = self.switch_drafts.popleft()

    def finish_switch(self, committed):
        if self.changing in MODEL_COMMANDS and self.switch_drafts:
            self.hold_switch_draft()
            self.note(f"已保留 {len(self.switch_drafts)} 条草稿，未发送 · 请逐条按 Enter 确认")
        self.changing = None
        held, self.held_question = self.held_question, None
        self.state["question_held"] = False
        if held:
            if committed and held.matches(self.session) and self.text.strip() == held.text:
                self.queue.put_nowait(held)
                self.editor.buffer.reset(append_to_history=True)
            else:
                self.note("切换未完成或范围已变化，追问保留在输入框，未发送")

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
            buffer = self.editor.buffer
            pending_text = buffer.document if buffer.text or self.draft is None else self.draft
            buffer.history = InMemoryHistory()
            buffer.reset(document=pending_text)
            self.draft = None
            self.note("已开启新对话 · 未转发上一段历史")
            self.progress("正在清理旧会话")
            try:
                await old.close()
            except (Exception, asyncio.CancelledError) as exc:
                self.warn(f"旧会话清理失败 · {type(exc).__name__} · 当前使用新会话")
                if isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling():
                    raise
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
            if query in commands.ALIASES:
                rows.append((text, commands.COMMANDS[commands.ALIASES[query]]))
            rows.sort(key=lambda row: row[0] != text)
            self.open_menu("slash", "命令", rows)
        elif self.panel == "slash":
            self.dismiss()

    def exit(self):
        self.app.exit(result=0)

    async def handle(self, text):
        self.close_guide()
        submission = text if isinstance(text, Submission) else None
        if submission:
            text = submission.text
            if not submission.matches(self.session):
                if not self.text:
                    self.editor.buffer.text = text
                self.warn("范围已变化，输入未发送，请核对后重试")
                return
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
            await session.turn(text, submission=submission)
            session.memory.save()
        else:
            self.warn("未连接模型 · 使用 /model 或在终端执行 yoke login")

    async def worker(self):
        while True:
            text = await self.queue.get()
            self.started = time.monotonic()
            self.state.update(busy=True, step=0, activity="正在处理", scroll=0)
            previous = self.route
            committed = False
            self.task = asyncio.create_task(self.handle(text))
            try:
                await self.task
                if asyncio.current_task().cancelling():
                    return
                committed = self.route is not previous
                if not self.state["step"]:
                    self.progress("就绪")
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                self.progress("已中断" if self.route is previous else "已切换至新会话")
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
                if isinstance(text, str) and text and text.split()[0] in ROUTE_COMMANDS:
                    self.finish_switch(committed)
                self.task = None
                self.state["busy"] = False
                if not self.panel and self.draft is not None and not self.text:
                    self.editor.buffer.document, self.draft = self.draft, None
                self.next_switch_draft()
                self.refresh()

    async def tick(self):
        while True:
            await asyncio.sleep(0.12)
            if self.state["busy"]:
                self.app.invalidate()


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

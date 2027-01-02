"""Preserve entry points and UI extension hooks when moving implementations."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import DummyInput
from prompt_toolkit.output import DummyOutput

from yoke import cli, commands, events, panels, process, runner
from yoke.core import Session
from yoke.terminal import Terminal


def test_public_imports_and_parser():
    assert cli.Events is events.Events
    assert commands.panel is panels.panel
    assert runner.run is process.run
    assert runner.sandbox is process.sandbox
    args = cli.build_parser().parse_args(["run", "--effort", "low", "hello"])
    assert (args.command, args.effort, args.text) == ("run", "low", "hello")


def test_terminal_uses_overridable_keys_and_forwards_events(tmp_path):
    class CustomTerminal(Terminal):
        def keys(self):
            self.custom_keys = super().keys()
            return self.custom_keys

    with create_app_session(input=DummyInput(), output=DummyOutput()):
        ui = CustomTerminal(SimpleNamespace(workspace=tmp_path))
        assert ui.app.key_bindings is ui.custom_keys
        ui.state["model"] = "local-test"
        ui.observe(dict(type="model.request", step=1))
        assert "local-test" in ui.state["activity"]
        ui.observe(dict(type="turn.end", code=0, answer="done", status="completed", step=1))
        assert ui.state["history"][-1] == ("assistant", "done")


def test_stop_confirmation_never_masks_process_failures():
    messages = []
    ui = SimpleNamespace(note=lambda text, style: messages.append((text, style)))
    event = dict(type="tool.end", name="process_stop", status="ok", exit_code=-9, duration=0.1)
    Terminal.observe(ui, dict(event, process_status="stopped"))
    assert messages[-1][1] == "ok" and "已按请求停止" in messages[-1][0] and "-9" in messages[-1][0]
    for change in ({"process_status": "exited"}, {"name": "shell"}, {"process_status": "timed_out"}):
        Terminal.observe(ui, dict(event, **change))
        assert messages[-1][1] == "error"


@pytest.mark.parametrize("palette", [False, True])
@pytest.mark.parametrize("error", [ValueError, asyncio.CancelledError])
async def test_switch_preserves_draft_and_reports_committed_route(tmp_path, monkeypatch, palette, error):
    def session(name):
        cfg = dict(workspace=tmp_path, provider=name, model=name, terminal={})
        return Session(cfg, AsyncMock(), [], None, Mock(), AsyncMock())

    with create_app_session(input=DummyInput(), output=DummyOutput()):
        ui = Terminal(SimpleNamespace(workspace=tmp_path))
        old = ui.route = AsyncMock()
        original = ui.session = session("old")
        ui.note("old history")
        ui.editor.buffer.history.append_string("old input")
        draft = Document("未发草稿", cursor_position=2)
        if palette:
            ui.draft = draft
        else:
            ui.editor.buffer.document = draft
        route = AsyncMock()
        monkeypatch.setattr("yoke.terminal.Route", lambda *_: route)
        candidate = session("new")
        route.open.side_effect = [ValueError("offline"), candidate]
        with pytest.raises(ValueError, match="offline"):
            await ui.handle("/provider new")
        assert ui.route is old and ui.session is original
        assert (ui.draft if palette else ui.editor.buffer.document) == draft
        assert ui.editor.buffer.history.get_strings() == ["old input"]
        old.close.assert_not_awaited()
        old.close.side_effect = error("private details")
        await ui.handle("/provider new")
        assert ui.route is route and ui.session is candidate
        assert ui.args.provider == ui.state["provider"] == "new"
        assert ui.editor.buffer.document == draft and ui.draft is None
        assert not ui.editor.buffer.history.get_strings()
        history = str(ui.state["history"])
        assert "已开启新对话" in history and "旧会话清理失败" in history
        assert all(t not in history for t in ("private details", "old history", "保留原会话"))


@pytest.mark.parametrize("failure", ["cancelled", "route", "branch", "model"])
async def test_held_question_never_reaches_another_scope(memory_session, failure):
    old = memory_session()
    root = old.cfg["workspace"]
    with create_app_session(input=DummyInput(), output=DummyOutput()):
        ui = Terminal(SimpleNamespace(workspace=root))
        ui.session = old
        ui.changing = "/new"
        ui.editor.buffer.text = "private question"
        ui.hold_question()
        if failure == "route":
            ui.session = memory_session(route="different")
        if failure == "branch":
            (root / ".git").mkdir()
            (root / ".git/HEAD").write_text("ref: refs/heads/next")
        if failure == "model":
            old.cfg["model"] = "different"
        ui.finish_switch(failure != "cancelled")
        assert ui.queue.empty()
        assert ui.text == "private question"
        assert not ui.held_question and not ui.changing


async def test_new_times_out_without_cancelling_extraction_or_switching(memory_session, monkeypatch):
    from yoke import memory_queue

    session = memory_session()
    ui = SimpleNamespace(session=session, args=SimpleNamespace(), switch=AsyncMock(), progress=Mock())
    learning = session.project.learning
    release = asyncio.Event()
    learning.worker = asyncio.create_task(release.wait())
    monkeypatch.setattr(memory_queue, "BATCH_TIMEOUT", 0.01)
    try:
        with pytest.raises(ValueError, match="已取消切换"):
            await commands.execute(ui, "/new")
        ui.switch.assert_not_awaited()
        assert not learning.worker.done()
    finally:
        release.set()
        await learning.worker
    await commands.execute(ui, "/new")
    ui.switch.assert_awaited_once()

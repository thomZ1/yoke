"""Preserve entry points and UI extension hooks when moving implementations."""

from types import SimpleNamespace

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import DummyInput
from prompt_toolkit.output import DummyOutput

from yoke import cli, commands, events, panels, process, runner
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

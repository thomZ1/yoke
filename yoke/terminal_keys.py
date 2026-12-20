"""Key bindings for the full-screen terminal. Pure UI wiring, no model or tool semantics.

Split out of `terminal.py` for size; `build_keybindings` takes the `Terminal`
instance as `ui` and wires prompt_toolkit key handlers against its state.
"""

from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings

ROUTE_COMMANDS = ("/provider", "/model", "/models", "/new", "/clear")


def build_keybindings(ui):
    from . import view

    keys = KeyBindings()
    buffer = ui.editor.buffer

    @keys.add("t", filter=Condition(lambda: bool(ui.decision and ui.state.get("reusable"))))
    @keys.add("T", filter=Condition(lambda: bool(ui.decision and ui.state.get("reusable"))))
    def task_grant(event):
        if not ui.decision.done():
            ui.decision.set_result("task")

    @keys.add("a", filter=Condition(lambda: bool(ui.decision and ui.state.get("reusable"))))
    @keys.add("A", filter=Condition(lambda: bool(ui.decision and ui.state.get("reusable"))))
    def remember(event):
        if not ui.decision.done():
            ui.decision.set_result("session")

    @keys.add("y", filter=Condition(lambda: bool(ui.decision)))
    @keys.add("Y", filter=Condition(lambda: bool(ui.decision)))
    @keys.add("n", filter=Condition(lambda: bool(ui.decision)))
    @keys.add("N", filter=Condition(lambda: bool(ui.decision)))
    def decide(event):
        if not ui.decision.done():
            ui.decision.set_result(event.data.lower() == "y")

    @keys.add("enter")
    def submit(event):
        if ui.decision:
            if not ui.decision.done():
                ui.decision.set_result(False)
            return
        if ui.changing:
            return
        text = ui.text.strip()
        if text in ("/computer stop", "/computer takeover") and ui.task:
            if text.endswith("takeover") and ui.session:
                ui.session.policy.takeover = True
                ui.note("已接管 · /computer resume 交还控制")
            if ui.session and ui.session.policy.desktop:
                ui.session.policy.desktop.revoke()
            ui.task.cancel()
            buffer.reset()
            return
        choices = ui.state.get("choices")
        if ui.panel and choices:
            key = choices[ui.state["selected"]][0]
            text = key if ui.panel == "slash" else f"/{ui.panel} {key}"
        ui.dismiss()
        buffer.reset(append_to_history=not text.startswith(("/provider ", "/memory ")))
        if text:
            if text.split()[0] in ROUTE_COMMANDS:
                ui.changing = True
            ui.queue.put_nowait(text)

    @keys.add("tab")
    @keys.add("s-tab")
    def tab(event):
        if ui.decision or ui.state["busy"]:
            return
        if ui.panel:
            if ui.state["choices"]:
                key = ui.state["choices"][ui.state["selected"]][0]
                complete = key if ui.panel == "slash" else f"/{ui.panel} {key}"
                ui.dismiss()
                buffer.text = complete
                buffer.cursor_position = len(complete)
        elif ui.session:
            mode = "build" if ui.session.policy.mode == "plan" else "plan"
            ui.queue.put_nowait("/mode " + mode)

    @keys.add("up")
    @keys.add("down")
    def select(event):
        if ui.decision:
            return
        up = event.key_sequence[-1].key == "up"
        if ui.panel:
            count = len(ui.state["choices"]) or 1
            ui.state["selected"] = (ui.state["selected"] + (-1 if up else 1)) % count
        elif up:
            buffer.auto_up()
        else:
            buffer.auto_down()

    @keys.add("pageup")
    @keys.add("pagedown")
    def scroll(event):
        w, h = ui.size()
        up = event.key_sequence[-1].key == "pageup"
        sign = 1 if up != bool(ui.decision or ui.state.get("guide")) else -1
        limit = view.scroll_limit(ui.state, w, h)
        ui.state["scroll"] = min(limit, max(0, ui.state["scroll"] + sign * max(1, h - 4)))

    @keys.add("c-g")
    def takeover(event):
        if ui.session and ui.session.policy.desktop:
            ui.session.policy.takeover = True
            ui.session.policy.desktop.revoke()
            ui.note("已接管 · /computer resume 交还控制")
            if ui.task:
                ui.task.cancel()

    # In a guide, consume Esc before Emacs Meta-/ can swallow the next slash.
    @keys.add("escape", eager=Condition(lambda: bool(ui.state.get("guide"))))
    @keys.add("c-c")
    def cancel(event):
        if ui.decision:
            if not ui.decision.done():
                ui.decision.set_result(False)
        elif ui.panel:
            if ui.panel == "slash":
                buffer.reset()
            ui.dismiss()
            if ui.draft is not None:
                buffer.document, ui.draft = ui.draft, None
        elif ui.task:
            ui.task.cancel()
        elif ui.state.get("guide"):
            ui.close_guide()
        elif ui.text:
            buffer.reset()
        elif event.key_sequence[-1].key == "c-c":
            ui.exit()

    @keys.add("c-p")
    def palette(event):
        if not ui.decision and not ui.panel and not ui.state["busy"]:
            ui.draft = buffer.document
            buffer.text = "/"
            buffer.cursor_position = 1

    @keys.add("c-d")
    def quit_app(event):
        if ui.decision or ui.task:
            cancel(event)
        else:
            ui.exit()

    @keys.add("c-j")
    def newline(event):
        if not ui.decision and not ui.panel:
            buffer.insert_text("\n")

    return keys


__all__ = ["build_keybindings", "ROUTE_COMMANDS"]

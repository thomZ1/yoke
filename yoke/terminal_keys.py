"""Key bindings for the full-screen terminal. Pure UI wiring, no model or tool semantics.

Split out of `terminal.py` for size; `build_keybindings` takes the `Terminal`
instance as `ui` and wires prompt_toolkit key handlers against its state.
"""

from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys

MODEL_COMMANDS = ("/provider", "/model", "/models")
ROUTE_COMMANDS = (*MODEL_COMMANDS, "/new", "/clear")


def build_keybindings(ui):
    from . import view

    keys = KeyBindings()
    buffer = ui.editor.buffer

    @keys.add(Keys.Any, filter=Condition(lambda: ui.decision is not None), eager=True)
    def approval_input(event):
        # Give the modal prompt priority over editor bindings (including paste,
        # history and completion). Only navigation can select a positive grant.
        if ui.decision.done():
            return
        key = event.key_sequence[-1].key
        if key in (Keys.Left, Keys.Right):
            delta = 1 if key == Keys.Right else -1
            last = len(view.approval_options(ui.state)) - 1
            ui.state["approval_index"] = max(0, min(last, ui.state["approval_index"] + delta))
        elif key == Keys.Enter:
            options = view.approval_options(ui.state)
            ui.decision.set_result(options[ui.state["approval_index"]][0])
        elif key in ("n", "N", Keys.Escape, Keys.ControlC, Keys.ControlD):
            ui.decision.set_result(False)
        elif key in (Keys.PageUp, Keys.PageDown):
            scroll(event)
        else:
            ui.state["approval_index"] = 0
            if key == Keys.ControlG:
                takeover(event)

    @keys.add("enter")
    def submit(event):
        text = ui.text.strip()
        if ui.changing:
            if ui.changing in ("/new", "/clear") and text and not text.startswith("/"):
                ui.hold_question()
            elif ui.changing in MODEL_COMMANDS and text:
                ui.hold_switch_draft()
            return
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
        item = text
        if text and ui.session and not text.startswith("/"):
            item = ui.submitted(text)
            if not item:
                return
        buffer.reset(append_to_history=not text.startswith(("/provider ", "/memory ")))
        if text:
            if text.split()[0] in ROUTE_COMMANDS:
                ui.changing = text.split()[0]
                if ui.changing in MODEL_COMMANDS and ui.draft is not None and " " in text:
                    ui.hold_switch_draft()
            ui.queue.put_nowait(item)
        ui.next_switch_draft()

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

    # On an empty prompt Meta-/ has nothing to complete. Never let it strip
    # the slash from a local command and send that command to the model.
    @keys.add("escape", eager=Condition(lambda: bool(ui.state.get("guide")) or not ui.text))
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
            ui.next_switch_draft()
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


__all__ = ["build_keybindings", "MODEL_COMMANDS", "ROUTE_COMMANDS"]

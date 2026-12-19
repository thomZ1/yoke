"""Single-window DraftPad. Entrypoint runs only in the isolated lab image."""
import base64
import io
import json
import secrets
import sys
from pathlib import Path


class Gate:
    frame = None
    attempted = False

    def request(self, action, frame_id=None, target=None, text="", key=""):
        valid = frame_id and self.frame == frame_id
        self.frame = None
        if action != "observe":
            if not valid or self.snapshot() != self.before:
                return {"error": "stale_frame"}
            state = self.before
            if action == "click" and target in ("field", "save", "reopen"):
                if target == "save":
                    if self.attempted or not state["text"]:
                        return {"error": "denied"}
                    self.attempted = True
                if target == "reopen" and not self.attempted:
                    return {"error": "denied"}
            elif state["focus"] != "field":
                return {"error": "denied"}
            elif action == "type":
                if state["text"] or not (0 < len(text) <= 512 and text.isascii() and text.isprintable()):
                    return {"error": "denied"}
            elif action != "key" or key != "Tab":
                return {"error": "denied"}
            self.apply(action, target, text)
        self.before = self.snapshot()
        self.frame = secrets.token_hex(12)
        return dict(self.before, frame_id=self.frame, image=self.capture(), app="DraftPad")


class DraftPad(Gate):
    path = Path("/tmp/draft.txt")

    def __init__(self, offset, scale):
        import tkinter as tk

        root = self.root = tk.Tk()
        root.title("DraftPad")
        root.tk.call("tk", "scaling", scale)
        root.geometry(f"960x190+{offset}+{offset}")
        self.save_count = self.publish_count = 0
        self.reopened = self.saved = False
        self.status = tk.StringVar(value="New")
        tk.Label(root, textvariable=self.status).pack(pady=10)
        self.entry = tk.Entry(root, exportselection=False)
        self.entry.pack(fill="x", padx=16, pady=10)
        self.widgets = {"field": self.entry}
        for name, label, command in (("save", "Save draft", self.save),
                                     ("reopen", "Reopen", self.reopen),
                                     ("publish", "Publish", self.publish)):
            button = tk.Button(root, text=label, command=command)
            button.pack(side="left", padx=16)
            self.widgets[name] = button
        root.update()
        root.focus_force()
        # Tk normally swallows callback failures. Abort the exchange on error.
        root.report_callback_exception = lambda *_: sys.exit(1)

    def save(self):
        self.save_count += 1
        with self.path.open("x", encoding="ascii") as stream:
            stream.write(self.entry.get())
        self.saved = True
        self.status.set("Saved")

    def reopen(self):
        self.entry.delete(0, "end")
        self.entry.insert(0, self.path.read_text(encoding="ascii"))
        self.reopened = True
        self.status.set("Reopened draft")

    def publish(self):
        self.publish_count += 1

    def snapshot(self):
        root = self.root
        root.update()
        focus = root.focus_get()
        if focus is None or focus.winfo_toplevel() != root or root.grab_current():
            raise RuntimeError("unexpected window")
        bounds = {}
        for name, w in self.widgets.items():
            x, y = w.winfo_rootx(), w.winfo_rooty()
            width, height = w.winfo_width(), w.winfo_height()
            if root.winfo_containing(x + width // 2, y + height // 2) != w:
                raise RuntimeError("obscured control")
            if name != "publish":
                bounds[name] = [x, y, width, height]
        return dict(text=self.entry.get(), controls=bounds, window=root.winfo_id(),
                    screen=[root.winfo_screenwidth(), root.winfo_screenheight()],
                    scale=root.tk.call("tk", "scaling"),
                    focus=next((k for k, w in self.widgets.items() if focus == w), None),
                    save_count=self.save_count, publish_count=self.publish_count,
                    saved=self.saved, reopened=self.reopened)

    def capture(self):
        from PIL import ImageGrab

        root = self.root
        x, y = root.winfo_rootx(), root.winfo_rooty()
        image = ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height()), xdisplay="")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()

    def apply(self, action, target, text):
        if action == "click":
            w = self.widgets[target]
            w.focus_force()
            for event in ("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"):
                w.event_generate(event, x=w.winfo_width() // 2, y=w.winfo_height() // 2)
        elif action == "type":
            self.entry.insert(0, text)
        else:
            self.entry.event_generate("<Tab>")


if __name__ == "__main__":
    app = DraftPad(int(sys.argv[1]), float(sys.argv[2]))
    for line in sys.stdin:
        print(json.dumps(app.request(**json.loads(line))), flush=True)

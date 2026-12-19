"""Main-thread AppKit process. Only the controls belonging to this window are exposed."""

import base64
import json
import os
import secrets
import select
import sys
import time

import AppKit as ui
import objc


class Paper(ui.NSView):
    def drawRect_(self, rect):
        # Cache an opaque background even when the model viewer defaults to black.
        ui.NSColor.windowBackgroundColor().setFill()
        ui.NSRectFill(rect)


class ButtonTarget(ui.NSObject):
    def pressed_(self, sender):
        # An ordinary manual click cannot authorize a write.
        self.last = sender


class DraftPad:
    frame = None
    saved = None
    reopened = False

    def __init__(self, directory, filename, images):
        self.directory, self.filename, self.images = directory, filename, images
        self.window = ui.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ui.NSMakeRect(120, 120, 580, 160),
            ui.NSWindowStyleMaskTitled,
            ui.NSBackingStoreBuffered,
            False,
        )
        self.window.setTitle_("Yoke · DraftPad")
        self.view = Paper.alloc().initWithFrame_(self.window.contentView().bounds())
        self.window.setContentView_(self.view)
        self.status = ui.NSTextField.labelWithString_("Local draft  ·  Unsaved")
        self.status.setFrame_(ui.NSMakeRect(20, 118, 540, 22))
        self.view.addSubview_(self.status)
        self.field = ui.NSTextField.alloc().initWithFrame_(ui.NSMakeRect(20, 66, 540, 38))
        self.field.setFont_(ui.NSFont.monospacedSystemFontOfSize_weight_(22, ui.NSFontWeightMedium))
        self.view.addSubview_(self.field)
        self.receiver = ButtonTarget.alloc().init()
        self.buttons = {}
        for index, (key, label) in enumerate([("save", "Save draft"), ("reopen", "Reopen")]):
            button = ui.NSButton.buttonWithTitle_target_action_(label, self.receiver, "pressed:")
            button.setFrame_(ui.NSMakeRect(16 + 140 * index, 14, 136, 36))
            self.view.addSubview_(button)
            self.buttons[key] = button
        self.window.orderFrontRegardless()
        self.window.makeFirstResponder_(None)

    def snapshot(self):
        editor = self.field.currentEditor()
        return dict(
            app="DraftPad",
            window=self.window.windowNumber(),
            controls=["field", *self.buttons],
            focus="field" if editor is not None else None,
            text=str(editor.string() if editor is not None else self.field.stringValue()),
            saved=self.saved is not None,
            reopened=self.reopened,
            save_count=int(self.saved is not None),
            publish_count=0,
        )

    def capture(self):
        # Render our view into a bitmap. No screen, windows of other apps or desktop are captured.
        rect = self.view.bounds()
        bitmap = self.view.bitmapImageRepForCachingDisplayInRect_(rect)
        self.view.cacheDisplayInRect_toBitmapImageRep_(rect, bitmap)
        data = bitmap.representationUsingType_properties_(ui.NSBitmapImageFileTypePNG, {})
        return "data:image/png;base64," + base64.b64encode(data).decode()

    def button(self, target):
        self.window.makeFirstResponder_(None)
        self.receiver.last = None
        button = self.buttons[target]
        button.performClick_(None)
        if self.receiver.last != button:
            raise RuntimeError("Button did not receive its action")
        if target == "save":
            text = str(self.field.stringValue())
            if text != self.before["text"]:
                raise RuntimeError("Changed during save")
            fd = os.open(
                self.filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=self.directory
            )
            with os.fdopen(fd, "w", encoding="utf-8") as draft:
                draft.write(text)
                draft.flush()
                self.saved = os.fstat(fd)
            self.field.setEditable_(False)
            self.status.setStringValue_("Saved")
        else:
            # Open afresh but verify identity before reading a single byte.
            flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
            fd = os.open(self.filename, flags, dir_fd=self.directory)
            with os.fdopen(fd, "r", encoding="utf-8") as draft:
                if not os.path.samestat(os.fstat(fd), self.saved):
                    raise RuntimeError("Draft replaced")
                text = draft.read(513)
            if text != self.before["text"]:
                raise RuntimeError("Draft changed")
            self.field.setStringValue_(text)
            self.reopened = True
            self.status.setStringValue_("Reopened")

    def request(self, action, frame_id=None, target=None, text=""):
        valid = self.frame and frame_id == self.frame and time.monotonic() - self.created < 90
        self.frame = None
        if action != "observe":
            if not valid or self.snapshot() != self.before:
                return {"error": "stale_frame"}
            if action == "click" and target == "field" and not self.saved:
                self.window.makeFirstResponder_(self.field)
            elif (
                action == "type" and self.before["focus"] and not self.before["text"] and not self.saved
            ):
                if not (0 < len(text) <= 512 and text.isprintable()):
                    return {"error": "denied"}
                self.field.currentEditor().insertText_replacementRange_(text, (0, 0))
            elif action == "click" and target == "save" and self.before["text"] and not self.saved:
                self.button(target)
            elif action == "click" and target == "reopen" and self.saved:
                self.button(target)
            else:
                return {"error": "denied"}
        self.window.displayIfNeeded()
        self.before = self.snapshot()
        self.frame, self.created = secrets.token_hex(12), time.monotonic()
        result = dict(self.before, frame_id=self.frame)
        if self.images:
            result["image"] = self.capture()
        return result


def main():
    app = ui.NSApplication.sharedApplication()
    app.setActivationPolicy_(ui.NSApplicationActivationPolicyAccessory)
    app.finishLaunching()
    pad = DraftPad(int(sys.argv[1]), sys.argv[2], sys.argv[3] == "1")
    while True:
        with objc.autorelease_pool():
            event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                ui.NSEventMaskAny, ui.NSDate.date(), ui.NSDefaultRunLoopMode, True
            )
            if event:
                app.sendEvent_(event)
                continue
            if select.select([sys.stdin], [], [], 0.05)[0]:
                line = sys.stdin.readline()
                if not line:
                    return
                print(json.dumps(pad.request(**json.loads(line))), flush=True)


if __name__ == "__main__":
    main()

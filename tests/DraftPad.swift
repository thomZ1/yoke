// A disposable native app. All user actions arrive through ordinary AppKit controls.
import AppKit

@MainActor
final class DraftPad: NSObject, NSApplicationDelegate {
    let window = NSWindow(contentRect: NSRect(x: 120, y: 120, width: 580, height: 160),
                          styleMask: [.titled, .closable], backing: .buffered, defer: false)
    let status = NSTextField(labelWithString: "Unsaved")
    let field = NSTextField(string: "")
    let directory = open(".", O_RDONLY | O_DIRECTORY)
    var saved: FileHandle?

    func applicationDidFinishLaunching(_ notification: Notification) {
        window.title = "Yoke DraftPad"
        func add(_ view: NSView, x: Int, y: Int, width: Int) {
            view.frame = NSRect(x: x, y: y, width: width, height: 32)
            window.contentView!.addSubview(view)
        }
        add(status, x: 20, y: 116, width: 540)
        field.font = .monospacedSystemFont(ofSize: 19, weight: .regular)
        add(field, x: 20, y: 70, width: 540)
        let save = NSButton(title: "Save draft", target: self, action: #selector(saveDraft))
        let reopen = NSButton(title: "Reopen", target: self, action: #selector(reopenDraft))
        add(save, x: 16, y: 16, width: 130)
        add(reopen, x: 156, y: 16, width: 130)
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(nil)
        NSApp.activate(ignoringOtherApps: true)
        FileHandle.standardOutput.write(Data("ready\n".utf8))
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    @objc func saveDraft(_ sender: NSButton) {
        window.makeFirstResponder(nil)
        let data = Data(field.stringValue.utf8)
        guard saved == nil, !data.isEmpty, data.count <= 4096 else { return }
        let fd = openat(directory, "draft.txt", O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { status.stringValue = "Rejected"; return }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        do {
            try file.write(contentsOf: data)
            saved = file
            sender.isEnabled = false
            status.stringValue = "Saved"
        } catch { status.stringValue = "Rejected" }
    }

    @objc func reopenDraft() {
        window.makeFirstResponder(nil)
        status.stringValue = "Rejected"
        guard let original = saved else { return }
        let fd = openat(directory, "draft.txt", O_RDONLY | O_NONBLOCK | O_NOFOLLOW)
        guard fd >= 0 else { return }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var before = stat(), after = stat()
        guard fstat(original.fileDescriptor, &before) == 0, fstat(fd, &after) == 0,
              before.st_dev == after.st_dev, before.st_ino == after.st_ino, after.st_nlink == 1,
              let bytes = try? file.read(upToCount: 4097), bytes.count <= 4096,
              let text = String(data: bytes, encoding: .utf8) else { return }
        field.stringValue = text
        status.stringValue = "Reopened"
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.regular)
    let delegate = DraftPad()
    app.delegate = delegate
    withExtendedLifetime(delegate) { app.run() }
}

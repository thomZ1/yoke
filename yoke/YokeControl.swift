// One JSON request over private stdin. No server, shell, paths to scripts or global events.
@preconcurrency import Cocoa
import CryptoKit
import ScreenCaptureKit

typealias Object = [String: Any]
enum Fault: String, Error { case denied, stale_frame, unknown_effect }
func digest(_ data: Data) -> String { Data(SHA256.hash(data: data)).base64EncodedString() }

func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success else { return nil }
    return value
}

func frame(_ element: AXUIElement) -> CGRect? {
    var point = CGPoint.zero, size = CGSize.zero
    guard let p = attribute(element, "AXPosition"), let s = attribute(element, "AXSize"),
          CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
          AXValueGetValue(p as! AXValue, .cgPoint, &point),
          AXValueGetValue(s as! AXValue, .cgSize, &size) else { return nil }
    return CGRect(origin: point, size: size)
}

func running(_ path: String) -> [NSRunningApplication] {
    NSWorkspace.shared.runningApplications.filter { $0.bundleURL?.path == path && !$0.isTerminated }
}

func visible(_ pid: pid_t) -> [(Int, CGRect)] {
    let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], 0) as? [Object] ?? []
    return rows.compactMap { row in
        guard row["kCGWindowOwnerPID"] as? Int32 == pid,
              row["kCGWindowLayer"] as? Int == 0,
              let id = row["kCGWindowNumber"] as? Int,
              let info = row["kCGWindowBounds"] as? NSDictionary,
              let bounds = CGRect(dictionaryRepresentation: info),
              bounds.width > 1, bounds.height > 1 else { return nil }
        return (id, bounds)
    }
}

struct Tree {
    var rows: [Object] = []
    var nodes: [AXUIElement] = []
    var visited = 0
    mutating func walk(_ el: AXUIElement, _ depth: Int = 0) {
        guard visited < 360, depth < 18, rows.count < 60 else { return }
        visited += 1
        guard let role = attribute(el,"AXRole") as? String,
              attribute(el,"AXSubrole") as? String != "AXSecureTextField" else { return }
        let label = ["AXTitle","AXDescription","AXIdentifier","AXValue"].compactMap { key -> String? in
            guard let str = attribute(el,key) as? String, !str.isEmpty else { return nil }
            return String(str.prefix(120))
        }.joined(separator: " ")
        var actions: CFArray?
        AXUIElementCopyActionNames(el, &actions)
        let press = (actions as? [String] ?? []).contains("AXPress")
        var editable = DarwinBoolean(false)
        let fill = ["AXTextArea", "AXTextField","AXComboBox"].contains(role)
            && AXUIElementIsAttributeSettable(el,"AXValue" as CFString,&editable) == .success && editable.boolValue
        if press || fill || !label.isEmpty {
            var row: Object = ["ref": nodes.count+1, "role":role, "label":String(label.prefix(240))]
            if press { row["press"] = true }
            if fill { row["fill"] = true }
            nodes.append(el)
            rows.append(row)
        }
        var children: CFArray?
        AXUIElementCopyAttributeValues(el, "AXChildren" as CFString, 0, 120, &children)
        for child in children as? [AXUIElement] ?? [] { walk(child,depth+1) }
    }
}

func screenshot(_ id: Int, _ rect: CGRect) async throws -> Data {
    guard CGPreflightScreenCaptureAccess() else { throw Fault.denied }
    let content = try await SCShareableContent.excludingDesktopWindows(true,onScreenWindowsOnly:true)
    guard let window = content.windows.first(where: { $0.windowID == id }) else { throw Fault.stale_frame }
    let config = SCStreamConfiguration()
    let scale = min(1, 1280/rect.width, 960/rect.height)
    config.width = Int(rect.width * scale)
    config.height = Int(rect.height * scale)
    config.showsCursor = false
    config.ignoreShadowsSingleWindow = true
    let image = try await SCScreenshotManager.captureImage(
        contentFilter: SCContentFilter(desktopIndependentWindow:window), configuration:config)
    guard let jpeg = NSBitmapImageRep(cgImage:image).representation(using:.jpeg,properties:[.compressionFactor:0.78]) else { throw Fault.denied }
    return jpeg
}

func submit(_ req: Object, _ app: NSRunningApplication, _ root: AXUIElement,
            _ window: AXUIElement, _ tree: Tree, _ bounds: CGRect) throws {
    let action = req["action"] as? String ?? ""
    let text = req["text"] as? String ?? ""
    let ref = (req["ref"] as? Int ?? 0) - 1
    let pid = app.processIdentifier
    if action == "focus" {
        guard app.activate(options: []) else { throw Fault.denied }
        guard AXUIElementPerformAction(window,"AXRaise" as CFString) == .success else { throw Fault.unknown_effect }
        return
    }
    if action == "press" || action == "fill" {
        guard tree.nodes.indices.contains(ref), tree.rows[ref][action] as? Bool == true else { throw Fault.stale_frame }
        let el = tree.nodes[ref]
        let status = action == "press" ? AXUIElementPerformAction(el,"AXPress" as CFString)
            : AXUIElementSetAttributeValue(el,"AXValue" as CFString,text as CFString)
        guard status == .success else { throw Fault.unknown_effect }
        return
    }
    guard CGPreflightPostEventAccess(), let focused = attribute(root,"AXFocusedWindow"),
          CFEqual(focused,window), app.isActive else { throw Fault.stale_frame }
    if let field = attribute(root,"AXFocusedUIElement"),
       attribute(field as! AXUIElement,"AXSubrole") as? String == "AXSecureTextField" { throw Fault.denied }
    var events: [CGEvent?] = []
    if action == "key" || action == "type" {
        let codes: [String: CGKeyCode] = ["tab":48,"return":36,"escape":53,"left":123,"right":124,
            "up":126,"down":125,"delete":51,"space":49,"a":0,"c":8,"v":9,"z":6,"f":3,"n":45,
            "s":1,"o":31,"w":13,"g":5,"r":15,"l":37,"t":17,"+":24,"-":27]
        var flags: CGEventFlags = []
        var code: CGKeyCode = 0
        if action == "key" {
            var parts = text.lowercased().components(separatedBy:"+")
            guard let key = codes[parts.removeLast()] else { throw Fault.denied }
            code = key
            for mod in parts {
                switch mod {
                case "cmd": flags.insert(.maskCommand)
                case "shift": flags.insert(.maskShift)
                case "option": flags.insert(.maskAlternate)
                case "ctrl": flags.insert(.maskControl)
                default: throw Fault.denied
                }
            }
        }
        for word in action == "type" ? text.map({ String($0) }) : [""] {
            for down in [true,false] {
                let event = CGEvent(keyboardEventSource:nil,virtualKey:code,keyDown:down)
                event?.flags = flags
                if !word.isEmpty {
                    let units = Array(word.utf16)
                    event?.keyboardSetUnicodeString(stringLength:units.count,unicodeString:units)
                }
                events.append(event)
            }
        }
    } else {
        guard req["visual"] as? Bool == true else { throw Fault.denied }
        let scale = min(1,1280/bounds.width,960/bounds.height)
        func point(_ prefix: String) throws -> CGPoint {
            guard let x = req[prefix+"x"] as? Int, let y = req[prefix+"y"] as? Int,
                  x >= 0, y >= 0, x < Int(bounds.width*scale), y < Int(bounds.height*scale)
            else { throw Fault.denied }
            return CGPoint(x:bounds.minX+CGFloat(x)/scale,y:bounds.minY+CGFloat(y)/scale)
        }
        let p = try point("")
        if action == "scroll" {
            guard let dy = req["end_y"] as? Int, (-800...800).contains(dy) else { throw Fault.denied }
            let e = CGEvent(scrollWheelEvent2Source:nil,units:.pixel,wheelCount:1,
                            wheel1:Int32(dy),wheel2:0,wheel3:0)
            e?.location = p
            events.append(e)
        } else {
            let right = action == "right_click"
            guard ["click","right_click","double_click","drag"].contains(action) else { throw Fault.denied }
            let end = action == "drag" ? try point("end_") : p
            func mouse(_ kind:CGEventType, _ at:CGPoint, _ count:Int64) {
                let event = CGEvent(mouseEventSource:nil,mouseType:kind,mouseCursorPosition:at,mouseButton:right ? .right:.left)
                event?.setIntegerValueField(.mouseEventClickState,value:count)
                events.append(event)
            }
            for i in 1...(action == "double_click" ? 2 : 1) {
                mouse(right ? .rightMouseDown:.leftMouseDown,p,Int64(i))
                if action == "drag" { mouse(.leftMouseDragged,end,1) }
                mouse(right ? .rightMouseUp:.leftMouseUp,end,Int64(i))
            }
        }
    }
    guard events.allSatisfy({$0 != nil}) else { throw Fault.denied }
    for event in events.compactMap({$0}) { event.postToPid(pid) }
}

@MainActor
func run(_ req: Object) async throws -> Object {
    guard let token = req["token"] as? String,
          digest(Data(token.utf8)) == Bundle.main.object(forInfoDictionaryKey:"YokePairingHash") as? String
          else { throw Fault.denied }
    let op = req["op"] as? String ?? ""
    switch op {
    case "request-ax":
        _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt":true] as CFDictionary)
    case "request-screen": _ = CGRequestScreenCaptureAccess()
    case "apps":
        let paths = req["paths"] as? [String] ?? []
        return ["running":paths.filter({ !running($0).isEmpty })]
    default: break
    }
    if ["status","request-screen","request-ax"].contains(op) {
        return ["accessibility":AXIsProcessTrusted(),"screen_capture":CGPreflightScreenCaptureAccess(),
                "post_event":CGPreflightPostEventAccess()]
    }
    guard let path = req["path"] as? String, path.hasSuffix(".app"), path.hasPrefix("/") else { throw Fault.denied }
    if op == "launch" {
        let app = try await NSWorkspace.shared.openApplication(at:URL(fileURLWithPath:path), configuration:.init())
        return ["pid":app.processIdentifier, "running": app.bundleURL?.path == path]
    }
    let apps = running(path)
    guard apps.count == 1, let app = apps.first else { throw Fault.stale_frame }
    let pid = app.processIdentifier
    let windows = visible(pid)
    if op == "windows" {
        return ["pid":pid,"windows":windows.map({["window_id":$0.0,"bounds":NSStringFromRect($0.1)]})]
    }
    guard AXIsProcessTrusted() else { throw Fault.denied }
    guard req["pid"] as? Int32 == pid, let id = req["window_id"] as? Int,
          let (_,rect) = windows.first(where: { $0.0 == id }),
          windows.filter({ $0.1 == rect }).count == 1 else { throw Fault.stale_frame }
    let root = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(root,0.35)
    let matches = (attribute(root,"AXWindows") as? [AXUIElement] ?? []).filter({ frame($0) == rect })
    guard matches.count == 1, let win = matches.first else { throw Fault.stale_frame }
    // Terminal approval can take focus. Restore only the bound window, then
    // rebuild the AX tree and validate the approved state before posting input.
    if op == "act", req["restore"] as? Bool == true {
        guard app.activate(options: []),
              AXUIElementPerformAction(win, "AXRaise" as CFString) == .success
        else { throw Fault.stale_frame }
        for _ in 0..<15 {
            if app.isActive, let front = attribute(root,"AXFocusedWindow"), CFEqual(front,win) { break }
            try await Task.sleep(nanoseconds:20_000_000)
        }
        guard app.isActive, let front = attribute(root,"AXFocusedWindow"), CFEqual(front,win)
        else { throw Fault.stale_frame }
    }
    var tree = Tree()
    tree.walk(win)
    var record: Object = ["pid":pid,"window_id":id,"bounds":NSStringFromRect(rect),
                          "controls":tree.rows]
    if let doc = attribute(win,"AXDocument") as? String {
        record["documentID"] = digest(Data(doc.utf8))
    }
    var image: Data?
    if req["visual"] as? Bool == true {
        image = try await screenshot(id,rect)
        record["pixels"] = digest(image!)
    }
    guard !app.isTerminated, visible(pid).contains(where: {$0.0 == id && $0.1 == rect}),
          frame(win) == rect else { throw Fault.stale_frame }
    let stamp = digest(try JSONSerialization.data(withJSONObject:record,options:.sortedKeys))
    if op == "act" {
        guard req["stamp"] as? String == stamp else { throw Fault.stale_frame }
        try submit(req,app,root,win,tree,rect)
        try await Task.sleep(nanoseconds:200_000_000)
        let stillOpen = visible(pid).contains(where: {$0.0 == id})
        return ["submitted":true,"window_open":stillOpen,"active":app.isActive]
    }
    guard op == "observe" else { throw Fault.denied }
    record["active"] = app.isActive
    record["stamp"] = stamp
    if let image { record["image"] = "data:image/jpeg;base64," + image.base64EncodedString() }
    return record
}

@main struct Helper {
    static func main() async {
        var reply: Object
        do {
            let data = FileHandle.standardInput.readDataToEndOfFile()
            guard data.count < 65536, let request = try JSONSerialization.jsonObject(with:data) as? Object
            else { throw Fault.denied }
            reply = try await run(request)
        } catch let error as Fault { reply = ["error":error.rawValue] }
        catch { reply = ["error":"unknown_effect"] }
        if let data = try? JSONSerialization.data(withJSONObject:reply) { FileHandle.standardOutput.write(data) }
    }
}

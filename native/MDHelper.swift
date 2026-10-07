import Foundation
import AppKit
import ApplicationServices
import ScreenCaptureKit
import ImageIO
import UniformTypeIdentifiers
import CryptoKit

// This adapter deliberately exposes only MD observation, the fixed bridge entries and the
// fingerprint-guarded answer to an inspected MD dialog.
let bundleID = "com.clovirtualfashion.MarvelousDesigner_PER"
// Workspace root: build/md-helper -> <root>; build/MDHelper.app/Contents/MacOS/md-helper -> <root>.
// MDHelper.app (MD_HELPER_MODE=app) is launched through LaunchServices so macOS attributes
// Accessibility to the app itself rather than to the client that started the broker. It is
// ad-hoc signed: the grant is tied to this exact build and must be renewed after a rebuild.
let root: URL = {
    let bundle = Bundle.main.bundleURL.resolvingSymlinksInPath()
    if bundle.pathExtension == "app" { return bundle.deletingLastPathComponent().deletingLastPathComponent() }
    return URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent().deletingLastPathComponent()
}()
struct Invocation { var command: String; var extra: [String]; var resultFile: String? }
func parseInvocation(_ argv: [String]) -> Invocation {
    var rest: [String] = []
    var resultFile: String? = nil
    var index = 0
    while index < argv.count {
        let arg = argv[index]
        if arg == "--result-file", index + 1 < argv.count { resultFile = argv[index + 1]; index += 2; continue }
        if !arg.hasPrefix("-psn_") { rest.append(arg) }
        index += 1
    }
    return Invocation(command: rest.first ?? "info", extra: Array(rest.dropFirst()), resultFile: resultFile)
}
let invocation = parseInvocation(Array(CommandLine.arguments.dropFirst()))
// Set immediately before an action that can execute Python inside MD (Run press or
// plug-in pick). Every failure reports pre_run = !runAttempted so the broker can tell a
// provably undispatched request from an uncertain one.
nonisolated(unsafe) var runAttempted = false
enum AdapterError: Error { case failed(String, String) }
func fail(_ code: String, _ message: String) throws -> Never { throw AdapterError.failed(code, message) }
func emit(_ value: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    if let file = invocation.resultFile {
        let url = URL(fileURLWithPath: file)
        do {
            try data.write(to: url, options: [.atomic])
            _ = chmod(url.path, 0o600)
        } catch { FileHandle.standardError.write("result file write failed: \(error)\n".data(using: .utf8)!) }
    }
    print(String(data: data, encoding: .utf8)!)
}
func attr(_ el: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(el, name as CFString, &value) == .success ? value : nil
}
func string(_ el: AXUIElement, _ name: String) -> String { attr(el, name) as? String ?? "" }
func children(_ el: AXUIElement) -> [AXUIElement] { attr(el, kAXChildrenAttribute) as? [AXUIElement] ?? [] }
func find(_ node: AXUIElement, depth: Int = 0, until deadline: Date = .distantFuture, _ match: (AXUIElement) -> Bool) -> AXUIElement? {
    if match(node) { return node }
    if depth >= 18 || Date() > deadline { return nil }
    for child in children(node) { if let found = find(child, depth: depth + 1, until: deadline, match) { return found } }
    return nil
}
func identifier(_ el: AXUIElement) -> String { string(el, kAXIdentifierAttribute) }
func byID(_ node: AXUIElement, _ suffix: String) -> AXUIElement? { find(node) { identifier($0).hasSuffix(suffix) } }
func action(_ el: AXUIElement, _ name: String = kAXPressAction) throws {
    let status = AXUIElementPerformAction(el, name as CFString)
    if status != .success { try fail("AX_ACTION_FAILED", "AX action \(name) failed (\(status.rawValue))") }
}
func host() throws -> (NSRunningApplication, AXUIElement) {
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
    guard apps.count == 1, let app = apps.first else { try fail("APP_IDENTITY", "Expected exactly one running Marvelous Designer Personal instance") }
    let path = app.bundleURL?.resolvingSymlinksInPath().path ?? ""
    guard path == "/Applications/MarvelousDesigner.app" else { try fail("APP_IDENTITY", "Unexpected application bundle path") }
    // Every AX request is answered by MD's main thread. While a native call keeps it busy the
    // default 6 s per request turned a tree walk into minutes; fail fast instead (process-wide).
    _ = AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 1.5)
    return (app, AXUIElementCreateApplication(app.processIdentifier))
}
func requireAX() throws {
    if Bundle.main.bundleURL.pathExtension == "app" {
        // App mode: macOS checks this bundle itself, whichever client started the broker.
        guard AXIsProcessTrusted() else { try fail("ACCESSIBILITY_REQUIRED", "macOS Accessibility is not granted to \"Marvelous MCP Helper\" (\(Bundle.main.bundleURL.path)). Enable it once in System Settings > Privacy & Security > Accessibility; it applies to Claude and Codex alike and needs no restart. No permission was changed automatically.") }
        return
    }
    guard AXIsProcessTrusted() else { try fail("ACCESSIBILITY_REQUIRED", "macOS Accessibility is not granted to the process that started the shared Marvelous broker. Codex and Claude share one broker, and the client that started it first (Claude Desktop's node binary, Codex, or Terminal) is the one macOS checks; with MD_HELPER_MODE=app it is MDHelper.app instead. Grant that app in System Settings > Privacy & Security > Accessibility and restart the broker, or start the persistent bridge once per MD session via Plugins > Plug-in > Marvelous MCP Bridge (no per-command Accessibility needed). No permission was changed automatically.") }
}
func windows(_ app: AXUIElement) -> [AXUIElement] { attr(app, kAXWindowsAttribute) as? [AXUIElement] ?? [] }
func windowSummary(_ window: AXUIElement) -> [String: Any] {
    var labels: [[String: String]] = []
    func walk(_ node: AXUIElement, _ depth: Int) {
        guard depth < 12, labels.count < 80 else { return }
        let role = string(node, kAXRoleAttribute)
        let title = string(node, kAXTitleAttribute)
        let description = string(node, kAXDescriptionAttribute)
        if [kAXButtonRole, kAXTextFieldRole, kAXStaticTextRole, kAXCheckBoxRole].contains(role) {
            labels.append(["role": role, "title": title, "description": description, "id": identifier(node)])
        }
        for child in children(node) { walk(child, depth + 1) }
    }
    walk(window, 0)
    return ["role": string(window, kAXRoleAttribute), "title": string(window, kAXTitleAttribute), "subrole": string(window, kAXSubroleAttribute), "id": identifier(window), "controls": labels]
}
func editor(_ app: AXUIElement) -> AXUIElement? { find(app) { identifier($0).hasSuffix("CodeEditor.menubarFrame.playButton") } }
func dialogWindows(_ app: AXUIElement) -> [AXUIElement] {
    let focused = attr(app, kAXFocusedWindowAttribute)
    return windows(app).filter { window in
        let role = string(window, kAXRoleAttribute)
        let subrole = string(window, kAXSubroleAttribute)
        let modal = (attr(window, kAXModalAttribute) as? Bool) ?? false
        let isFocused = focused.map { CFEqual($0, window) } ?? false
        // Qt publishes hidden helper windows with AXDialog subrole. Subrole alone
        // does not establish a live modal; use modal/sheet or actual focus.
        let candidate = modal || role == kAXSheetRole || (isFocused && (subrole == kAXDialogSubrole || role == "AXDialog"))
        // The deep editor search is the expensive part: only for real dialog candidates.
        return candidate && editor(window) == nil
    }
}
func windowHeader(_ window: AXUIElement) -> [String: Any] {
    ["role": string(window, kAXRoleAttribute), "subrole": string(window, kAXSubroleAttribute), "title": string(window, kAXTitleAttribute), "modal": (attr(window, kAXModalAttribute) as? Bool) ?? false]
}
func blockedDialogs(_ app: AXUIElement) -> [[String: Any]] { dialogWindows(app).map(windowHeader) }
// Dialog answering. The broker decides which answer is allowed (src/dialog.ts); this side only reads
// the dialog, re-checks its fingerprint and the requested button at press time, and presses.
func label(_ el: AXUIElement) -> String {
    let title = string(el, kAXTitleAttribute)
    return (title.isEmpty ? string(el, kAXDescriptionAttribute) : title).trimmingCharacters(in: .whitespacesAndNewlines)
}
func element(_ value: CFTypeRef?) -> AXUIElement? {
    guard let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return unsafeBitCast(value, to: AXUIElement.self)
}
let windowChrome: Set<String> = [kAXCloseButtonSubrole, kAXMinimizeButtonSubrole, kAXZoomButtonSubrole, kAXFullScreenButtonSubrole]
struct DialogButton { let title: String; let enabled: Bool; let element: AXUIElement }
struct DialogContent { var texts: [String] = []; var buttons: [DialogButton] = []; var secureField = false }
func dialogContent(_ window: AXUIElement) -> DialogContent {
    var content = DialogContent()
    func walk(_ node: AXUIElement, _ depth: Int) {
        guard depth < 14 else { return }
        let role = string(node, kAXRoleAttribute)
        let subrole = string(node, kAXSubroleAttribute)
        if role == "AXSecureTextField" || subrole == kAXSecureTextFieldSubrole { content.secureField = true }
        if role == kAXStaticTextRole, content.texts.count < 40 {
            let text = ((attr(node, kAXValueAttribute) as? String) ?? label(node)).trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { content.texts.append(String(text.prefix(500))) }
        } else if role == kAXButtonRole, !windowChrome.contains(subrole), content.buttons.count < 24 {
            let title = label(node)
            if !title.isEmpty { content.buttons.append(DialogButton(title: title, enabled: (attr(node, kAXEnabledAttribute) as? Bool) ?? false, element: node)) }
        }
        for child in children(node) { walk(child, depth + 1) }
    }
    walk(window, 0)
    return content
}
// Identity of what the caller saw: header, texts and button titles of one dialog in this MD process
// (enabled states and positions excluded). A different dialog, or the same one in another MD
// instance, gets another fingerprint, so an answer never lands on a dialog nobody inspected.
func fingerprint(_ window: AXUIElement, _ content: DialogContent, _ pid: pid_t) -> String {
    var canonical = windowHeader(window)
    canonical["pid"] = Int(pid)
    canonical["texts"] = content.texts
    canonical["buttons"] = content.buttons.map { $0.title }
    let data = try! JSONSerialization.data(withJSONObject: canonical, options: [.sortedKeys])
    return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
}
func dialogDetail(_ window: AXUIElement, _ pid: pid_t) -> [String: Any] {
    let content = dialogContent(window)
    var detail = windowHeader(window)
    detail["texts"] = content.texts
    detail["buttons"] = content.buttons.map { ["title": $0.title, "enabled": $0.enabled] as [String: Any] }
    detail["secure_text_field"] = content.secureField
    detail["cancel_button"] = element(attr(window, kAXCancelButtonAttribute)).map(label) ?? NSNull()
    detail["default_button"] = element(attr(window, kAXDefaultButtonAttribute)).map(label) ?? NSNull()
    detail["fingerprint"] = fingerprint(window, content, pid)
    return detail
}
func answerDialog(_ running: NSRunningApplication, _ app: AXUIElement, _ wanted: String, _ mode: String, _ button: String) throws -> [String: Any] {
    try requireAX()
    let pid = running.processIdentifier
    let matches = dialogWindows(app).compactMap { window -> (AXUIElement, DialogContent)? in
        let content = dialogContent(window)
        return fingerprint(window, content, pid) == wanted ? (window, content) : nil
    }
    guard matches.count == 1 else { try fail(matches.isEmpty ? "DIALOG_CHANGED" : "DIALOG_AMBIGUOUS", matches.isEmpty ? "No open MD dialog has this fingerprint any more; inspect again" : "Several open MD dialogs share this fingerprint; nothing was pressed") }
    let (window, content) = matches[0]
    guard !content.secureField else { try fail("DIALOG_NOT_ALLOWED", "The dialog has a secure text field; it is never answered automatically") }
    var pressed: String
    switch mode {
    case "button":
        let hits = content.buttons.filter { $0.title == button }
        guard hits.count == 1 else { try fail(hits.isEmpty ? "BUTTON_NOT_FOUND" : "BUTTON_AMBIGUOUS", "The dialog has \(hits.count) buttons titled \"\(button)\"") }
        guard hits[0].enabled else { try fail("BUTTON_DISABLED", "The button \"\(button)\" is disabled") }
        runAttempted = true
        try action(hits[0].element)
        pressed = "button:" + button
    case "escape":
        // The dialog's own cancel button first (what Escape triggers), then an exact "Cancel", then the key.
        runAttempted = true
        if let cancel = element(attr(window, kAXCancelButtonAttribute)) {
            try action(cancel)
            pressed = "cancel_button:" + label(cancel)
        } else if let cancel = content.buttons.first(where: { $0.title.caseInsensitiveCompare("Cancel") == .orderedSame }) {
            try action(cancel.element)
            pressed = "button:" + cancel.title
        } else {
            let source = CGEventSource(stateID: .hidSystemState)
            for down in [true, false] { CGEvent(keyboardEventSource: source, virtualKey: 53, keyDown: down)?.postToPid(pid) }
            pressed = "escape_key"
        }
    default: try fail("INVALID_ARGUMENT", "dialog-answer mode must be button or escape")
    }
    var gone = false
    let until = Date().addingTimeInterval(3)
    repeat {
        Thread.sleep(forTimeInterval: 0.1)
        gone = !dialogWindows(app).contains { fingerprint($0, dialogContent($0), pid) == wanted }
    } while !gone && Date() < until
    return ["status": gone ? "answered" : "pressed", "pressed": pressed, "dialog_gone": gone, "pid": pid, "pre_run": false,
            "remaining_dialogs": dialogWindows(app).map { dialogDetail($0, pid) }]
}
func menu(_ app: AXUIElement, title: String) -> AXUIElement? {
    guard let bar = attr(app, kAXMenuBarAttribute) else { return nil }
    let barElement = unsafeBitCast(bar, to: AXUIElement.self)
    return children(barElement).first { string($0, kAXTitleAttribute) == title }
}
func openPlugins(_ app: AXUIElement) throws -> AXUIElement {
    guard let plugins = menu(app, title: "Plugins") else { try fail("UI_PROFILE_MISMATCH", "Plugins menu not found; this adapter expects the observed English MD UI") }
    try action(plugins, kAXPickAction)
    return plugins
}
func pluginManager(_ running: NSRunningApplication, _ app: AXUIElement) throws -> [String: Any] {
    try requireAX()
    guard blockedDialogs(app).isEmpty else { try fail("MODAL_BLOCKED", "Resolve the open MD dialog before plugin setup") }
    running.activate(options: [])
    let plugins = try openPlugins(app)
    guard let item = find(plugins, { string($0, kAXTitleAttribute) == "Plug-in Manager" }) else { try fail("UI_PROFILE_MISMATCH", "Official Plug-in Manager menu item unavailable") }
    try action(item, kAXPickAction)
    guard let manager = windows(app).first(where: { byID($0, "PluginMain.AddPlugInFile") != nil }) else { try fail("UI_PROFILE_MISMATCH", "Plug-in Manager controls did not appear") }
    try action(manager, kAXRaiseAction)
    _ = AXUIElementSetAttributeValue(app, kAXFocusedWindowAttribute as CFString, manager)
    return ["status": "observed", "adapter": "official-plugin-manager", "pid": running.processIdentifier]
}
func waitFind(_ app: AXUIElement, timeout: Double = 3, _ match: (AXUIElement) -> Bool) -> AXUIElement? {
    let until = Date().addingTimeInterval(timeout)
    repeat {
        if let el = find(app, match) { return el }
        Thread.sleep(forTimeInterval: 0.08)
    } while Date() < until
    return nil
}
// The only script the editor receives is the one-shot dispatcher launcher. An editor may still
// hold the persistent launcher written by helpers before 2026-10-07; it counts as ours too.
func launcher(_ script: URL) -> String {
    let pathLiteral = String(data: try! JSONSerialization.data(withJSONObject: [script.path], options: [.withoutEscapingSlashes]), encoding: .utf8)!.dropFirst().dropLast()
    // The persistent autostart marker lets an already running loop ignore this start
    // instead of treating it as the user's plug-in stop toggle.
    let globals = script.lastPathComponent == "persistent_bridge.py" ? "init_globals={\"MARVELOUS_MCP_AUTOSTART\": True}, " : ""
    return "import runpy\nrunpy.run_path(\(pathLiteral), \(globals)run_name=\"__main__\")\n"
}
let dispatcherScript = root.appendingPathComponent("bridge/dispatcher.py")
let persistentScript = root.appendingPathComponent("bridge/persistent_bridge.py")
// The registered bridge entry, read from the closed menu: walking AX children opens no menu.
func bridgeEntry(_ app: AXUIElement) -> AXUIElement? {
    guard let plugins = menu(app, title: "Plugins") else { return nil }
    return find(plugins) { string($0, kAXRoleAttribute) == kAXMenuItemRole && string($0, kAXTitleAttribute).trimmingCharacters(in: .whitespacesAndNewlines) == "Marvelous MCP Bridge" }
}
// Starts the persistent bridge without the user. AXPress on the entry of the *closed* menu runs
// its QAction (live MD 2026.1.219, 2026-10-07: serving after ~2 s on a fresh interpreter, ~60 ms
// after) without opening a menu, moving the pointer or activating MD, so the captured menu bar of
// the old editor/menu-pick path cannot occur. The entry toggles; the marker written first makes
// persistent_bridge.py treat this press as start-only.
func startBridge(_ running: NSRunningApplication, _ app: AXUIElement) throws -> [String: Any] {
    try requireAX()
    guard FileManager.default.fileExists(atPath: persistentScript.path) else { try fail("BRIDGE_MISSING", "Build/install the Python bridge first") }
    guard blockedDialogs(app).isEmpty else { try fail("MODAL_BLOCKED", "An MD dialog is open; the bridge can start once it is closed") }
    guard let entry = bridgeEntry(app) else { try fail("PLUGIN_NOT_REGISTERED", "Plugins > Plug-in > Marvelous MCP Bridge is not registered in this MD; add bridge/launch.py once in the Plug-in Manager") }
    // MD keeps its menus disabled after launch until the main window is shown.
    guard (attr(entry, kAXEnabledAttribute) as? Bool) == true else { try fail("MD_STARTING", "MD's menus are still locked while it starts; retry in a few seconds") }
    let marker = root.appendingPathComponent("runtime/persistent-autostart.json")
    let now = Date().timeIntervalSince1970
    do {
        let data = try JSONSerialization.data(withJSONObject: ["schema_version": "1", "pid": Int(running.processIdentifier), "created_at": now, "expires_at": now + 15], options: [.sortedKeys])
        try data.write(to: marker, options: [.atomic])
        _ = chmod(marker.path, 0o600)
    } catch { try fail("MARKER_WRITE_FAILED", "Cannot write the start-only marker: \(error)") }
    runAttempted = true
    try action(entry, kAXPressAction)
    return ["status": "triggered", "adapter": "persistent-start", "pid": running.processIdentifier, "pre_run": false]
}
func dispatch(_ running: NSRunningApplication, _ app: AXUIElement, editorOnly: Bool = false) throws -> [String: Any] {
    try requireAX()
    let dialogs = blockedDialogs(app)
    guard dialogs.isEmpty else { try fail("MODAL_BLOCKED", "An unrecognized MD dialog is open; inspect and resolve explicitly") }
    let bridge = dispatcherScript
    guard FileManager.default.fileExists(atPath: bridge.path) else { try fail("BRIDGE_MISSING", "Build/install the Python bridge first") }
    guard FileManager.default.fileExists(atPath: root.appendingPathComponent("runtime/inbox/request.json").path) else { try fail("REQUEST_MISSING", "Broker request file missing") }
    running.activate(options: [])
    let plugins = try openPlugins(app)
    // An already available editor is the reproducible entry on this host.
    // Prefer it; menu-trigger success alone did not always execute the plug-in.
    if !editorOnly, editor(app) == nil, let plug = find(plugins, { string($0, kAXTitleAttribute) == "Plug-in" }) {
        try action(plug)
        if let entry = waitFind(app, timeout: 1, { string($0, kAXTitleAttribute).trimmingCharacters(in: .whitespacesAndNewlines) == "Marvelous MCP Bridge" }) {
            // Qt menu AXPress can merely select a padded plug-in item. AXPick
            // invokes the registered entry, as for the official manager item.
            runAttempted = true
            try action(entry, kAXPickAction)
            return ["status": "triggered", "adapter": "python-plugin", "pid": running.processIdentifier, "pre_run": false]
        }
    }
    // Dismiss only the menu opened by this adapter, never an unknown dialog.
    _ = AXUIElementPerformAction(plugins, kAXCancelAction as CFString)
    if editor(app) == nil {
        let reopened = try openPlugins(app)
        guard let item = find(reopened, { string($0, kAXTitleAttribute) == "Python Editor" }) else {
            _ = AXUIElementPerformAction(reopened, kAXCancelAction as CFString)
            try fail("UI_PROFILE_MISMATCH", "Python Editor menu item not found")
        }
        // Live on a fresh MD 2026.1 session AXPress only highlighted the Qt menu item;
        // AXPick invokes it (as for the plug-in entry). Press stays the fallback.
        if AXUIElementPerformAction(item, kAXPickAction as CFString) != .success { try action(item) }
        guard waitFind(app, timeout: 8, { identifier($0).hasSuffix("CodeEditor.menubarFrame.playButton") }) != nil else {
            // Never leave a menu opened by this adapter behind: a stuck Qt menu blocks all MD input.
            _ = AXUIElementPerformAction(reopened, kAXCancelAction as CFString)
            try fail("EDITOR_UNAVAILABLE", "Python Editor did not become observable")
        }
    }
    guard let input = byID(app, "CodeEditor.QSplitter.textEditorFrame.QCodeEditor"), let play = editor(app) else { try fail("UI_PROFILE_MISMATCH", "Python Editor controls unavailable") }
    // Refuse to overwrite user code. Empty editor or one of our exact fixed launchers only.
    let target = launcher(bridge)
    let current = string(input, kAXValueAttribute)
    guard current.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || current == launcher(dispatcherScript) || current == launcher(persistentScript) else { try fail("EDITOR_HAS_USER_CODE", "Python Editor contains another script; save/clear it explicitly before bridge use") }
    let changed = AXUIElementSetAttributeValue(input, kAXValueAttribute as CFString, target as CFString)
    guard changed == .success, string(input, kAXValueAttribute) == target else { try fail("EDITOR_WRITE_FAILED", "The fixed launcher was not accepted by the editor") }
    runAttempted = true
    try action(play)
    return ["status": "triggered", "adapter": "python-editor", "pid": running.processIdentifier, "pre_run": false]
}
func capture(_ pid: pid_t, path: String) async throws -> [String: Any] {
    guard CGPreflightScreenCaptureAccess() else { try fail("SCREEN_CAPTURE_REQUIRED", "Screen recording permission is required for targeted window capture") }
    let output = URL(fileURLWithPath: path).standardizedFileURL
    let parent = output.deletingLastPathComponent().resolvingSymlinksInPath()
    let allowed = root.appendingPathComponent("artifacts").resolvingSymlinksInPath().path
    guard allowed.hasPrefix(root.path + "/") else { try fail("PATH_POLICY", "Artifacts directory must remain inside the workspace") }
    guard parent.path == allowed || parent.path.hasPrefix(allowed + "/"), output.pathExtension.lowercased() == "png" else { try fail("PATH_POLICY", "Capture output must be a new PNG in this workspace artifacts directory") }
    guard !FileManager.default.fileExists(atPath: output.path) else { try fail("ALREADY_EXISTS", "Capture file already exists") }
    let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    let candidates = content.windows.filter { $0.owningApplication?.processID == pid && $0.windowLayer == 0 && $0.frame.width > 300 }
    guard let window = candidates.max(by: { $0.frame.width * $0.frame.height < $1.frame.width * $1.frame.height }) else { try fail("WINDOW_UNAVAILABLE", "No on-screen MD window found") }
    let filter = SCContentFilter(desktopIndependentWindow: window)
    let config = SCStreamConfiguration()
    config.width = Int(window.frame.width * 2)
    config.height = Int(window.frame.height * 2)
    config.showsCursor = false
    let cg = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
    let encoded = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(encoded as CFMutableData, UTType.png.identifier as CFString, 1, nil) else { try fail("CAPTURE_WRITE", "PNG destination unavailable") }
    CGImageDestinationAddImage(destination, cg, nil)
    guard CGImageDestinationFinalize(destination) else { try fail("CAPTURE_WRITE", "PNG write failed") }
    try (encoded as Data).write(to: output, options: [.withoutOverwriting])
    return ["status": "captured", "path": output.path, "width": cg.width, "height": cg.height, "window_id": window.windowID, "scope": "Marvelous Designer window"]
}
@main @MainActor struct Main {
    static func main() async {
        do {
            // ScreenCaptureKit requires an initialized AppKit/WindowServer
            // connection even for this windowless command-line adapter.
            _ = NSApplication.shared
            NSApplication.shared.setActivationPolicy(.prohibited)
            let command = invocation.command
            let (running, app) = try host()
            let appMode = Bundle.main.bundleURL.pathExtension == "app"
            switch command {
            case "info":
                emit(["status": "available", "bundle_id": bundleID, "pid": running.processIdentifier, "accessibility": AXIsProcessTrusted(), "screen_capture": CGPreflightScreenCaptureAccess(), "helper_version": "0.3.0", "helper_mode": appMode ? "app" : "direct", "app_path": running.bundleURL!.path])
            case "request-accessibility":
                let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
                let trusted = AXIsProcessTrustedWithOptions(options)
                emit(["status": trusted ? "available" : "waiting_for_os_permission", "accessibility": trusted, "helper_path": appMode ? Bundle.main.bundleURL.path : root.appendingPathComponent("build/md-helper").path])
            case "inspect":
                try requireAX()
                let started = Date()
                let dialogs = dialogWindows(app).map { dialogDetail($0, running.processIdentifier) }
                // Walking MD's whole Qt tree for the editor took ~12 s: bound it, report unknown.
                let budget = Date().addingTimeInterval(3)
                let editorFound = find(app, until: budget) { identifier($0).hasSuffix("CodeEditor.menubarFrame.playButton") } != nil
                let editorState: Any = editorFound ? true : (Date() > budget ? "unknown" : false)
                emit(["status": "observed", "pid": running.processIdentifier, "dialogs": dialogs, "python_editor_open": editorState, "windows": windows(app).map(windowSummary), "scope": "bound MD instance", "seconds": (Date().timeIntervalSince(started) * 100).rounded() / 100])
            case "plugin-manager": emit(try pluginManager(running, app))
            case "dispatch": emit(try dispatch(running, app))
            case "dispatch-editor": emit(try dispatch(running, app, editorOnly: true))
            case "start-persistent": emit(try startBridge(running, app))
            case "dialog-answer":
                guard invocation.extra.count == 3 else { try fail("INVALID_ARGUMENT", "dialog-answer requires fingerprint, mode and button title") }
                emit(try answerDialog(running, app, invocation.extra[0], invocation.extra[1], invocation.extra[2]))
            case "capture":
                guard invocation.extra.count == 1 else { try fail("INVALID_ARGUMENT", "capture requires one output PNG path") }
                emit(try await capture(running.processIdentifier, path: invocation.extra[0]))
            default: try fail("UNKNOWN_COMMAND", "Only info, inspect, plugin-manager, dispatch, dispatch-editor, start-persistent, dialog-answer and capture are exposed")
            }
        } catch AdapterError.failed(let code, let message) { emit(["status": "blocked", "pre_run": !runAttempted, "error": ["code": code, "message": message]]); exit(1) }
        catch { emit(["status": "failed", "pre_run": !runAttempted, "error": ["code": "HELPER_ERROR", "message": String(describing: error)]]); exit(1) }
    }
}

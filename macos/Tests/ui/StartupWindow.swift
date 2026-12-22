import AppKit
import ApplicationServices
import CoreGraphics
import Foundation

let mode = CommandLine.arguments[1]
let url = URL(fileURLWithPath: CommandLine.arguments[2]).standardizedFileURL
if mode == "probe" {
    let result: [String: Any] = ["home": FileManager.default.homeDirectoryForCurrentUser.path,
        "onboardingFinished": UserDefaults.standard.bool(forKey: "onboardingFinished")]
    print(String(decoding: try! JSONSerialization.data(withJSONObject: result), as: UTF8.self))
    exit(0)
}

func report(_ app: NSRunningApplication) {
    let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    let normal = windows.filter {
        ($0[kCGWindowOwnerPID as String] as? Int32) == app.processIdentifier && ($0[kCGWindowLayer as String] as? Int) == 0
    }
    let all = CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    let allNormal = all.filter {
        ($0[kCGWindowOwnerPID as String] as? Int32) == app.processIdentifier && ($0[kCGWindowLayer as String] as? Int) == 0
    }
    let result: [String: Any] = ["pid": app.processIdentifier, "accessory": app.activationPolicy == .accessory,
        "finishedLaunching": app.isFinishedLaunching,
        "windows": normal.compactMap { $0[kCGWindowNumber as String] as? Int },
        "allWindows": allNormal.compactMap { $0[kCGWindowNumber as String] as? Int },
        "screenCapture": CGPreflightScreenCaptureAccess(), "accessibility": AXIsProcessTrusted()]
    let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
    print(String(decoding: data, as: UTF8.self))
}

if mode == "launch" || mode == "reopen" || mode == "launch-isolated" {
    let configuration = NSWorkspace.OpenConfiguration()
    if mode == "launch-isolated" {
        let home = URL(fileURLWithPath: CommandLine.arguments[3]).standardizedFileURL.path
        configuration.environment = ["HOME": home, "CFFIXED_USER_HOME": home]
        configuration.arguments = Array(CommandLine.arguments.dropFirst(4))
    } else { configuration.arguments = Array(CommandLine.arguments.dropFirst(3)) }
    configuration.createsNewApplicationInstance = mode != "reopen"
    NSWorkspace.shared.openApplication(at: url, configuration: configuration) { app, error in
        guard let app else { print("launch error: \(String(describing: error))"); exit(1) }
        Task { @MainActor in
            do { try await Task.sleep(for: .seconds(1)) } catch { exit(1) }
            report(app)
            exit(0)
        }
    }
    RunLoop.main.run()
} else {
    guard let pid = Int32(CommandLine.arguments[3]), let app = NSRunningApplication(processIdentifier: pid),
          app.bundleURL?.standardizedFileURL == url else { exit(1) }
    report(app)
    if mode == "quit" { guard app.terminate() else { exit(1) } }
}

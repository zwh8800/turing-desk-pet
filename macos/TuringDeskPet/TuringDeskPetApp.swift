import AppKit
import Combine
import SwiftUI

@main
struct TuringDeskPetApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        MenuBarExtra {
            CoreMenu(supervisor: delegate.supervisor, openSettings: delegate.openSettings)
        } label: {
            Image(nsImage: PixelCatIcon.image)
                .renderingMode(.template)
                .accessibilityLabel("Turing 桌宠")
                .help("Turing 桌宠")
        }
        .menuBarExtraStyle(.menu)
    }
}

private enum PixelCatIcon {
    static let image: NSImage = {
        let pixels = [
            "  ##          ##  ",
            "  ####      ####  ",
            "  ##  ######  ##  ",
            "  ##          ##  ",
            "  ##          ##  ",
            "##              ##",
            "##   ##    ##   ##",
            "##   ##    ##   ##",
            "##              ##",
            "##      ##      ##",
            "##    ##  ##    ##",
            "  ##          ##  ",
            "    ##########    ",
        ]
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: true) { _ in
            NSGraphicsContext.saveGraphicsState()
            defer { NSGraphicsContext.restoreGraphicsState() }
            NSGraphicsContext.current?.cgContext.setShouldAntialias(false)
            NSColor.black.setFill()
            let path = NSBezierPath()
            for (y, row) in pixels.enumerated() {
                for (x, pixel) in row.enumerated() where pixel == "#" {
                    path.appendRect(NSRect(x: CGFloat(x), y: CGFloat(y + 2), width: 1, height: 1))
                }
            }
            path.fill()
            return true
        }
        image.isTemplate = true
        return image
    }()
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let supervisor = CoreSupervisor()
    private lazy var settingsWindow = SettingsWindowController(supervisor: supervisor)
    private var startupObservation: AnyCancellable?
    private var terminating = false

    func openSettings() { settingsWindow.open() }

    func applicationDidFinishLaunching(_ notification: Notification) {
        supervisor.start()
        if supervisor.state == .conflict || CommandLine.arguments.contains("--show-settings") ||
            (supervisor.previewDirectory == nil && !UserDefaults.standard.bool(forKey: "onboardingFinished")) {
            openSettings()
        } else if supervisor.previewDirectory == nil && supervisor.state == .starting {
            startupObservation = supervisor.$state.first { $0 != .starting }
                .receive(on: DispatchQueue.main)
                .sink { [weak self] state in
                    guard let self, !self.terminating else { return }
                    self.startupObservation = nil
                    if state == .conflict { self.openSettings() }
                }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        terminating = true
        startupObservation?.cancel()
        startupObservation = nil
        supervisor.terminate {
            DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openSettings()
        return true
    }
}

private struct CoreMenu: View {
    @ObservedObject var supervisor: CoreSupervisor
    let openSettings: () -> Void

    var body: some View {
        Text("Turing 桌宠 · \(supervisor.stateText)")
        Text("屏幕：\(supervisor.screenText)")
        if !supervisor.detail.isEmpty { Text(supervisor.detail) }
        Divider()
        Button(supervisor.snapshot?.paused == true ? "恢复副屏显示" : "暂停副屏显示") {
            supervisor.perform(supervisor.snapshot?.paused == true ? "resume" : "pause")
        }.disabled(supervisor.state != .running)
        Menu("亮度") {
            ForEach([25, 50, 75, 100], id: \.self) { value in
                Button("\(value)%") { supervisor.updateBrightness(value) }
            }
        }.disabled(supervisor.state != .running || supervisor.applyingConfiguration || supervisor.configuration.blocked)
        Toggle("主屏休眠时关闭副屏", isOn: Binding(
            get: { supervisor.configuration.desired.followSleep },
            set: { value in supervisor.updateConfiguration { $0.followSleep = value } }
        )).disabled(supervisor.state != .running || supervisor.applyingConfiguration || supervisor.configuration.blocked)
        Button("刷新天气") { supervisor.perform("refresh_weather") }
            .disabled(supervisor.state != .running || !supervisor.configuration.desired.weatherEnabled
                      || supervisor.snapshot?.weather?.status == "loading")
        Divider()
        Button("详细配置…", action: openSettings).keyboardShortcut(",")
        Button("重启桌宠服务") { supervisor.restart() }
            .disabled(!supervisor.canRestart)
        Button("关于 Turing 桌宠") {
            NSApp.activate(ignoringOtherApps: true)
            NSApp.orderFrontStandardAboutPanel(options: [
                .applicationName: "Turing 桌宠",
                .applicationVersion: "0.2.0 · 原生开发版",
                .credits: NSAttributedString(string: "原生菜单栏应用 · 本地 AI Agent 状态副屏\n托管素材、天气城市、Agent 接入与旧版迁移均在详细配置中；真实验收与正式发行尚待完成。"),
            ])
        }
        Divider()
        Button("退出 Turing 桌宠") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}

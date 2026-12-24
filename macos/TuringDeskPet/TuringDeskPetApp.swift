import AppKit
import Combine
import SwiftUI

@main
struct TuringDeskPetApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        MenuBarExtra {
            CoreMenu(
                supervisor: delegate.supervisor,
                openSettings: delegate.openSettings,
                checkForUpdates: delegate.checkForUpdates
            )
        } label: {
            Image(nsImage: TerminalCatIcon.image)
                .renderingMode(.template)
                .accessibilityLabel("Turing 桌宠")
                .help("Turing 桌宠")
        }
        .menuBarExtraStyle(.menu)
    }
}

private enum TerminalCatIcon {
    // 18 pt 模板图标：圆角方屏 + 猫耳 + 镂空终端提示符 >_
    // 图形按下面设计坐标等比放大 16%，并让放大后的包围盒在槽位里居中
    // （18 pt 槽位里实测上下留白 0.4 pt、左右 0.75 pt）。
    static let image: NSImage = {
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: true) { _ in
            NSGraphicsContext.saveGraphicsState()
            defer { NSGraphicsContext.restoreGraphicsState() }
            guard let context = NSGraphicsContext.current?.cgContext else { return false }
            context.setShouldAntialias(true)

            context.translateBy(x: 9, y: 9)
            context.scaleBy(x: 1.16, y: 1.16)
            context.translateBy(x: -9, y: -8.7)

            // 圆角小屏 + 两只猫耳
            context.setFillColor(NSColor.black.cgColor)
            context.addPath(CGPath(roundedRect: CGRect(x: 1.9, y: 3.6, width: 14.2, height: 12.5),
                                   cornerWidth: 3.1, cornerHeight: 3.1, transform: nil))
            context.fillPath()
            context.move(to: CGPoint(x: 3.0, y: 5.6))
            context.addLine(to: CGPoint(x: 3.6, y: 1.3))
            context.addLine(to: CGPoint(x: 7.8, y: 4.6))
            context.closePath()
            context.fillPath()
            context.move(to: CGPoint(x: 15.0, y: 5.6))
            context.addLine(to: CGPoint(x: 14.4, y: 1.3))
            context.addLine(to: CGPoint(x: 10.2, y: 4.6))
            context.closePath()
            context.fillPath()

            // 镂空提示符 >_（圆头端点、圆角转折）
            context.setBlendMode(.clear)
            context.setLineWidth(1.6)
            context.setLineCap(.round)
            context.setLineJoin(.round)
            context.move(to: CGPoint(x: 5.5, y: 7.3))
            context.addLine(to: CGPoint(x: 8.7, y: 9.85))
            context.addLine(to: CGPoint(x: 5.5, y: 12.4))
            context.strokePath()
            context.move(to: CGPoint(x: 10.2, y: 12.4))
            context.addLine(to: CGPoint(x: 12.7, y: 12.4))
            context.strokePath()
            return true
        }
        image.isTemplate = true
        return image
    }()
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let supervisor = CoreSupervisor()
    let updateCoordinator = UpdateCoordinator()
    private lazy var settingsWindow = SettingsWindowController(
        supervisor: supervisor,
        checkForUpdates: { [weak self] in self?.updateCoordinator.checkForUpdates() }
    )
    private var startupObservation: AnyCancellable?
    private var terminating = false

    func openSettings() { settingsWindow.open() }
    func checkForUpdates() { updateCoordinator.checkForUpdates() }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 老版本可能在首次引导未完成时就被日常使用；已有数据目录说明引导早已展示过，
        // 升级后不再补弹一次欢迎窗口。
        if supervisor.previewDirectory == nil,
           !UserDefaults.standard.bool(forKey: "onboardingFinished"),
           FileManager.default.fileExists(atPath: supervisor.configuration.directory.path) {
            UserDefaults.standard.set(true, forKey: "onboardingFinished")
        }
        supervisor.start()
        updateCoordinator.start()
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
    let checkForUpdates: () -> Void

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
        Button("设置…", action: openSettings).keyboardShortcut(",")
        Button("重启桌宠服务") { supervisor.restart() }
            .disabled(!supervisor.canRestart)
        Button("检查更新…", action: checkForUpdates)
        Button("关于 Turing 桌宠") {
            NSApp.activate(ignoringOtherApps: true)
            NSApp.orderFrontStandardAboutPanel(options: [
                .applicationName: "Turing 桌宠",
                .applicationVersion: AppInfo.version,
            ])
        }
        Divider()
        Button("退出 Turing 桌宠") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}

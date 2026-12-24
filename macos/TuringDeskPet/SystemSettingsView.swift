import AppKit
import ServiceManagement
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class LoginItemController: ObservableObject {
    @Published private(set) var status = SMAppService.mainApp.status
    @Published private(set) var message = ""

    var installed: Bool {
        Bundle.main.bundleURL.standardizedFileURL.path == "/Applications/Turing 桌宠.app"
    }
    var enabled: Bool { status == .enabled }
    var statusText: String {
        switch status {
        case .enabled: return "已开启"
        case .notRegistered: return "未开启"
        case .requiresApproval: return "等待系统批准"
        case .notFound: return "应用未找到"
        @unknown default: return "状态未知"
        }
    }
    func refresh() { status = SMAppService.mainApp.status }
    func setEnabled(_ value: Bool) {
        guard installed else { message = "需安装到“应用程序”文件夹"; return }
        do {
            if value { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            message = ""
        } catch { message = "无法更改登录项，请检查系统设置。" }
        refresh()
    }
}

struct GeneralSettingsView: View {
    @StateObject private var login = LoginItemController()
    @AppStorage("appearance") private var appearance = "system"
    let openOnboarding: () -> Void

    var body: some View {
        Group {
            Section("登录时打开") {
                Toggle("登录时打开 Turing 桌宠", isOn: Binding(get: { login.enabled }, set: login.setEnabled))
                    .disabled(!login.installed)
                if login.installed {
                    LabeledContent("系统登录项", value: login.statusText)
                } else {
                    LabeledContent("系统登录项", value: "需安装到“应用程序”文件夹")
                }
                if !login.message.isEmpty { Text(login.message).foregroundStyle(.red) }
                Button("打开系统登录项设置") { SMAppService.openSystemSettingsLoginItems() }
                Button("重新检测") { login.refresh() }
            }
            Section("外观") {
                Picker("外观", selection: $appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                Button("重新显示首次引导", action: openOnboarding)
            }
        }
        .onAppear { login.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in login.refresh() }
    }
}

struct OnboardingView: View {
    @ObservedObject var supervisor: CoreSupervisor
    let select: (String) -> Void
    @AppStorage("onboardingFinished") private var finished = false

    var body: some View {
        Group {
            Section {
                VStack(spacing: 10) {
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: 72, height: 72)
                    Text("欢迎使用 Turing 桌宠")
                        .font(.title2.weight(.semibold))
                    Text("在桌面副屏查看 DSH 和 Codex 的任务状态。")
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
            }
            if supervisor.state == .conflict {
                Section {
                    Label("已有桌宠正在运行", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.orange)
                    Button { select("旧版迁移") } label: {
                        Label("处理旧版迁移", systemImage: "arrow.triangle.2.circlepath")
                    }
                }
            } else if supervisor.state == .failed {
                Section {
                    Label("桌宠未能启动", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.red)
                    if !supervisor.detail.isEmpty { Text(supervisor.detail).foregroundStyle(.secondary) }
                }
            }
            Section("设置") {
                Button { select("屏幕") } label: { Label("屏幕与亮度", systemImage: "display") }
                Button { select("桌宠") } label: { Label("选择桌宠", systemImage: "square.grid.2x2") }
                Button { select("天气") } label: { Label("天气与城市", systemImage: "cloud.sun") }
                Button { select("Agent 接入") } label: { Label("Agent 接入", systemImage: "point.3.connected.trianglepath.dotted") }
                Button { select("通用") } label: { Label("登录项与外观", systemImage: "gearshape") }
            }
            Section {
                HStack {
                    Button("稍后配置") { finished = true; select("概览") }
                    Spacer()
                    Button("完成") { finished = true; select("概览") }
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.defaultAction)
                }
            }
        }
    }
}

struct DiagnosticsView: View {
    @ObservedObject var supervisor: CoreSupervisor
    var checkForUpdates: (() -> Void)? = nil
    @State private var exportMessage = ""
    private var home: URL { FileManager.default.homeDirectoryForCurrentUser }
    var body: some View {
        Group {
            Section("运行诊断") {
                LabeledContent("核心", value: supervisor.stateText)
                LabeledContent("屏幕", value: supervisor.screenText)
                LabeledContent("配置", value: supervisor.configurationStateText)
                LabeledContent("应用位置", value: Bundle.main.bundleURL.path)
                LabeledContent("版本", value: AppInfo.version)
                if !supervisor.detail.isEmpty { Text(supervisor.detail).foregroundStyle(.secondary) }
                Button("在 Finder 查看数据目录") {
                    NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: supervisor.configuration.directory.path)
                }
                Button("在 Finder 查看日志目录") {
                    let logs = supervisor.previewDirectory ?? home.appendingPathComponent("Library/Logs/turing-desk-pet")
                    NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: logs.path)
                }
                Button("导出脱敏诊断…") { export() }
                if !exportMessage.isEmpty { Text(exportMessage).font(.caption).foregroundStyle(.secondary) }
            }
            Section("软件更新") {
                Button("检查更新…") { checkForUpdates?() }
                    .disabled(checkForUpdates == nil)
                Text("默认每天自动检查 GitHub Releases 上的新版本；发现更新后会先询问是否安装。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("许可") {
                Button("查看随包依赖许可") {
                    NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/notices")])
                }
                Text("天气数据来自 Open-Meteo，公网 IP 归属城市来自 ipip.net。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func export() {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "Turing-诊断.json"
        panel.begin { response in
            guard response == .OK, let url = panel.url else { return }
            do {
                let report = DiagnosticReport(snapshot: supervisor.snapshot, desiredRevision: supervisor.configuration.desired.revision,
                    weatherEnabled: supervisor.configuration.desired.weatherEnabled, coreState: supervisor.stateText, appVersion: AppInfo.version)
                let encoder = JSONEncoder()
                encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
                encoder.dateEncodingStrategy = .iso8601
                try encoder.encode(report).write(to: url, options: .atomic)
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
                exportMessage = "已导出诊断文件。"
            } catch { exportMessage = "导出失败，请检查写入权限。" }
        }
    }
}

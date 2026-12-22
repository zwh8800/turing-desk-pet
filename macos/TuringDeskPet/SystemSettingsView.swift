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
        case .enabled: return "系统已登记：登录时打开主应用"
        case .notRegistered: return "尚未登记"
        case .requiresApproval: return "等待系统批准，请检查登录项设置"
        case .notFound: return "系统未找到应用"
        @unknown default: return "系统状态未知"
        }
    }
    func refresh() { status = SMAppService.mainApp.status }
    func setEnabled(_ value: Bool) {
        guard installed else { message = "请先把应用安装到 /Applications/Turing 桌宠.app，再登记登录项。"; return }
        do {
            if value { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            message = ""
        } catch { message = "系统未完成登录项操作；请检查系统设置。" }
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
                Text(login.statusText).foregroundStyle(.secondary)
                if !login.message.isEmpty { Text(login.message).foregroundStyle(.red) }
                if !login.installed { Text("当前为开发或未安装副本；正式安装到 /Applications 后才能登记，不能从 DMG 或临时目录登记。") }
                Button("打开系统登录项设置") { SMAppService.openSystemSettingsLoginItems() }
                Button("重新检测系统状态") { login.refresh() }
                Text("使用系统 mainApp 登录项，不新建 LaunchAgent、LaunchDaemon 或登录辅助应用。应用退出后本次会话停止，下次登录是否打开以系统设置为准。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("配置界面") {
                Picker("外观", selection: $appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                Button("重新打开首次引导", action: openOnboarding)
                Text("外观仅影响原生配置窗口；副屏的画面与刷新策略不变。")
                    .font(.caption).foregroundStyle(.secondary)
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
            Section("欢迎使用 Turing 桌宠") {
                Text("只观察 DSH / Codex 的任务状态，在 480×320 的 Turing 3.5 英寸 USB 屏上显示；不认领审批、不修改宿主结果。")
                Text("平时只在菜单栏运行。关闭本窗口不会停止桌宠；退出应用会停止核心并尽力关闭副屏。")
                LabeledContent("核心", value: supervisor.stateText)
                LabeledContent("副屏", value: supervisor.screenText)
                if supervisor.state == .conflict {
                    Text("检测到已有桌宠。未抢占 USB，也没有停止旧版；请先查看迁移说明。")
                        .foregroundStyle(.orange)
                }
            }
            Section("按需设置，可跳过") {
                if supervisor.state == .conflict { Button("先检查旧版迁移") { select("旧版迁移") } }
                Button("1 · 检查屏幕与亮度") { select("屏幕") }
                Button("2 · 选择或导入桌宠") { select("桌宠") }
                Button("3 · 设置天气城市") { select("天气") }
                Button("4 · 配置 DSH / Codex 接入") { select("Agent 接入") }
                Button("5 · 检查登录项与外观") { select("通用") }
                Text("Agent 接入需要宿主自己的安装与信任流程；尚未收到真实事件不等于离线，也不能标为验证通过。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("隐私与联网") {
                Text("任务事件仅在本机 Unix socket 传递；不发送 prompt、工具参数或模型输出。天气默认联网查询公网城市与天气，可关闭；Petdex 只在你读取目录或下载时联网。")
                Text("登录时打开默认不登记；宿主配置、旧服务迁移与登录项均由你明确发起，不会在首次启动自动写入。")
            }.font(.caption).foregroundStyle(.secondary)
            Section {
                Button("完成引导") { finished = true; select("概览") }
                Button("稍后配置") { finished = true; select("概览") }
                Text("这两个按钮只结束引导，不代表屏幕或宿主已完成真实验收。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

struct DiagnosticsView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @State private var exportMessage = ""
    private var home: URL { FileManager.default.homeDirectoryForCurrentUser }
    var body: some View {
        Group {
            Section("运行诊断") {
                LabeledContent("核心", value: supervisor.stateText)
                LabeledContent("屏幕", value: supervisor.screenText)
                LabeledContent("配置", value: supervisor.configurationStateText)
                LabeledContent("应用位置", value: Bundle.main.bundleURL.path)
                LabeledContent("版本", value: "0.2.0 · 原生开发版")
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
                Text("导出仅含版本、运行状态、revision 与事件类型；不含任务标题、会话 ID、用户路径、天气城市 / 坐标或原始日志。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("旧版服务与安装") {
                Text("新应用应固定安装到 /Applications/Turing 桌宠.app；升级前先正常退出，再整体替换应用。配置与素材保存在用户数据目录，不在应用包内。")
                Text("旧 com.turing-desk-pet.daemon 不会自动停用。请在旧版迁移页面明确确认，随后做真实 USB 验收；不要同时启动两个屏幕写者，不要删除其他 LaunchAgent。")
                Text("开发包使用本机临时签名，尚未公证，不是公开发行包。")
            }.font(.caption).foregroundStyle(.secondary)
            Section("许可与归属") {
                Button("查看随包依赖许可") {
                    NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/notices")])
                }
                Text("Petdex 美术版权归各作者；本地素材许可不代表可再分发。随包提供 Python、Pillow、numpy、PyUSB、PyInstaller 与 libusb 的许可文本；正式发行仍须核实 LGPL 对应源码 / 替换权利、签名公证与天气服务条款。")
                Text("天气数据来自 Open-Meteo，公网城市查询来自 ipip.net。")
            }.font(.caption).foregroundStyle(.secondary)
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
                    weatherEnabled: supervisor.configuration.desired.weatherEnabled, coreState: supervisor.stateText, appVersion: "0.2.0")
                let encoder = JSONEncoder()
                encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
                encoder.dateEncodingStrategy = .iso8601
                try encoder.encode(report).write(to: url, options: .atomic)
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
                exportMessage = "已保存脱敏诊断。"
            } catch { exportMessage = "诊断保存失败，请检查目标权限。" }
        }
    }
}

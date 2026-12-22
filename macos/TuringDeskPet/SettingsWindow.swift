import AppKit
import SwiftUI
import UniformTypeIdentifiers

enum SettingsPage: String, CaseIterable, Identifiable {
    case welcome = "开始使用", overview = "概览", screen = "屏幕", pet = "桌宠", weather = "天气"
    case agents = "Agent 接入", general = "通用", migration = "旧版迁移", diagnostics = "诊断与关于"
    var id: String { rawValue }
    var shortcut: String { "⌘\(Self.allCases.firstIndex(of: self)! + 1)" }
    var symbol: String {
        switch self {
        case .welcome: return "sparkles"
        case .agents: return "point.3.connected.trianglepath.dotted"
        case .general: return "gearshape"
        case .migration: return "arrow.triangle.2.circlepath"
        case .diagnostics: return "stethoscope"
        case .overview: return "info.circle"
        case .screen: return "display"
        case .pet: return "square.grid.2x2"
        case .weather: return "cloud.sun"
        }
    }
}

@MainActor
private final class SettingsSelection: ObservableObject {
    @Published var page: SettingsPage?
    init(page: SettingsPage) { self.page = page }
}

@MainActor
private final class SettingsWindow: NSWindow {
    var selectPage: ((SettingsPage) -> Void)?

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if event.type == .keyDown, event.modifierFlags.intersection([.command, .shift, .control, .option]) == .command,
           let character = event.charactersIgnoringModifiers, character.count == 1,
           let number = Int(character), (1...SettingsPage.allCases.count).contains(number), let selectPage {
            selectPage(SettingsPage.allCases[number - 1])
            return true
        }
        return super.performKeyEquivalent(with: event)
    }

    override func close() {
        makeFirstResponder(nil)
        super.close()
    }
}

@MainActor
final class SettingsWindowController: NSWindowController {
    private let selection: SettingsSelection

    init(supervisor: CoreSupervisor) {
        let firstLaunch = supervisor.previewDirectory == nil && !UserDefaults.standard.bool(forKey: "onboardingFinished")
        let selection = SettingsSelection(page: firstLaunch ? .welcome : .overview)
        self.selection = selection
        let window = SettingsWindow(contentRect: NSRect(x: 0, y: 0, width: 860, height: 620),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Turing 桌宠 · 详细配置"
        window.minSize = NSSize(width: 680, height: 480)
        window.isReleasedWhenClosed = false
        window.selectPage = { selection.page = $0 }
        window.contentView = NSHostingView(rootView: SettingsRootView(supervisor: supervisor, selection: selection))
        window.center()
        super.init(window: window)
    }

    required init?(coder: NSCoder) { nil }

    func open() {
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}

private struct SettingsRootView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @ObservedObject private var store: ConfigurationStore
    @ObservedObject var selection: SettingsSelection
    @State private var brightness: Double
    @State private var editingBrightness = false
    @AppStorage("appearance") private var appearance = "system"

    init(supervisor: CoreSupervisor, selection: SettingsSelection) {
        self.supervisor = supervisor
        self.selection = selection
        store = supervisor.configuration
        _brightness = State(initialValue: Double(supervisor.configuration.desired.brightness))
    }

    var body: some View {
        NavigationSplitView {
            List(SettingsPage.allCases, selection: $selection.page) { item in
                Label(item.rawValue, systemImage: item.symbol).tag(item)
                    .help("\(item.rawValue) · \(item.shortcut)")
            }
            .accessibilityLabel("配置页面导航")
            .help("使用上下方向键选择页面，或按 ⌘1 至 ⌘9 切换")
            .navigationSplitViewColumnWidth(min: 150, ideal: 170)
        } detail: {
            Form {
                if !store.issue.isEmpty {
                    Section { Text(store.issue).foregroundStyle(.red) }
                }
                switch selection.page ?? .overview {
                case .welcome: OnboardingView(supervisor: supervisor) { name in selection.page = SettingsPage(rawValue: name) }
                case .agents: AgentSettingsView(supervisor: supervisor)
                case .general: GeneralSettingsView { selection.page = .welcome }
                case .migration: MigrationSettingsView(supervisor: supervisor)
                case .diagnostics: DiagnosticsView(supervisor: supervisor)
                case .overview: overview
                case .screen: screen
                case .pet: PetSettingsView(supervisor: supervisor)
                case .weather: WeatherSettingsView(supervisor: supervisor)
                }
                Section("配置状态") {
                    Text(supervisor.configurationStateText)
                    if supervisor.snapshot?.activeRevision != store.desired.revision {
                        Button("重试应用已保存配置") { supervisor.retryConfiguration() }
                            .disabled(supervisor.state != .running || supervisor.applyingConfiguration || store.blocked)
                    }
                }
            }
            .formStyle(.grouped)
            .navigationTitle((selection.page ?? .overview).rawValue)
        }
        .preferredColorScheme(appearance == "light" ? .light : appearance == "dark" ? .dark : nil)
        .onChange(of: store.desired.brightness) { _, value in
            if !editingBrightness { brightness = Double(supervisor.pendingBrightness ?? value) }
        }
    }

    private func binding<Value>(_ keyPath: WritableKeyPath<AppConfiguration, Value>) -> Binding<Value> {
        Binding(get: { store.desired[keyPath: keyPath] }, set: { value in
            supervisor.updateConfiguration { $0[keyPath: keyPath] = value }
        })
    }

    private var controlsDisabled: Bool {
        store.blocked || supervisor.applyingConfiguration || supervisor.state != .running
    }

    private var overview: some View {
        Group {
            Section("运行状态") {
                LabeledContent("核心", value: supervisor.stateText)
                LabeledContent("屏幕", value: supervisor.screenText)
                LabeledContent("当前场景", value: sceneName(supervisor.snapshot?.scene.kind ?? "unknown"))
                Button(supervisor.snapshot?.paused == true ? "恢复副屏显示" : "暂停副屏显示") {
                    supervisor.perform(supervisor.snapshot?.paused == true ? "resume" : "pause")
                }.disabled(supervisor.state != .running)
                if !supervisor.detail.isEmpty { Text(supervisor.detail).foregroundStyle(.secondary) }
                if supervisor.state == .failed && store.desired.petPath != nil && !store.blocked {
                    Button("恢复内置橘猫配置并重启") { supervisor.restoreBuiltinConfiguration() }
                    Text("仅清除已选素材路径；原始素材与文件保留。适用于素材被移走导致的启动失败。")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Section("本次运行的 Agent 事件") {
                ForEach(["dsh", "codex"], id: \.self) { source in
                    if let event = supervisor.snapshot?.sources[source] {
                        LabeledContent(source == "dsh" ? "DSH" : "Codex") {
                            VStack(alignment: .trailing) {
                                Text(event.event)
                                Text(Date(timeIntervalSince1970: event.receivedAt), style: .time)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } else {
                        LabeledContent(source == "dsh" ? "DSH" : "Codex", value: "本次运行尚未收到事件")
                    }
                }
                Text("没有事件不代表宿主离线；接入配置与人工验证请在 Agent 接入页面分别检查。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var screen: some View {
        Group {
            Section("显示") {
                LabeledContent("亮度", value: "\(Int(brightness))%")
                Slider(value: $brightness, in: 0...100, step: 1) { editing in
                    editingBrightness = editing
                    if !editing { supervisor.updateBrightness(Int(brightness)) }
                }.accessibilityLabel("屏幕亮度").accessibilityValue("\(Int(brightness))%")
                    .disabled(store.blocked || supervisor.state != .running)
                Group {
                    Toggle("主屏休眠时关闭副屏", isOn: binding(\.followSleep))
                    Text("锁屏始终关闭副屏。关闭此开关不会阻止 Mac 休眠，也不会解除手动暂停。")
                        .font(.caption).foregroundStyle(.secondary)
                    Toggle("桌宠动画（最多每秒一帧）", isOn: binding(\.animation))
                    Toggle("在副屏显示任务标题", isOn: binding(\.showTitles))
                }.disabled(controlsDisabled)
            }
            Section("提醒时长") {
                Stepper("完成提醒：\(store.desired.doneSeconds) 秒", value: binding(\.doneSeconds), in: 5...120)
                Stepper("失败提醒：\(store.desired.failedSeconds) 秒", value: binding(\.failedSeconds), in: 5...120)
                Text("等待处理的提醒不会自动过期。")
                    .font(.caption).foregroundStyle(.secondary)
            }.disabled(controlsDisabled)
            Section {
                Button("重新连接副屏") { supervisor.perform("reconnect") }
                    .disabled(supervisor.state != .running)
            }
        }
    }

    private func sceneName(_ kind: String) -> String {
        ["idle": "空闲", "working": "工作中", "waiting": "等你处理", "done": "已完成", "failed": "失败"][kind] ?? "未知"
    }
}

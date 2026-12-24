import AppKit
import SwiftUI
import UniformTypeIdentifiers

enum AppInfo {
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "未知"
    }
}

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
    private let preview: Bool

    init(supervisor: CoreSupervisor, checkForUpdates: (() -> Void)? = nil) {
        preview = supervisor.previewDirectory != nil
        let firstLaunch = !preview && !UserDefaults.standard.bool(forKey: "onboardingFinished")
        let selection = SettingsSelection(page: firstLaunch ? .welcome : .overview)
        self.selection = selection
        let window = SettingsWindow(contentRect: NSRect(x: 0, y: 0, width: 860, height: 620),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Turing 桌宠设置"
        window.minSize = NSSize(width: 680, height: 480)
        window.isReleasedWhenClosed = false
        window.selectPage = { selection.page = $0 }
        window.contentView = NSHostingView(rootView: SettingsRootView(
            supervisor: supervisor, selection: selection, checkForUpdates: checkForUpdates))
        window.center()
        super.init(window: window)
    }

    required init?(coder: NSCoder) { nil }

    func open() {
        if !preview { UserDefaults.standard.set(true, forKey: "onboardingFinished") }
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}

private struct SettingsRootView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @ObservedObject private var store: ConfigurationStore
    @ObservedObject var selection: SettingsSelection
    let checkForUpdates: (() -> Void)?
    @State private var brightness: Double
    @State private var editingBrightness = false
    @AppStorage("appearance") private var appearance = "system"

    init(supervisor: CoreSupervisor, selection: SettingsSelection, checkForUpdates: (() -> Void)?) {
        self.supervisor = supervisor
        self.selection = selection
        self.checkForUpdates = checkForUpdates
        store = supervisor.configuration
        _brightness = State(initialValue: Double(supervisor.configuration.desired.brightness))
    }

    var body: some View {
        NavigationSplitView {
            List(SettingsPage.allCases, selection: $selection.page) { item in
                Label(item.rawValue, systemImage: item.symbol).tag(item)
            }
            .accessibilityLabel("配置页面导航")
            .navigationSplitViewColumnWidth(min: 150, ideal: 170)
        } detail: {
            Form {
                if !store.issue.isEmpty {
                    Section {
                        Label(store.issue, systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.red)
                    }
                }
                switch selection.page ?? .overview {
                case .welcome: OnboardingView(supervisor: supervisor) { name in selection.page = SettingsPage(rawValue: name) }
                case .agents: AgentSettingsView(supervisor: supervisor)
                case .general: GeneralSettingsView { selection.page = .welcome }
                case .migration: MigrationSettingsView(supervisor: supervisor)
                case .diagnostics: DiagnosticsView(supervisor: supervisor, checkForUpdates: checkForUpdates)
                case .overview: overview
                case .screen: screen
                case .pet: PetSettingsView(supervisor: supervisor)
                case .weather: WeatherSettingsView(supervisor: supervisor)
                }
            }
            .formStyle(.grouped)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if let snapshot = supervisor.snapshot, snapshot.activeRevision != store.desired.revision, !store.blocked {
                    HStack {
                        Label("配置尚未生效", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        Spacer()
                        Button("重试") { supervisor.retryConfiguration() }
                            .disabled(supervisor.state != .running || supervisor.applyingConfiguration)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .background(.bar)
                }
            }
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
                if !supervisor.detail.isEmpty {
                    Text(supervisor.detail).foregroundStyle(.secondary)
                }
                if supervisor.state == .failed && store.desired.petPath != nil && !store.blocked {
                    Button("恢复内置橘猫") { supervisor.restoreBuiltinConfiguration() }
                }
                Button(supervisor.snapshot?.paused == true ? "恢复副屏显示" : "暂停副屏显示") {
                    supervisor.perform(supervisor.snapshot?.paused == true ? "resume" : "pause")
                }.disabled(supervisor.state != .running)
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
                    Toggle("桌宠动画", isOn: binding(\.animation))
                    Toggle("显示任务标题", isOn: binding(\.showTitles))
                }.disabled(controlsDisabled)
            }
            Section("提醒") {
                Stepper("完成提醒：\(store.desired.doneSeconds) 秒", value: binding(\.doneSeconds), in: 5...120)
                Stepper("失败提醒：\(store.desired.failedSeconds) 秒", value: binding(\.failedSeconds), in: 5...120)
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

import AppKit
import CryptoKit
import Darwin
import SwiftUI

@MainActor
struct DSHPluginPackage {
    let source: URL
    let directory: URL

    func prepare() throws -> URL {
        let sourceValues = try source.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard sourceValues.isDirectory == true, sourceValues.isSymbolicLink != true,
              let canonical = Darwin.realpath(source.path, nil) else { throw HookInstaller.Failure.invalid }
        defer { free(canonical) }
        let source = URL(fileURLWithPath: String(cString: canonical), isDirectory: true)
        var enumerationFailed = false
        guard let enumerator = FileManager.default.enumerator(at: source,
            includingPropertiesForKeys: [.isRegularFileKey, .isDirectoryKey, .isSymbolicLinkKey],
            errorHandler: { _, _ in enumerationFailed = true; return false }) else {
            throw HookInstaller.Failure.unavailable
        }
        var files: [(String, Data)] = []
        var total = 0
        var entries = 0
        for case let url as URL in enumerator {
            entries += 1
            guard entries <= 128, url.path.hasPrefix(source.path + "/") else { throw HookInstaller.Failure.invalid }
            let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isDirectoryKey, .isSymbolicLinkKey])
            guard values.isSymbolicLink != true else { throw HookInstaller.Failure.invalid }
            if values.isDirectory == true { continue }
            guard values.isRegularFile == true, files.count < 32,
                  let data = try HookInstaller.read(url, limit: 256 * 1024) else { throw HookInstaller.Failure.invalid }
            total += data.count
            guard total <= 1024 * 1024 else { throw HookInstaller.Failure.invalid }
            let name = String(url.path.dropFirst(source.path.count + 1))
            guard !name.isEmpty, !name.split(separator: "/").contains("..") else { throw HookInstaller.Failure.invalid }
            files.append((name, data))
        }
        guard !enumerationFailed, files.contains(where: { $0.0 == "index.js" }), files.contains(where: { $0.0 == "package.json" }) else {
            throw HookInstaller.Failure.invalid
        }
        files.sort { $0.0 < $1.0 }
        var digest = SHA256()
        for (name, data) in files { digest.update(data: Data(name.utf8) + Data([0]) + data) }
        let name = digest.finalize().map { String(format: "%02x", $0) }.joined()
        let destination = directory.appendingPathComponent(name, isDirectory: true)
        if FileManager.default.fileExists(atPath: destination.path) {
            let values = try destination.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            guard values.isDirectory == true, values.isSymbolicLink != true else { throw HookInstaller.Failure.invalid }
            for (path, data) in files {
                guard try HookInstaller.read(destination.appendingPathComponent(path), limit: 256 * 1024) == data else {
                    throw HookInstaller.Failure.changed
                }
            }
            return destination
        }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let stage = directory.appendingPathComponent(".prepare-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: stage, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: stage) }
        for (path, data) in files {
            try HookInstaller.atomicWrite(data, to: stage.appendingPathComponent(path), expected: nil, limit: 256 * 1024)
        }
        try FileManager.default.moveItem(at: stage, to: destination)
        return destination
    }
}

struct AgentSettingsView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @AppStorage("codexHome") private var customHome = ""
    @State private var configurationStatus = "尚未检测"
    @State private var detection = "尚未检测"
    @State private var message = ""
    @State private var confirmation: Bool?
    @State private var pluginURL: URL?
    @State private var legacyCommand: String?
    @State private var replaceLegacy = false

    private var home: URL {
        customHome.isEmpty ? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".codex", isDirectory: true)
            : URL(fileURLWithPath: customHome, isDirectory: true)
    }
    private var hook: HookInstaller {
        HookInstaller(home: home, directory: supervisor.configuration.directory.appendingPathComponent("integrations"),
                      executable: Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/hook/pet-hook"))
    }
    private var installed: Bool { Bundle.main.bundleURL.path == "/Applications/Turing 桌宠.app" }
    private let codexSteps = "在 Codex 桌面设置 → Hooks，或交互式 CLI 输入 /hooks，审核本应用的六类 hooks；必要时重载。然后自行发起一轮真实任务，再检查本次运行事件。不要修改 config.toml 的 notify。"

    var body: some View {
        Group {
            Section("宿主检测") {
                Text(detection).foregroundStyle(.secondary)
                Button("重新检测") { refresh() }
                Text("只检查已运行应用、系统与用户应用目录，以及常见 Codex CLI 路径；其他 CLI 环境未知。没有近期事件不能判断宿主离线。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Codex 接入") {
                LabeledContent("目标 CODEX_HOME", value: home.path)
                HStack {
                    Button("选择自定义目录…") { chooseHome() }
                    Button("使用默认目录") { customHome = ""; refresh() }.disabled(customHome.isEmpty)
                }
                Text(configurationStatus).foregroundStyle(.secondary)
                if let legacyCommand {
                    Toggle("配置时替换下方精确匹配的旧版命令", isOn: $replaceLegacy)
                    Text(legacyCommand).font(.caption).textSelection(.enabled)
                    Text("由已校验的旧 plist 或迁移备份推导，只替换完整命令与字段都匹配的六类条目；不会按路径子串删除。默认不替换。")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Button("配置 / 修复 Codex hooks…") { confirmation = true }.disabled(!installed)
                Button("移除本应用的 Codex hooks…", role: .destructive) { confirmation = false }.disabled(!installed)
                if !installed { Text("请先安装到 /Applications/Turing 桌宠.app；开发副本不能写入长期 hook 路径。") }
                Text("将写入 UserPromptSubmit、PermissionRequest、PostToolUse、Stop、Interrupt、SessionEnd。保留其他 hooks 与顶层字段；原文件先备份，异常格式或并发修改拒绝覆盖。只移除有本应用记录且精确匹配的条目，旧脚本条目不自动认领。")
                    .font(.caption).foregroundStyle(.secondary)
                Text(codexSteps).font(.caption)
                Button("复制审核与验证步骤") { copy(codexSteps) }
            }
            .alert(confirmation == true ? "写入 Codex hooks？" : "移除本应用的 hooks？",
                   isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } })) {
                Button("取消", role: .cancel) { confirmation = nil }
                Button(confirmation == true ? "写入配置" : "移除条目", role: confirmation == true ? nil : .destructive) {
                    guard let install = confirmation else { return }
                    confirmation = nil
                    do {
                        try hook.update(install: install, replacingLegacyCommand: replaceLegacy ? legacyCommand : nil)
                        message = install ? "配置操作完成；请在 Codex 审核并做真实回合验证。" : "已移除记录中的精确匹配条目；其他配置保留。"
                    } catch HookInstaller.Failure.notInstalled { message = "未安装到固定位置，未修改配置。" }
                    catch { message = "配置操作未完成；请检查格式、权限或并发修改，原备份与其他条目保留。" }
                    refresh()
                }
            } message: {
                Text("目标：\(home.path)/hooks.json。\(confirmation == true ? "会备份原文件并合并六类条目；之后仍须宿主审核。" : "只删除本应用记录中的精确条目，不恢复整份旧备份，不动 notify。")\(confirmation == true && replaceLegacy ? " 已选择替换上方完整匹配的旧版命令；其他旧条目保留。" : "")")
            }
            Section("DSH 接入") {
                Button("准备插件并引导安装") {
                    do {
                        pluginURL = try DSHPluginPackage(source: Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/dsh-plugin"),
                            directory: supervisor.configuration.directory.appendingPathComponent("integrations/dsh")).prepare()
                        message = "已准备稳定的本地插件目录；尚未安装到 DSH。"
                    } catch { message = "插件准备失败；未修改 DSH。" }
                }
                if let pluginURL {
                    Text(pluginURL.path).font(.caption).textSelection(.enabled)
                    HStack {
                        Button("在 Finder 显示插件") { NSWorkspace.shared.activateFileViewerSelecting([pluginURL]) }
                        Button("复制插件路径") { copy(pluginURL.path) }
                    }
                }
                Text("在 DSH 的官方插件管理器中使用目录安装入口，选择准备好的插件目录，按宿主提示安装 / 重载；随后自行发起真实任务、审批和提问。卸载也在官方插件管理器完成。")
                Text("未核实独立 App 可调用的官方安装接口，因此这里不声称自动安装；不写 DSH profile、不改安装目录、不绕过认证。旧版已工作的 v1 插件可继续发送事件。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("本次运行证据 · 非完整宿主验收") {
                ForEach(["dsh", "codex"], id: \.self) { source in
                    if let event = supervisor.snapshot?.sources[source] {
                        LabeledContent(source == "dsh" ? "DSH" : "Codex") {
                            VStack(alignment: .trailing) {
                                Text(event.event)
                                Text(Date(timeIntervalSince1970: event.receivedAt), style: .time)
                            }
                        }
                    } else {
                        LabeledContent(source == "dsh" ? "DSH" : "Codex", value: "本次核心尚未收到事件")
                    }
                }
                Text("收到事件只证明传输链路；审批 / 提问不干扰、结束 / 失败以及 CLI / 桌面行为仍须分别真实验证。")
                    .font(.caption).foregroundStyle(.secondary)
                if !message.isEmpty { Text(message).foregroundStyle(.secondary) }
            }
        }.onAppear { refresh() }
    }

    private func refresh() {
        configurationStatus = hook.status()
        let migration = LegacyMigration(directory: supervisor.configuration.directory.appendingPathComponent("migration"))
        legacyCommand = migration.legacyHookCommand()
        if legacyCommand == nil { replaceLegacy = false }
        let hosts = ["codex": "Codex", "dsh": "DSH（DeepSeek Harness）", "deepseek harness": "DSH（DeepSeek Harness）"]
        let running = NSWorkspace.shared.runningApplications.compactMap { app in
            if app.bundleIdentifier == "com.deepseek.dsh" { return hosts["dsh"] }
            return app.localizedName.flatMap { hosts[$0.lowercased()] }
        }
        let directories = [URL(fileURLWithPath: "/Applications", isDirectory: true),
                           FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications", isDirectory: true)]
        let found = directories.flatMap { (try? FileManager.default.contentsOfDirectory(at: $0, includingPropertiesForKeys: nil)) ?? [] }
            .filter { $0.pathExtension.lowercased() == "app" }
            .compactMap { hosts[$0.deletingPathExtension().lastPathComponent.lowercased()] }
        let cli = ["/opt/homebrew/bin/codex", "/usr/local/bin/codex",
                   FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/codex").path]
            .contains { FileManager.default.isExecutableFile(atPath: $0) }
        let names = Array(Set(found + running)).sorted()
        detection = (names.isEmpty ? "未在检测范围发现 DSH / Codex 应用" : "发现：" + names.joined(separator: "、"))
            + (cli ? "；发现常见路径 Codex CLI" : "；常见路径未发现 Codex CLI")
    }
    private func chooseHome() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = "选择 CODEX_HOME"
        panel.begin { response in
            if response == .OK, let url = panel.url { customHome = url.path; refresh() }
        }
    }
    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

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
    @State private var configurationStatus = "检测中"
    @State private var detection = "检测中"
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

    var body: some View {
        Group {
            Section("宿主检测") {
                LabeledContent("已发现", value: detection)
                Button("重新检测") { refresh() }
            }
            Section("Codex") {
                LabeledContent("配置目录") {
                    Text(home.path).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                }
                HStack {
                    Button("选择目录…") { chooseHome() }
                    Button("恢复默认") { customHome = ""; refresh() }.disabled(customHome.isEmpty)
                }
                LabeledContent("状态", value: configurationStatus)
                if legacyCommand != nil {
                    Toggle("同时替换旧版命令", isOn: $replaceLegacy)
                }
                HStack {
                    Button("安装 / 修复 hooks…") { confirmation = true }.disabled(!installed)
                    Button("移除 hooks…", role: .destructive) { confirmation = false }.disabled(!installed)
                }
                if !installed { Text("需安装到“应用程序”文件夹").foregroundStyle(.secondary) }
            }
            Section("DSH") {
                Button("准备插件目录") {
                    do {
                        pluginURL = try DSHPluginPackage(source: Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/dsh-plugin"),
                            directory: supervisor.configuration.directory.appendingPathComponent("integrations/dsh")).prepare()
                        message = "插件目录已准备好。"
                    } catch {
                        message = "插件目录准备失败。"
                        pluginURL = nil
                    }
                }
                if let pluginURL {
                    Text(pluginURL.path).font(.caption).textSelection(.enabled)
                    HStack {
                        Button("在 Finder 中显示") { NSWorkspace.shared.activateFileViewerSelecting([pluginURL]) }
                        Button("复制路径") { copy(pluginURL.path) }
                    }
                    Text("通过 DSH 插件管理器安装此目录。").foregroundStyle(.secondary)
                }
            }
            if !message.isEmpty {
                Section { Text(message).foregroundStyle(.secondary) }
            }
        }
        .onAppear { refresh() }
        .alert(confirmation == true ? "安装 Codex hooks？" : "移除 Codex hooks？",
               isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } })) {
            Button("取消", role: .cancel) { confirmation = nil }
            Button(confirmation == true ? "安装" : "移除", role: confirmation == true ? nil : .destructive) {
                guard let install = confirmation else { return }
                confirmation = nil
                do {
                    try hook.update(install: install, replacingLegacyCommand: replaceLegacy ? legacyCommand : nil)
                    message = install ? "hooks 已安装，请在 Codex 中审核。" : "hooks 已移除。"
                } catch HookInstaller.Failure.notInstalled {
                    message = "未修改配置"
                } catch {
                    message = "操作未完成，原配置未修改。"
                }
                refresh()
            }
        }
    }

    private func refresh() {
        configurationStatus = hook.status()
        let migration = LegacyMigration(directory: supervisor.configuration.directory.appendingPathComponent("migration"))
        legacyCommand = migration.legacyHookCommand()
        if legacyCommand == nil { replaceLegacy = false }
        let hosts = ["codex": "Codex", "dsh": "DSH", "deepseek harness": "DSH"]
        let running = NSWorkspace.shared.runningApplications.compactMap { app -> String? in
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
        var observed = Set(found + running)
        if cli { observed.insert("Codex CLI") }
        detection = observed.isEmpty ? "未发现" : observed.sorted().joined(separator: "、")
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

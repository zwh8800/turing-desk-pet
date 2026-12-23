import AppKit
import SwiftUI

struct MigrationSettingsView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @StateObject private var migration: LegacyMigration
    @State private var importSettings = true
    @State private var confirmation: Bool?
    @State private var busy = false
    @State private var message = ""
    @State private var failed = false

    init(supervisor: CoreSupervisor) {
        self.supervisor = supervisor
        _migration = StateObject(wrappedValue: LegacyMigration(directory: supervisor.configuration.directory.appendingPathComponent("migration")))
    }
    private var permitted: Bool {
        Bundle.main.bundleURL.path == "/Applications/Turing 桌宠.app" && supervisor.previewDirectory == nil && !supervisor.configuration.blocked
    }

    private static var logURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/turing-desk-pet", isDirectory: true)
            .appendingPathComponent("migration.log")
    }

    /// 只记录迁移步骤和错误类型，供排查失败使用；不记录素材内容或宿主事件。
    private static func trace(_ text: String) {
        let url = logURL
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        if !FileManager.default.fileExists(atPath: url.path) {
            FileManager.default.createFile(atPath: url.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        guard let handle = try? FileHandle(forWritingTo: url) else { return }
        defer { try? handle.close() }
        _ = try? handle.seekToEnd()
        let stamp = ISO8601DateFormatter().string(from: Date())
        try? handle.write(contentsOf: Data("[\(stamp)] \(text)\n".utf8))
    }

    var body: some View {
        Group {
            Section("旧版服务检测") {
                LabeledContent("状态", value: migration.status)
                LabeledContent("服务", value: LegacyMigration.label)
                LabeledContent("配置文件", value: migration.plist.path)
                if let plan = migration.plan {
                    LabeledContent("旧程序", value: plan.executable.path)
                    LabeledContent("亮度", value: "\(plan.brightness)%")
                    LabeledContent("旧素材", value: plan.pet?.path ?? "内置橘猫")
                }
                Button("重新检测") { migration.refresh() }.disabled(busy)
            }
            Section("迁移到新版") {
                Toggle("导入旧版亮度和素材", isOn: $importSettings).disabled(busy)
                Button("迁移到新版…") { confirmation = true }
                    .disabled(!permitted || busy || migration.plan == nil)
                if busy { ProgressView("正在处理…") }
                if !message.isEmpty { Text(message).foregroundStyle(.secondary) }
                if failed { Button("查看迁移日志") { NSWorkspace.shared.activateFileViewerSelecting([Self.logURL]) } }
                if !permitted { Text("需从“应用程序”文件夹运行。").font(.caption).foregroundStyle(.secondary) }
            }
            Section("恢复") {
                Button("恢复旧版服务…") { confirmation = false }
                    .disabled(!permitted || busy || !migration.hasBackup)
                Button("查看迁移备份") {
                    NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: migration.directory.path)
                }
            }
        }
        .alert(confirmation == true ? "迁移到新版？" : "恢复旧版服务？",
               isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } })) {
            Button("取消", role: .cancel) { confirmation = nil }
            Button(confirmation == true ? "迁移" : "恢复", role: confirmation == true ? nil : .destructive) {
                guard let migrate = confirmation else { return }
                confirmation = nil
                busy = true
                failed = false
                message = ""
                Task { @MainActor in
                    defer { busy = false; migration.refresh() }
                    do {
                        if migrate {
                            try await performMigration()
                            message = "迁移完成。"
                        } else {
                            try await supervisor.stopForMigration()
                            try await migration.restore()
                            message = "已恢复旧版服务。"
                        }
                    } catch {
                        failed = true
                        if migrate {
                            message = "迁移失败，详情见迁移日志。"
                        } else {
                            Self.trace("恢复失败：\(String(describing: error).prefix(200))")
                            message = "恢复失败，详情见迁移日志。"
                        }
                    }
                }
            }
        }
        .onAppear { migration.refresh() }
    }

    private func performMigration() async throws {
        var stage = "检查迁移条件"
        guard permitted, let plan = migration.plan else { throw HookInstaller.Failure.invalid }
        let directory = LegacyMigration.previewDirectory()
        let preview = CoreSupervisor(arguments: ["migration-preflight", "--preview-output", directory.path])
        stage = "启动离线预览核心"
        Self.trace("开始迁移；导入亮度与素材=\(importSettings)")
        preview.start()
        do {
            try await preview.waitUntilRunning()
            Self.trace("离线核心已就绪")
            stage = "校验新配置"
            var desired = supervisor.configuration.desired
            if importSettings {
                desired.brightness = plan.brightness
                if let pet = plan.pet {
                    let installed = try await supervisor.library.importLocal(pet) { try await preview.validatePet($0) }
                    desired.petPath = installed.path
                } else { desired.petPath = nil }
            }
            _ = try await preview.request("validate_config", fields: ["config": desired.wire])
            stage = "关闭离线预览核心"
            await withCheckedContinuation { continuation in preview.terminate { continuation.resume() } }
            Self.trace("离线核心已关闭")
            try? FileManager.default.removeItem(at: directory)
            stage = "保存新版配置"
            if desired != supervisor.configuration.desired {
                desired.revision += 1
                try supervisor.configuration.save(desired)
            }
            stage = "停止新核心"
            try await supervisor.stopForMigration()
            stage = "备份并停用旧服务"
            try await migration.disable(plan)
            Self.trace("旧服务已停用")
            stage = "启动新核心"
            supervisor.restart()
            try await supervisor.waitUntilRunning()
            Self.trace("迁移完成")
        } catch {
            Self.trace("失败于「\(stage)」：\(String(describing: error).prefix(200))；核心状态=\(preview.state) 屏幕=\(preview.screenText) 说明=\(preview.detail.prefix(200))")
            let coreLog = directory.appendingPathComponent("native-core.log")
            if let data = try? Data(contentsOf: coreLog), !data.isEmpty {
                let text = String(decoding: data.suffix(4096), as: UTF8.self).replacingOccurrences(of: "\n", with: " ⏎ ")
                Self.trace("核心日志尾部：\(text)")
            } else {
                Self.trace("核心日志：不存在或为空")
            }
            await withCheckedContinuation { continuation in preview.terminate { continuation.resume() } }
            try? FileManager.default.removeItem(at: directory)
            throw error
        }
    }
}

import AppKit
import SwiftUI

struct MigrationSettingsView: View {
    @ObservedObject var supervisor: CoreSupervisor
    @StateObject private var migration: LegacyMigration
    @State private var importSettings = true
    @State private var confirmation: Bool?
    @State private var busy = false
    @State private var message = ""
    @State private var failureStage = ""

    init(supervisor: CoreSupervisor) {
        self.supervisor = supervisor
        _migration = StateObject(wrappedValue: LegacyMigration(directory: supervisor.configuration.directory.appendingPathComponent("migration")))
    }
    private var permitted: Bool {
        Bundle.main.bundleURL.path == "/Applications/Turing 桌宠.app" && supervisor.previewDirectory == nil && !supervisor.configuration.blocked
    }

    /// 只记录迁移步骤和错误类型，供排查失败使用；不记录素材内容或宿主事件。
    private static func trace(_ text: String) {
        let directory = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/turing-desk-pet", isDirectory: true)
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let url = directory.appendingPathComponent("migration.log")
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
                Text(migration.status)
                LabeledContent("仅操作 Label", value: LegacyMigration.label)
                LabeledContent("定义位置", value: migration.plist.path)
                if let plan = migration.plan {
                    LabeledContent("旧程序", value: plan.executable.path)
                    LabeledContent("可导入亮度", value: "\(plan.brightness)%")
                    LabeledContent("旧素材", value: plan.pet?.path ?? "内置橘猫")
                }
                Button("重新检测") { migration.refresh() }.disabled(busy)
            }
            Section("确认后才切换") {
                Toggle("导入旧版亮度与素材（其他新版设置保留）", isOn: $importSettings).disabled(busy)
                Button("验证新核心、备份并迁移…") { confirmation = true }
                    .disabled(!permitted || busy || migration.plan == nil)
                if busy { ProgressView("正在处理，请勿退出应用…") }
                if !message.isEmpty { Text(message).foregroundStyle(.secondary) }
                if !permitted { Text("请先正式安装应用；开发 / 离线预览副本或损坏配置不能操作旧服务。") }
                Text("先用包内核心在独立离线目录校验，并把旧素材复制到托管库；全部通过才备份旧 plist、停止这一 Label 并移走其定义，然后启动新核心。取消或校验失败不会停旧服务。旧程序和其他 LaunchAgent 不删除。")
                    .font(.caption).foregroundStyle(.secondary)
                Text("迁移不会改 Codex / DSH，也不会登记登录项；随后分别检查 Agent 接入与通用设置。来源不明的旧 hook 条目保留，避免误删；不要让新旧 hook 同时发送重复事件。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("恢复与卸载") {
                Button("停止新核心并恢复已备份的旧服务…") { confirmation = false }
                    .disabled(!permitted || busy || !migration.hasBackup)
                Text("恢复先停止本应用的子进程，只在旧 plist 未被改动时恢复并加载原定义；不覆盖后来修改的定义。新版配置与托管素材保留，恢复不会自动注销登录项，请在通用设置关闭，避免下次登录再次打开。")
                    .font(.caption).foregroundStyle(.secondary)
                Button("在 Finder 查看迁移备份") {
                    NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: migration.directory.path)
                }
                Text("卸载新版：在 Agent 接入移除本应用 hooks，按 DSH 官方流程卸载插件，在通用设置关闭登录时打开，正常退出关屏，再删除 App。用户素材和日志默认保留。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .alert(confirmation == true ? "切换到原生桌宠？" : "恢复旧版桌宠？",
               isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } })) {
            Button("取消", role: .cancel) { confirmation = nil }
            Button(confirmation == true ? "验证并迁移" : "停止新版并恢复") {
                guard let migrate = confirmation else { return }
                confirmation = nil
                busy = true
                failureStage = ""
                Task { @MainActor in
                    defer { busy = false; migration.refresh() }
                    do {
                        if migrate { try await performMigration() }
                        else {
                            try await supervisor.stopForMigration()
                            try await migration.restore()
                            message = "旧定义已恢复并提交系统加载；请真实检查旧版 USB 与事件链路。新版配置保留。"
                        }
                    } catch {
                        message = "操作未完成\(failureStage.isEmpty ? "" : "（\(failureStage)）")；请检查备份与核心状态。未触碰其他 Label，可按恢复流程处理；不能视为真机验收通过。"
                    }
                }
            }
        } message: {
            Text(confirmation == true
                 ? "将备份并停用 \(LegacyMigration.label)，不操作其他服务。新核心先离线验证；确认后可能保存新版配置。USB 与宿主仍须真实验收。"
                 : "会停止本应用核心并尝试恢复精确备份的旧 Label。不会覆盖后来变更的旧定义，不删除新配置。请随后关闭新版登录项。")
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
            message = "旧服务已备份并停用，新核心已启动；请真实检查 USB、锁屏 / 休眠、退出关屏和宿主事件，再按需登记登录项。"
        } catch {
            failureStage = stage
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

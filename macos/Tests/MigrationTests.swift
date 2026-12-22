import Darwin
import Foundation

@main
struct MigrationTests {
    @MainActor
    static func main() async throws {
        let preview = LegacyMigration.previewDirectory()
        precondition(preview.appendingPathComponent("petd.sock").path.utf8.count < 104,
                     "预览核心的 Unix socket 路径必须短于 sun_path 上限")
        let longBase = URL(fileURLWithPath: "/var/folders/" + String(repeating: "x", count: 80) + "/T")
        precondition(LegacyMigration.previewDirectory(base: longBase).path.hasPrefix("/tmp/tm-"))
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("migration-tests-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: directory) }
        let home = directory.appendingPathComponent("home")
        let working = directory.appendingPathComponent("old")
        let executable = working.appendingPathComponent("launchd/Turing 桌宠.app/Contents/MacOS/TuringDeskPet")
        var document: [String: Any] = ["Label": LegacyMigration.label,
            "ProgramArguments": [executable.path, "--pet", "/tmp/pet.zip", "-b", "25"],
            "WorkingDirectory": working.path, "RunAtLoad": true, "KeepAlive": true]
        let data = try PropertyListSerialization.data(fromPropertyList: document, format: .xml, options: 0)
        let plan = try LegacyMigration.parse(data)
        precondition(plan.pet?.path == "/tmp/pet.zip" && plan.brightness == 25)
        precondition(plan.hookCommand == working.appendingPathComponent(".venv/bin/python").path + " "
            + working.appendingPathComponent("codex-hooks/hook.py").path)
        let quotedWorking = directory.appendingPathComponent("旧 项目'a")
        let quotedDocument = document.merging(["WorkingDirectory": quotedWorking.path,
            "ProgramArguments": [quotedWorking.appendingPathComponent("launchd/Turing 桌宠.app/Contents/MacOS/TuringDeskPet").path]]) { _, new in new }
        let quotedPlan = try LegacyMigration.parse(PropertyListSerialization.data(fromPropertyList: quotedDocument, format: .xml, options: 0))
        precondition(quotedPlan.hookCommand == HookInstaller.quote(quotedWorking.appendingPathComponent(".venv/bin/python").path)
            + " " + HookInstaller.quote(quotedWorking.appendingPathComponent("codex-hooks/hook.py").path))
        let logs = home.appendingPathComponent("Library/Logs/turing-desk-pet")
        let loggedDocument = document.merging(["StandardOutPath": logs.appendingPathComponent("petd.log").path,
            "StandardErrorPath": logs.appendingPathComponent("petd.err.log").path]) { _, new in new }
        _ = try LegacyMigration.parse(PropertyListSerialization.data(fromPropertyList: loggedDocument, format: .xml, options: 0), home: home)
        for invalid: [String: Any] in [
            document.merging(["Label": "com.turing.screen.off"]) { _, new in new },
            document.merging(["ProgramArguments": ["/bin/sh", "-c", "other"]]) { _, new in new },
            document.merging(["EnvironmentVariables": ["ANY": "value"]]) { _, new in new },
            document.merging(["ProgramArguments": [executable.path, "--reset", "yes"]]) { _, new in new },
            document.merging(["ProgramArguments": [executable.path, "-b", "101"]]) { _, new in new },
            document.merging(["RunAtLoad": 1]) { _, new in new },
            document.merging(["KeepAlive": ["SuccessfulExit": false]]) { _, new in new },
            document.merging(["StandardOutPath": "/tmp/unknown.log"]) { _, new in new }
        ] {
            do {
                _ = try LegacyMigration.parse(PropertyListSerialization.data(fromPropertyList: invalid, format: .xml, options: 0))
                preconditionFailure("未知服务或参数通过迁移校验")
            } catch HookInstaller.Failure.invalid {}
        }
        document["ProgramArguments"] = [executable.path]
        let defaultData = try PropertyListSerialization.data(fromPropertyList: document, format: .xml, options: 0)
        let defaults = try LegacyMigration.parse(defaultData)
        precondition(defaults.pet == nil && defaults.brightness == 100)
        var calls: [[String]] = []
        var loaded = true
        var duringStatus: (() throws -> Void)?
        var statusResult: Int32?
        var bootoutResult: Int32 = 0
        var bootstrapResult: Int32 = 0
        let migration = LegacyMigration(home: home, directory: directory.appendingPathComponent("backups"), runner: { arguments in
            calls.append(arguments)
            if arguments.first == "print" { try duringStatus?(); return statusResult ?? (loaded ? 0 : 113) }
            if arguments.first == "bootout" { if bootoutResult == 0 { loaded = false }; return bootoutResult }
            if arguments.first == "bootstrap" { if bootstrapResult == 0 { loaded = true }; return bootstrapResult }
            preconditionFailure("出现未知系统操作")
        })
        try HookInstaller.atomicWrite(data, to: migration.plist, expected: nil, limit: 64 * 1024)
        migration.refresh()
        precondition(migration.plan != nil && !migration.hasBackup)
        precondition(migration.legacyHookCommand() == plan.hookCommand)
        for failure: Int32 in [112, 1, 15] {
            statusResult = failure
            do { try await migration.disable(plan); preconditionFailure("系统查询失败被视为服务不存在") }
            catch HookInstaller.Failure.unavailable {}
            let unchanged = try HookInstaller.read(migration.plist, limit: 64 * 1024)
            precondition(unchanged == data && loaded && calls == [["print", migration.service]])
            precondition(!FileManager.default.fileExists(atPath: migration.directory.path))
            calls.removeAll()
        }
        statusResult = nil
        try HookInstaller.atomicWrite(defaultData, to: migration.plist, expected: data, limit: 64 * 1024)
        do { try await migration.disable(plan); preconditionFailure("并发定义被停用") }
        catch HookInstaller.Failure.changed {}
        precondition(calls.isEmpty)
        try HookInstaller.atomicWrite(data, to: migration.plist, expected: defaultData, limit: 64 * 1024)
        duringStatus = { try HookInstaller.atomicWrite(defaultData, to: migration.plist, expected: data, limit: 64 * 1024) }
        do { try await migration.disable(plan); preconditionFailure("状态查询期间替换的定义被停用") }
        catch HookInstaller.Failure.changed {}
        precondition(loaded && calls == [["print", migration.service]], "状态查询后未复核定义就停用了原服务")
        duringStatus = nil
        try HookInstaller.atomicWrite(data, to: migration.plist, expected: defaultData, limit: 64 * 1024)
        calls.removeAll()
        bootoutResult = 1
        do { try await migration.disable(plan); preconditionFailure("停用失败被视为成功") }
        catch HookInstaller.Failure.unavailable {}
        let stillInstalled = try HookInstaller.read(migration.plist, limit: 64 * 1024)
        precondition(stillInstalled == data && loaded && calls == [["print", migration.service], ["bootout", migration.service]])
        bootoutResult = 0
        calls.removeAll()
        try await migration.disable(plan)
        precondition(!FileManager.default.fileExists(atPath: migration.plist.path) && migration.hasBackup && !loaded)
        precondition(calls == [["print", migration.service], ["bootout", migration.service], ["print", migration.service]])
        precondition(migration.legacyHookCommand() == plan.hookCommand)
        let recordData = try HookInstaller.read(migration.recordURL, limit: 4096)!
        let record = try JSONDecoder().decode(LegacyMigration.Record.self, from: recordData)
        let original = migration.directory.appendingPathComponent(record.backup).appendingPathComponent("original.plist")
        let backupData = try HookInstaller.read(original, limit: 64 * 1024)
        precondition(backupData == data)
        let attributes = try FileManager.default.attributesOfItem(atPath: original.path)
        precondition(attributes[.posixPermissions] as? Int == 0o600)
        try HookInstaller.atomicWrite(Data("never executed".utf8), to: executable, expected: nil, limit: 4096)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: executable.path)
        calls.removeAll()
        for failure: Int32 in [112, 1, 15] {
            statusResult = failure
            do { try await migration.restore(); preconditionFailure("状态未知时尝试恢复服务") }
            catch HookInstaller.Failure.unavailable {}
            let unchanged = try HookInstaller.read(migration.recordURL, limit: 4096)
            precondition(unchanged == recordData && !loaded && calls == [["print", migration.service]])
            precondition(!FileManager.default.fileExists(atPath: migration.plist.path))
            calls.removeAll()
        }
        statusResult = nil
        duringStatus = { try HookInstaller.atomicWrite(defaultData, to: migration.plist, expected: nil, limit: 64 * 1024) }
        do { try await migration.restore(); preconditionFailure("状态查询期间替换的定义被加载") }
        catch HookInstaller.Failure.changed {}
        let modified = try HookInstaller.read(migration.plist, limit: 64 * 1024)
        precondition(modified == defaultData && !loaded && calls == [["print", migration.service]])
        duringStatus = nil
        try FileManager.default.removeItem(at: migration.plist)
        calls.removeAll()
        bootstrapResult = 1
        do { try await migration.restore(); preconditionFailure("加载失败被视为成功") }
        catch HookInstaller.Failure.unavailable {}
        let pendingRestore = try HookInstaller.read(migration.plist, limit: 64 * 1024)
        precondition(pendingRestore == data && !loaded && migration.hasBackup
            && calls == [["print", migration.service], ["bootstrap", "gui/\(getuid())", migration.plist.path]])
        bootstrapResult = 0
        try await migration.restore()
        let restored = try HookInstaller.read(migration.plist, limit: 64 * 1024)
        precondition(restored == data && loaded)
        precondition(calls.last?.first == "bootstrap" && calls.last?.last == migration.plist.path)
        try HookInstaller.atomicWrite(defaultData, to: migration.plist, expected: data, limit: 64 * 1024)
        do { try await migration.restore(); preconditionFailure("后来修改的定义被覆盖") }
        catch HookInstaller.Failure.changed {}
        try HookInstaller.atomicWrite(data, to: migration.plist, expected: defaultData, limit: 64 * 1024)
        calls.removeAll()
        loaded = false
        try await migration.disable(plan)
        precondition(!loaded && migration.hasBackup && !FileManager.default.fileExists(atPath: migration.plist.path))
        precondition(calls == [["print", migration.service]], "服务明确缺失时不应尝试停用")
        try await testBootoutRelease(plan, releasesSocket: true)
        try await testBootoutRelease(plan, releasesSocket: false)
        print("旧 Label 白名单、私有备份、查询保护、停用后等待标签与 socket 释放、超时保留旧定义及加载重试通过；系统调用均为注入假实现")
    }

    @MainActor
    static func testBootoutRelease(_ plan: LegacyMigration.Plan, releasesSocket: Bool) async throws {
        let home = URL(fileURLWithPath: "/private/tmp/turing-mig-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: home) }
        let endpoint = home.appendingPathComponent("Library/Application Support/turing-desk-pet/petd.sock")
        try FileManager.default.createDirectory(at: endpoint.deletingLastPathComponent(), withIntermediateDirectories: true)
        var descriptor = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        precondition(descriptor >= 0)
        defer { if descriptor >= 0 { Darwin.close(descriptor) } }
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        let path = Array(endpoint.path.utf8) + [0]
        precondition(path.count <= MemoryLayout.size(ofValue: address.sun_path))
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: path) }
        let bound = withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            Darwin.bind(descriptor, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
        } }
        precondition(bound == 0 && Darwin.listen(descriptor, 1) == 0)
        let plist = home.appendingPathComponent("Library/LaunchAgents/\(LegacyMigration.label).plist")
        var bootedOut = false
        var releaseChecks = 0
        var now = ContinuousClock.now
        let migration = LegacyMigration(home: home, directory: home.appendingPathComponent("backup"), now: { now }) { arguments in
            if arguments.first == "bootout" { bootedOut = true; return 0 }
            precondition(arguments.first == "print")
            guard bootedOut else { return 0 }
            let stillPresent = try HookInstaller.read(plist, limit: 64 * 1024)
            precondition(stillPresent == plan.data)
            releaseChecks += 1
            if releaseChecks == 1 { return 0 }
            if releaseChecks == 3 {
                if releasesSocket {
                    Darwin.close(descriptor)
                    descriptor = -1
                    try FileManager.default.removeItem(at: endpoint)
                } else { now = now.advanced(by: .seconds(16)) }
            }
            return 113
        }
        try HookInstaller.atomicWrite(plan.data, to: plist, expected: nil, limit: 64 * 1024)
        do {
            try await migration.disable(plan)
            precondition(releasesSocket, "超时后仍移走旧定义")
            precondition(releaseChecks == 3 && !FileManager.default.fileExists(atPath: endpoint.path), "bootout 返回后未等待旧服务与 socket 释放")
            precondition(migration.hasBackup && !FileManager.default.fileExists(atPath: plist.path))
        } catch HookInstaller.Failure.unavailable {
            precondition(!releasesSocket && releaseChecks == 3 && FileManager.default.fileExists(atPath: endpoint.path))
            let retained = try HookInstaller.read(plist, limit: 64 * 1024)
            migration.refresh()
            precondition(retained == plan.data && migration.plan != nil && migration.hasBackup)
        }
    }
}

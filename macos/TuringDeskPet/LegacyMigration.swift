import Combine
import CoreFoundation
import Darwin
import Foundation

@MainActor
final class LegacyMigration: ObservableObject {
    static let label = "com.turing-desk-pet.daemon"
    struct Plan {
        let data: Data
        let executable: URL
        let working: URL
        let pet: URL?
        let brightness: Int
        var hookCommand: String {
            func quote(_ value: String) -> String {
                value.range(of: "^[a-zA-Z0-9_@%+=:,./-]+$", options: .regularExpression) != nil ? value : HookInstaller.quote(value)
            }
            return quote(working.appendingPathComponent(".venv/bin/python").path) + " "
                + quote(working.appendingPathComponent("codex-hooks/hook.py").path)
        }
    }
    struct Record: Codable {
        let version: Int
        let backup: String
    }
    let home: URL
    let directory: URL
    let runner: ([String]) async throws -> Int32
    private let now: () -> ContinuousClock.Instant
    var plist: URL { home.appendingPathComponent("Library/LaunchAgents/\(Self.label).plist") }
    var recordURL: URL { directory.appendingPathComponent("migration.json") }
    var service: String { "gui/\(getuid())/\(Self.label)" }
    @Published private(set) var status = "尚未检测"
    @Published private(set) var plan: Plan?
    @Published private(set) var hasBackup = false

    init(home: URL = FileManager.default.homeDirectoryForCurrentUser, directory: URL,
         now: @escaping () -> ContinuousClock.Instant = { .now },
         runner: @escaping ([String]) async throws -> Int32 = LegacyMigration.launchctl) {
        self.home = home
        self.directory = directory
        self.now = now
        self.runner = runner
        refresh()
    }

    /// 生成迁移校验用的临时目录。预览核心会在目录里创建 `petd.sock`，而 macOS 的
    /// AF_UNIX 地址（sun_path，含结尾 NUL）只有 104 字节；系统临时目录本身已很长，
    /// 不能再拼 `turing-migration-<UUID>`，否则核心会以 startup_failed 退出。
    static func previewDirectory(base: URL = FileManager.default.temporaryDirectory) -> URL {
        let name = "tm-\(UUID().uuidString.prefix(8))"
        let candidate = base.appendingPathComponent(name, isDirectory: true)
        if candidate.path.utf8.count + "/petd.sock".utf8.count < 104 { return candidate }
        return URL(fileURLWithPath: "/tmp", isDirectory: true).appendingPathComponent(name, isDirectory: true)
    }

    static func parse(_ data: Data, home: URL = FileManager.default.homeDirectoryForCurrentUser) throws -> Plan {
        guard data.count <= 64 * 1024,
              let document = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              document["Label"] as? String == label,
              Set(document.keys).isSubset(of: ["Label", "ProgramArguments", "WorkingDirectory", "RunAtLoad", "KeepAlive", "StandardOutPath", "StandardErrorPath"]),
              let arguments = document["ProgramArguments"] as? [String], !arguments.isEmpty, arguments.count <= 5,
              let working = document["WorkingDirectory"] as? String, working.hasPrefix("/"), !working.contains("\0"),
              arguments[0] == URL(fileURLWithPath: working).appendingPathComponent("launchd/Turing 桌宠.app/Contents/MacOS/TuringDeskPet").path else {
            throw HookInstaller.Failure.invalid
        }
        for key in ["RunAtLoad", "KeepAlive"] {
            if let value = document[key] {
                guard let boolean = value as? NSNumber, CFGetTypeID(boolean) == CFBooleanGetTypeID(), boolean.boolValue else {
                    throw HookInstaller.Failure.invalid
                }
            }
        }
        let logs = home.appendingPathComponent("Library/Logs/turing-desk-pet")
        for (key, name) in [("StandardOutPath", "petd.log"), ("StandardErrorPath", "petd.err.log")] {
            if let value = document[key] { guard value as? String == logs.appendingPathComponent(name).path else { throw HookInstaller.Failure.invalid } }
        }
        var pet: URL?
        var brightness = 100
        var seen = Set<String>()
        var index = 1
        while index < arguments.count {
            guard index + 1 < arguments.count else { throw HookInstaller.Failure.invalid }
            let option = arguments[index]
            let value = arguments[index + 1]
            if option == "--pet" {
                guard seen.insert("pet").inserted, value.hasPrefix("/"), !value.contains("\0") else { throw HookInstaller.Failure.invalid }
                pet = URL(fileURLWithPath: value)
            } else if option == "-b" || option == "--brightness" {
                guard seen.insert("brightness").inserted, let number = Int(value), (0...100).contains(number) else {
                    throw HookInstaller.Failure.invalid
                }
                brightness = number
            } else { throw HookInstaller.Failure.invalid }
            index += 2
        }
        return Plan(data: data, executable: URL(fileURLWithPath: arguments[0]), working: URL(fileURLWithPath: working),
                    pet: pet, brightness: brightness)
    }

    func refresh() {
        plan = nil
        hasBackup = false
        do {
            if let recordData = try HookInstaller.read(recordURL, limit: 4096) {
                let record = try JSONDecoder().decode(Record.self, from: recordData)
                guard record.version == 1, UUID(uuidString: record.backup) != nil else { throw HookInstaller.Failure.invalid }
                let backup = directory.appendingPathComponent(record.backup).appendingPathComponent("original.plist")
                guard let data = try HookInstaller.read(backup, limit: 64 * 1024) else { throw HookInstaller.Failure.invalid }
                _ = try Self.parse(data, home: home)
                hasBackup = true
            }
            if let data = try HookInstaller.read(plist, limit: 64 * 1024) {
                plan = try Self.parse(data, home: home)
                status = "发现已校验的旧版 plist；尚未停用，启动新核心前需明确迁移"
            } else { status = hasBackup ? "旧版 plist 已停用；保留可恢复备份" : "未发现本项目旧版 plist" }
        } catch { status = "旧定义或备份格式异常；禁止自动停用 / 覆盖，请人工检查" }
    }

    func disable(_ plan: Plan) async throws {
        guard try HookInstaller.read(plist, limit: 64 * 1024) == plan.data else { throw HookInstaller.Failure.changed }
        let loaded = try await Self.serviceIsLoaded(runner: runner)
        guard try HookInstaller.read(plist, limit: 64 * 1024) == plan.data else { throw HookInstaller.Failure.changed }
        let backup = UUID().uuidString
        let folder = directory.appendingPathComponent(backup, isDirectory: true)
        try HookInstaller.atomicWrite(plan.data, to: folder.appendingPathComponent("original.plist"), expected: nil, limit: 64 * 1024)
        let previous = try HookInstaller.read(recordURL, limit: 4096)
        let record = try JSONEncoder().encode(Record(version: 1, backup: backup))
        try HookInstaller.atomicWrite(record, to: recordURL, expected: previous, limit: 4096)
        if loaded {
            guard try HookInstaller.read(plist, limit: 64 * 1024) == plan.data else { throw HookInstaller.Failure.changed }
            guard try await runner(["bootout", service]) == 0 else { throw HookInstaller.Failure.unavailable }
        }
        if try loaded || legacySocketExists() { try await waitForRelease() }
        guard try HookInstaller.read(plist, limit: 64 * 1024) == plan.data else { throw HookInstaller.Failure.changed }
        try FileManager.default.moveItem(at: plist, to: folder.appendingPathComponent("disabled.plist"))
        refresh()
    }

    func legacyHookCommand() -> String? {
        if let plan { return plan.hookCommand }
        guard let recordData = try? HookInstaller.read(recordURL, limit: 4096),
              let record = try? JSONDecoder().decode(Record.self, from: recordData), record.version == 1,
              UUID(uuidString: record.backup) != nil,
              let data = try? HookInstaller.read(directory.appendingPathComponent(record.backup).appendingPathComponent("original.plist"), limit: 64 * 1024),
              let plan = try? Self.parse(data, home: home) else { return nil }
        return plan.hookCommand
    }

    func restore() async throws {
        guard let recordData = try HookInstaller.read(recordURL, limit: 4096) else { throw HookInstaller.Failure.invalid }
        let record = try JSONDecoder().decode(Record.self, from: recordData)
        guard record.version == 1, UUID(uuidString: record.backup) != nil else { throw HookInstaller.Failure.invalid }
        let backup = directory.appendingPathComponent(record.backup).appendingPathComponent("original.plist")
        guard let data = try HookInstaller.read(backup, limit: 64 * 1024) else { throw HookInstaller.Failure.invalid }
        let plan = try Self.parse(data, home: home)
        guard FileManager.default.isExecutableFile(atPath: plan.executable.path) else { throw HookInstaller.Failure.unavailable }
        let existing = try HookInstaller.read(plist, limit: 64 * 1024)
        guard existing == nil || existing == data else { throw HookInstaller.Failure.changed }
        let loaded = try await Self.serviceIsLoaded(runner: runner)
        if existing == nil { try HookInstaller.atomicWrite(data, to: plist, expected: nil, limit: 64 * 1024) }
        guard try HookInstaller.read(plist, limit: 64 * 1024) == data else { throw HookInstaller.Failure.changed }
        if !loaded {
            guard try await runner(["bootstrap", "gui/\(getuid())", plist.path]) == 0 else { throw HookInstaller.Failure.unavailable }
        }
        refresh()
    }

    private func legacySocketExists() throws -> Bool {
        let socket = home.appendingPathComponent("Library/Application Support/turing-desk-pet/petd.sock")
        var info = stat()
        if lstat(socket.path, &info) == 0 { return true }
        guard errno == ENOENT else { throw HookInstaller.Failure.unavailable }
        return false
    }

    private func waitForRelease() async throws {
        let deadline = now().advanced(by: .seconds(15))
        while now() < deadline {
            let loaded = try await Self.serviceIsLoaded(runner: runner)
            guard now() < deadline else { break }
            if try !loaded && !legacySocketExists() { return }
            try await Task.sleep(for: .milliseconds(200))
        }
        throw HookInstaller.Failure.unavailable
    }

    static func serviceIsLoaded(runner: ([String]) async throws -> Int32 = LegacyMigration.launchctl) async throws -> Bool {
        try Task.checkCancellation()
        let result = try await runner(["print", "gui/\(getuid())/\(label)"])
        try Task.checkCancellation()
        switch result {
        case 0: return true
        case 113: return false // launchctl：找不到指定服务，不是域不存在或查询失败。
        default: throw HookInstaller.Failure.unavailable
        }
    }

    static func launchctl(_ arguments: [String]) async throws -> Int32 {
        let child = Process()
        child.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        child.arguments = arguments
        child.standardInput = FileHandle.nullDevice
        child.standardOutput = FileHandle.nullDevice
        child.standardError = FileHandle.nullDevice
        var timeout: Task<Void, Never>?
        defer { timeout?.cancel() }
        return try await withCheckedThrowingContinuation { continuation in
            child.terminationHandler = { child in continuation.resume(returning: child.terminationStatus) }
            do {
                try child.run()
                timeout = Task { @MainActor in
                    do { try await Task.sleep(nanoseconds: 8_000_000_000) } catch { return }
                    if child.isRunning { child.terminate() }
                    do { try await Task.sleep(nanoseconds: 2_000_000_000) } catch { return }
                    if child.isRunning { Darwin.kill(child.processIdentifier, SIGKILL) }
                }
            } catch { child.terminationHandler = nil; continuation.resume(throwing: error) }
        }
    }
}

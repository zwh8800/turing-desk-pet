import CoreFoundation
import CryptoKit
import Darwin
import Foundation

@MainActor
final class HookInstaller {
    enum Failure: Error { case invalid, changed, notInstalled, unavailable }
    struct Record: Codable {
        let version: Int
        let home: String
        let command: String
        let originalDigest: String?
    }
    static let events = ["UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "Interrupt", "SessionEnd"]
    let home: URL
    let directory: URL
    let executable: URL
    var hooksURL: URL { home.appendingPathComponent("hooks.json") }
    var recordURL: URL {
        let hash = SHA256.hash(data: Data(home.path.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("codex-\(hash).json")
    }
    var command: String { Self.quote(executable.path) }

    init(home: URL, directory: URL, executable: URL) {
        self.home = home.standardizedFileURL
        self.directory = directory
        self.executable = executable
    }

    nonisolated static func quote(_ path: String) -> String { "'" + path.replacingOccurrences(of: "'", with: "'\"'\"'") + "'" }
    static func entry(event: String, command: String) -> [String: Any] {
        var hook: [String: Any] = ["type": "command", "command": command]
        if event != "SessionEnd" { hook["async"] = true }
        return hook
    }

    static func matches(_ hook: [String: Any], event: String, command: String) -> Bool {
        let expectedKeys: Set<String> = event == "SessionEnd" ? ["type", "command"] : ["type", "command", "async"]
        guard Set(hook.keys) == expectedKeys, hook["type"] as? String == "command",
              hook["command"] as? String == command else { return false }
        if event == "SessionEnd" { return true }
        guard let value = hook["async"] as? NSNumber, CFGetTypeID(value) == CFBooleanGetTypeID() else { return false }
        return value.boolValue
    }

    static func merge(_ document: [String: Any], command: String, ownedCommands: Set<String>, install: Bool) throws -> [String: Any] {
        var result = document
        var hooks: [String: Any]
        if let existing = result["hooks"] {
            guard let object = existing as? [String: Any] else { throw Failure.invalid }
            hooks = object
        } else { hooks = [:] }
        for event in events {
            var groups: [[String: Any]] = []
            if let existing = hooks[event] {
                guard let items = existing as? [[String: Any]] else { throw Failure.invalid }
                for var group in items {
                    guard let entries = group["hooks"] as? [[String: Any]] else { throw Failure.invalid }
                    let kept = entries.filter { hook in
                        !ownedCommands.contains { command in
                            Self.matches(hook, event: event, command: command)
                        }
                    }
                    if kept.count == entries.count { groups.append(group) }
                    else if !kept.isEmpty || Set(group.keys) != ["hooks"] { group["hooks"] = kept; groups.append(group) }
                }
            }
            if install { groups.append(["hooks": [entry(event: event, command: command)]]) }
            if groups.isEmpty { hooks.removeValue(forKey: event) } else { hooks[event] = groups }
        }
        if hooks.isEmpty { result.removeValue(forKey: "hooks") } else { result["hooks"] = hooks }
        return result
    }

    static func read(_ url: URL, limit: Int) throws -> Data? {
        var info = stat()
        if lstat(url.path, &info) != 0 {
            if errno == ENOENT { return nil }
            throw Failure.unavailable
        }
        guard info.st_mode & S_IFMT == S_IFREG, info.st_uid == getuid(), info.st_nlink == 1 else { throw Failure.invalid }
        let descriptor = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { throw Failure.unavailable }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? handle.close() }
        guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_uid == getuid(),
              info.st_nlink == 1, info.st_size >= 0, info.st_size <= limit else { throw Failure.invalid }
        let data = try handle.read(upToCount: limit + 1) ?? Data()
        guard data.count <= limit else { throw Failure.invalid }
        return data
    }

    static func atomicWrite(_ data: Data, to url: URL, expected: Data?, limit: Int) throws {
        guard data.count <= limit else { throw Failure.invalid }
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        guard try read(url, limit: limit) == expected else { throw Failure.changed }
        let temporary = url.deletingLastPathComponent().appendingPathComponent(".hooks-\(UUID().uuidString)")
        let descriptor = Darwin.open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { throw Failure.unavailable }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? handle.close(); try? FileManager.default.removeItem(at: temporary) }
        try handle.write(contentsOf: data)
        try handle.synchronize()
        guard try read(url, limit: limit) == expected else { throw Failure.changed }
        guard Darwin.rename(temporary.path, url.path) == 0 else { throw Failure.unavailable }
    }

    private func document(_ data: Data?) throws -> [String: Any] {
        guard let data else { return [:] }
        guard let result = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw Failure.invalid }
        return result
    }
    private func record(_ data: Data?) throws -> Record? {
        guard let data else { return nil }
        let value = try JSONDecoder().decode(Record.self, from: data)
        guard value.version == 1, value.home == home.path,
              value.command == Self.quote("/Applications/Turing 桌宠.app/Contents/Resources/hook/pet-hook") else { throw Failure.invalid }
        return value
    }
    private func validateHome() throws {
        var info = stat()
        if lstat(home.path, &info) == 0 {
            guard info.st_mode & S_IFMT == S_IFDIR, info.st_uid == getuid() else { throw Failure.invalid }
        } else if errno != ENOENT { throw Failure.unavailable }
    }

    func status() -> String {
        do {
            try validateHome()
            let data = try Self.read(hooksURL, limit: 2 * 1024 * 1024)
            let document = try document(data)
            _ = try Self.merge(document, command: command, ownedCommands: [], install: false)
            guard let record = try record(Self.read(recordURL, limit: 4096)) else {
                return data == nil ? "未发现 hooks.json；尚未配置" : "发现 hooks.json；未发现本应用安装记录，旧条目不会自动认领"
            }
            let hooks = document["hooks"] as? [String: Any] ?? [:]
            let configured = Self.events.allSatisfy { event in
                let groups = hooks[event] as? [[String: Any]] ?? []
                return groups.contains { group in
                    (group["hooks"] as? [[String: Any]] ?? []).contains {
                        Self.matches($0, event: event, command: record.command)
                    }
                }
            }
            return configured ? "六类 hooks 已配置；需在宿主审核 / 重载并验证" : "安装记录存在，但配置不匹配；可修复，不代表宿主在线"
        } catch { return "无法读取或配置格式异常；保留原文件，禁止覆盖" }
    }

    func update(install: Bool, replacingLegacyCommand: String? = nil) throws {
        guard executable.path == "/Applications/Turing 桌宠.app/Contents/Resources/hook/pet-hook",
              FileManager.default.isExecutableFile(atPath: executable.path) else { throw Failure.notInstalled }
        try validateHome()
        let original = try Self.read(hooksURL, limit: 2 * 1024 * 1024)
        let recordData = try Self.read(recordURL, limit: 4096)
        let oldRecord = try record(recordData)
        let current = try document(original)
        var owned: Set<String> = oldRecord.map { [$0.command] } ?? []
        if install, let replacingLegacyCommand { owned.insert(replacingLegacyCommand) }
        if !install && oldRecord == nil { return }
        let updated = try Self.merge(current, command: command, ownedCommands: owned.union(install ? [command] : []), install: install)
        let data = try JSONSerialization.data(withJSONObject: updated, options: [.sortedKeys, .prettyPrinted]) + Data([10])
        let unchanged = NSDictionary(dictionary: current).isEqual(to: updated)
        if unchanged && oldRecord != nil { return }
        if !unchanged, let original {
            let backup = home.appendingPathComponent("hooks.backup-\(UUID().uuidString).json")
            try Self.atomicWrite(original, to: backup, expected: nil, limit: 2 * 1024 * 1024)
        }
        let digest = original.map { SHA256.hash(data: $0).map { String(format: "%02x", $0) }.joined() }
        let newRecord = Record(version: 1, home: home.path, command: command, originalDigest: oldRecord?.originalDigest ?? digest)
        let ownership = try JSONEncoder().encode(newRecord)
        try Self.atomicWrite(ownership, to: recordURL, expected: recordData, limit: 4096)
        if !unchanged { try Self.atomicWrite(data, to: hooksURL, expected: original, limit: 2 * 1024 * 1024) }
    }
}

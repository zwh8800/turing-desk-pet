import Darwin
import Foundation

@MainActor
func testHookMergeAndOwnership() throws {
    let command = HookInstaller.quote("/Applications/Turing 桌宠.app/Contents/Resources/hook/pet-hook")
    precondition(HookInstaller.quote("a'b") == "'a'\"'\"'b'")
    let unrelated: [String: Any] = ["type": "command", "command": "other", "async": true]
    let original: [String: Any] = ["future": ["value": 3], "hooks": [
        "Stop": [["matcher": "*", "hooks": [unrelated]]],
        "UnknownEvent": ["future": true]
    ]]
    let installed = try HookInstaller.merge(original, command: command, ownedCommands: [command], install: true)
    let repeated = try HookInstaller.merge(installed, command: command, ownedCommands: [command], install: true)
    precondition(NSDictionary(dictionary: installed).isEqual(to: repeated))
    let removed = try HookInstaller.merge(installed, command: command, ownedCommands: [command], install: false)
    precondition(NSDictionary(dictionary: original).isEqual(to: removed))
    let noOwnership = try HookInstaller.merge(installed, command: command, ownedCommands: [], install: false)
    precondition(NSDictionary(dictionary: installed).isEqual(to: noOwnership))
    let hooks = installed["hooks"] as! [String: Any]
    for event in HookInstaller.events {
        let groups = hooks[event] as! [[String: Any]]
        let entry = (groups.last!["hooks"] as! [[String: Any]]).last!
        precondition(HookInstaller.matches(entry, event: event, command: command))
        precondition(event == "SessionEnd" ? entry["async"] == nil : entry["async"] as? Bool == true)
    }
    let similar: [[String: Any]] = [
        ["type": "command", "command": command + " --custom", "async": true],
        ["type": "command", "command": command, "async": true, "timeout": 20],
        ["type": "command", "command": command, "async": 1],
        ["type": "command", "command": command, "async": false]
    ]
    let document: [String: Any] = ["hooks": ["Stop": [["hooks": similar]]]]
    let preserved = try HookInstaller.merge(document, command: command, ownedCommands: [command], install: false)
    precondition(NSDictionary(dictionary: document).isEqual(to: preserved))
    for malformed: [String: Any] in [["hooks": []], ["hooks": ["Stop": "bad"]],
                                      ["hooks": ["Stop": [["hooks": "bad"]]]],
                                      ["hooks": ["Stop": [["matcher": "*"]]]]] {
        do {
            _ = try HookInstaller.merge(malformed, command: command, ownedCommands: [command], install: true)
            preconditionFailure("异常 hooks 被覆盖")
        } catch HookInstaller.Failure.invalid {}
    }
    let legacy = "/old/.venv/bin/python /old/codex-hooks/hook.py"
    var legacyHooks: [String: Any] = [:]
    for event in HookInstaller.events {
        let exact = HookInstaller.entry(event: event, command: legacy)
        let similar = HookInstaller.entry(event: event, command: legacy + " --custom")
        legacyHooks[event] = [["hooks": [exact, similar]]]
    }
    let legacyDocument: [String: Any] = ["custom": true, "hooks": legacyHooks]
    let keptLegacy = try HookInstaller.merge(legacyDocument, command: command, ownedCommands: [command], install: true)
    let migrated = try HookInstaller.merge(legacyDocument, command: command, ownedCommands: [command, legacy], install: true)
    for event in HookInstaller.events {
        let unchangedGroups = (keptLegacy["hooks"] as! [String: Any])[event] as! [[String: Any]]
        precondition((unchangedGroups.first!["hooks"] as! [[String: Any]]).count == 2)
        let groups = (migrated["hooks"] as! [String: Any])[event] as! [[String: Any]]
        let remaining = groups.first!["hooks"] as! [[String: Any]]
        precondition(remaining.count == 1 && remaining[0]["command"] as? String == legacy + " --custom")
        precondition(HookInstaller.matches((groups.last!["hooks"] as! [[String: Any]])[0], event: event, command: command))
    }
    precondition(migrated["custom"] as? Bool == true)
    let metadata: [String: Any] = ["hooks": ["Stop": [["matcher": "*", "future": 42,
        "hooks": [HookInstaller.entry(event: "Stop", command: command)]]]]]
    let cleaned = try HookInstaller.merge(metadata, command: command, ownedCommands: [command], install: false)
    let group = ((cleaned["hooks"] as! [String: Any])["Stop"] as! [[String: Any]])[0]
    precondition(group["future"] as? Int == 42 && group["matcher"] as? String == "*")
    precondition((group["hooks"] as! [[String: Any]]).isEmpty)
    print("Codex 合并、幂等、精确移除、可选旧命令替换、类型与未知字段保护通过")
}

@MainActor
func testHookFilesAndConflicts() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent("hook-tests-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: directory) }
    let url = directory.appendingPathComponent("hooks.json")
    let original = Data("{\"custom\":true}".utf8)
    try HookInstaller.atomicWrite(original, to: url, expected: nil, limit: 4096)
    let attributes = try FileManager.default.attributesOfItem(atPath: url.path)
    precondition(attributes[.posixPermissions] as? Int == 0o600)
    let first = try HookInstaller.read(url, limit: 4096)
    precondition(first == original)
    let changed = Data("{\"custom\":false}".utf8)
    try changed.write(to: url)
    do {
        try HookInstaller.atomicWrite(Data("{}".utf8), to: url, expected: original, limit: 4096)
        preconditionFailure("并发修改被覆盖")
    } catch HookInstaller.Failure.changed {}
    let preserved = try HookInstaller.read(url, limit: 4096)
    precondition(preserved == changed)
    do {
        _ = try HookInstaller.read(url, limit: 1)
        preconditionFailure("超大配置通过")
    } catch HookInstaller.Failure.invalid {}
    let link = directory.appendingPathComponent("link.json")
    try FileManager.default.createSymbolicLink(at: link, withDestinationURL: url)
    do {
        try HookInstaller.atomicWrite(original, to: link, expected: changed, limit: 4096)
        preconditionFailure("符号链接被跟随")
    } catch HookInstaller.Failure.invalid {}
    let hardLink = directory.appendingPathComponent("hard.json")
    try FileManager.default.linkItem(at: url, to: hardLink)
    do {
        _ = try HookInstaller.read(url, limit: 4096)
        preconditionFailure("硬链接被接受")
    } catch HookInstaller.Failure.invalid {}
    try FileManager.default.removeItem(at: hardLink)
    let home = directory.appendingPathComponent("codex")
    let installer = HookInstaller(home: home, directory: directory.appendingPathComponent("records"),
                                  executable: URL(fileURLWithPath: "/Applications/Turing 桌宠.app/Contents/Resources/hook/pet-hook"))
    precondition(installer.status().contains("尚未配置"))
    try HookInstaller.atomicWrite(original, to: installer.hooksURL, expected: nil, limit: 4096)
    precondition(installer.status().contains("未发现本应用安装记录"))
    let command = installer.command
    let installed = try HookInstaller.merge([:], command: command, ownedCommands: [], install: true)
    let installedData = try JSONSerialization.data(withJSONObject: installed)
    try HookInstaller.atomicWrite(installedData, to: installer.hooksURL, expected: original, limit: 4096)
    let record = HookInstaller.Record(version: 1, home: home.path, command: command, originalDigest: nil)
    try HookInstaller.atomicWrite(JSONEncoder().encode(record), to: installer.recordURL, expected: nil, limit: 4096)
    precondition(installer.status().contains("六类 hooks 已配置"))
    try HookInstaller.atomicWrite(Data("{bad}".utf8), to: installer.hooksURL, expected: installedData, limit: 4096)
    precondition(installer.status().contains("禁止覆盖"))
    let temporaryFiles = try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
    precondition(!temporaryFiles.contains { $0.lastPathComponent.hasPrefix(".hooks-") })
    print("Codex 私有文件、并发保护、链接拒绝与配置事实检测通过；未写真实宿主配置")
}

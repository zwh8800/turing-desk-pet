import Foundation

func testVersionAndMalformedMessages() {
    precondition(CoreMessage.decode(Data("not-json".utf8)) == nil)
    precondition(CoreMessage.decode(Data("{\"controlVersion\":2,\"type\":\"status\"}".utf8)) == nil)
    precondition(CoreMessage.decode(Data("{\"controlVersion\":1,\"type\":\"unknown\"}".utf8)) == nil)
    let message = CoreMessage.decode(Data("{\"controlVersion\":1,\"type\":\"status\",\"status\":\"ready\"}".utf8))
    precondition(message?.status == "ready")
}

func testPartialAndMultipleLines() {
    let reader = CoreLineReader()
    precondition(reader.consume(Data("{\"controlVersion\":1,".utf8)).isEmpty)
    let messages = reader.consume(Data("\"type\":\"status\",\"status\":\"ready\"}\n{\"controlVersion\":1,\"type\":\"status\",\"status\":\"connected\"}\n".utf8))
    precondition(messages.map(\.status) == ["ready", "connected"])
}

func testOverlongLineRecoversAtNewline() {
    let reader = CoreLineReader()
    precondition(reader.consume(Data(repeating: 120, count: 100_000)).isEmpty)
    let messages = reader.consume(Data("\n{\"controlVersion\":1,\"type\":\"error\",\"code\":\"already_running\"}\n".utf8))
    precondition(messages.first?.code == "already_running")
}

func testRetryLimitAndRollingWindow() {
    var budget = RestartBudget()
    let now = Date(timeIntervalSince1970: 1000)
    precondition(budget.nextDelay(now: now) == 1)
    precondition(budget.nextDelay(now: now) == 3)
    precondition(budget.nextDelay(now: now) == 10)
    precondition(budget.nextDelay(now: now) == nil)
    precondition(budget.nextDelay(now: now.addingTimeInterval(300)) == 1)
    budget.reset()
    precondition(budget.nextDelay(now: now) == 1)
}

func testInstanceLockRejectsConflictAndReleases() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let first = InstanceLock()
    let second = InstanceLock()
    try first.acquire(directory: directory)
    do {
        try second.acquire(directory: directory)
        preconditionFailure("重复实例取得了独占锁")
    } catch InstanceLock.LockError.alreadyRunning {}
    first.release()
    try second.acquire(directory: directory)
    second.release()
}

@MainActor
func testConfigurationPersistenceAndConcurrentChange() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = ConfigurationStore(directory: directory)
    precondition(!store.blocked)
    var desired = store.desired
    desired.revision = 1
    desired.brightness = 25
    try store.save(desired)
    let attributes = try FileManager.default.attributesOfItem(atPath: store.url.path)
    precondition(attributes[.posixPermissions] as? Int == 0o600)
    let reloaded = ConfigurationStore(directory: directory)
    precondition(reloaded.desired == desired && !reloaded.blocked)
    let changed = Data("{\"schemaVersion\":2}".utf8)
    try changed.write(to: store.url)
    desired.revision = 2
    do {
        try store.save(desired)
        preconditionFailure("并发修改被覆盖")
    } catch ConfigurationStore.StoreError.changed {}
    let afterChange = try Data(contentsOf: store.url)
    precondition(afterChange == changed)
    precondition(store.desired.revision == 1)
}

@MainActor
func testConfigurationDamagedUnknownAndSymlinksArePreserved() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }
    let url = directory.appendingPathComponent("config.json")
    for contents in ["not-json", "{\"schemaVersion\":2}", "{\"schemaVersion\":1,\"unexpected\":true}"] {
        let data = Data(contents.utf8)
        try data.write(to: url)
        let store = ConfigurationStore(directory: directory)
        precondition(store.blocked)
        do {
            var settings = AppConfiguration()
            settings.revision = 1
            try store.save(settings)
            preconditionFailure("受保护配置被覆盖")
        } catch ConfigurationStore.StoreError.invalid {}
        let afterFailure = try Data(contentsOf: url)
        precondition(afterFailure == data)
    }
    try FileManager.default.removeItem(at: url)
    let missing = directory.appendingPathComponent("missing.json")
    try FileManager.default.createSymbolicLink(at: url, withDestinationURL: missing)
    precondition(ConfigurationStore(directory: directory).blocked)
    let destination = try FileManager.default.destinationOfSymbolicLink(atPath: url.path)
    precondition(destination == missing.path)
}

@MainActor
func testConfigurationWireAndRanges() throws {
    var settings = AppConfiguration()
    for path in [nil, "/tmp/猫.json"] as [String?] {
        settings.petPath = path
        let data = try JSONSerialization.data(withJSONObject: settings.wire)
        let decoded = try JSONDecoder().decode(AppConfiguration.self, from: data)
        precondition(decoded == settings)
    }
    settings.brightness = 101
    do {
        try settings.validate()
        preconditionFailure("无效亮度通过验证")
    } catch ConfigurationStore.StoreError.invalid {}
}

func testDiagnosticReportPrivacy() throws {
    let data = Data("{\"weather\":{\"status\":\"fresh\",\"city\":\"PRIVATE_CITY\",\"text\":\"PRIVATE_TEXT\",\"fetchedAt\":123},\"activeRevision\":2,\"displayedRevision\":2,\"paused\":false,\"screen\":\"on\",\"scene\":{\"kind\":\"working\",\"source\":\"dsh\"},\"sources\":{\"dsh\":{\"event\":\"turn.started\",\"receivedAt\":123},\"PRIVATE_SOURCE\":{\"event\":\"PRIVATE_EVENT\",\"receivedAt\":123}}}".utf8)
    let snapshot = try JSONDecoder().decode(CoreSnapshot.self, from: data)
    let report = DiagnosticReport(snapshot: snapshot, desiredRevision: 2, weatherEnabled: true,
                                  coreState: "running", appVersion: "0.2.0", now: Date(timeIntervalSince1970: 1000))
    let encoded = try JSONEncoder().encode(report)
    precondition(!String(decoding: encoded, as: UTF8.self).contains("PRIVATE"))
    precondition(report.sourceEvents == ["dsh": "turn.started"] && report.generatedAt.timeIntervalSince1970 == 1000)
    print("脱敏诊断白名单与时钟注入通过")
}

try testDiagnosticReportPrivacy()
testVersionAndMalformedMessages()
testPartialAndMultipleLines()
testOverlongLineRecoversAtNewline()
testRetryLimitAndRollingWindow()
try testInstanceLockRejectsConflictAndReleases()
try MainActor.assumeIsolated {
    try testConfigurationPersistenceAndConcurrentChange()
    try testConfigurationDamagedUnknownAndSymlinksArePreserved()
    try testConfigurationWireAndRanges()
    try testHookMergeAndOwnership()
    try testHookFilesAndConflicts()
}
print("8 项 Swift 协议、生命周期与配置保存测试通过")

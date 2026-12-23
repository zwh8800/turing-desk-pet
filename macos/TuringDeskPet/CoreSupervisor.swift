import Combine
import Darwin
import Foundation

/// 离线预览要渲染的桌宠：沿用当前配置、明确内置橘猫，或临时校验一个候选路径。
enum PreviewPet: Equatable {
    case current
    case builtin
    case path(URL)
}

struct PetPreview: Equatable {
    let url: URL
    let details: PetDetails?
}

@MainActor
final class CoreSupervisor: ObservableObject {
    enum State {
        case stopped, starting, running, stopping, failed, conflict
    }

    @Published private(set) var state: State = .stopped
    @Published private(set) var screenText = "尚未连接"
    @Published private(set) var detail = ""
    @Published private(set) var snapshot: CoreSnapshot?
    @Published private(set) var configurationMessage = ""
    @Published private(set) var applyingConfiguration = false
    let configuration: ConfigurationStore
    let library: PetLibrary
    let catalog: PetdexCatalog
    private let writeQueue = DispatchQueue(label: "com.turing-desk-pet.control-write")
    private var pending: [String: CheckedContinuation<CoreMessage, Error>] = [:]
    private var deadlines: [String: Task<Void, Never>] = [:]
    private var process: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private var errors: FileHandle?
    private var log: FileHandle?
    private var logBytes = 0
    private var retryTask: Task<Void, Never>?
    private var startupTask: Task<Void, Never>?
    private var startupID: UUID?
    private var stopTask: Task<Void, Never>?
    private var brightnessTask: Task<Void, Never>?
    private(set) var pendingBrightness: Int?
    private var budget = RestartBudget()
    private let instanceLock = InstanceLock()
    private var locked = false
    private var stopping = false
    private var restartAfterStop = false
    private var termination: (() -> Void)?
    let previewDirectory: URL?
    private let home: URL
    private let legacyRunner: ([String]) async throws -> Int32

    init(arguments: [String] = CommandLine.arguments,
         home: URL = FileManager.default.homeDirectoryForCurrentUser,
         legacyRunner: @escaping ([String]) async throws -> Int32 = LegacyMigration.launchctl) {
        self.home = home
        self.legacyRunner = legacyRunner
        if let index = arguments.firstIndex(of: "--preview-output"), index + 1 < arguments.count {
            previewDirectory = URL(fileURLWithPath: arguments[index + 1], isDirectory: true)
        } else {
            previewDirectory = nil
        }
        let directory = previewDirectory ?? home
            .appendingPathComponent("Library/Application Support/turing-desk-pet", isDirectory: true)
        configuration = ConfigurationStore(directory: directory)
        library = PetLibrary(root: directory.appendingPathComponent("pets", isDirectory: true))
        let cache = previewDirectory ?? home
            .appendingPathComponent("Library/Caches/turing-desk-pet", isDirectory: true)
        catalog = PetdexCatalog(cache: cache.appendingPathComponent("petdex/manifest.json"))
    }

    var previewCache: URL {
        previewDirectory ?? home
            .appendingPathComponent("Library/Caches/turing-desk-pet/previews", isDirectory: true)
    }

    var configurationStateText: String {
        if configuration.blocked {
            return state == .running ? "使用默认设置（原配置未加载）" : "配置未加载。"
        }
        if !configurationMessage.isEmpty { return configurationMessage }
        guard let snapshot else { return "等待核心" }
        if snapshot.activeRevision != configuration.desired.revision { return "已保存，等待生效" }
        if snapshot.displayedRevision != snapshot.activeRevision { return "正在应用到屏幕" }
        return "已生效"
    }

    func request(_ command: String, fields: [String: Any] = [:]) async throws -> CoreMessage {
        guard state == .running, let input, pending.count < 8 else { throw ControlError.unavailable }
        let requestId = UUID().uuidString
        let message = fields.merging(["controlVersion": 1, "requestId": requestId, "command": command]) { _, value in value }
        let data = try JSONSerialization.data(withJSONObject: message) + Data([10])
        guard data.count <= 16 * 1024 else { throw ControlError.unavailable }
        return try await withCheckedThrowingContinuation { continuation in
            pending[requestId] = continuation
            deadlines[requestId] = Task { @MainActor [weak self] in
                do { try await Task.sleep(nanoseconds: 30_000_000_000) } catch { return }
                self?.finishRequest(requestId, result: .failure(ControlError.timeout))
            }
            writeQueue.async { [weak self] in
                do { try input.write(contentsOf: data) }
                catch {
                    Task { @MainActor [weak self] in
                        self?.finishRequest(requestId, result: .failure(ControlError.unavailable))
                    }
                }
            }
        }
    }

    private func finishRequest(_ requestId: String, result: Result<CoreMessage, Error>) {
        deadlines.removeValue(forKey: requestId)?.cancel()
        pending.removeValue(forKey: requestId)?.resume(with: result)
    }

    func updateConfiguration(_ change: @escaping (inout AppConfiguration) -> Void) {
        Task { @MainActor in try? await applyConfiguration(change) }
    }

    func updateBrightness(_ value: Int) {
        guard state == .running, !configuration.blocked else { return }
        pendingBrightness = value
        guard brightnessTask == nil else { return }
        brightnessTask = Task { @MainActor in
            defer { brightnessTask = nil; pendingBrightness = nil }
            do {
                while pendingBrightness != nil {
                    try await Task.sleep(nanoseconds: 150_000_000)
                    while applyingConfiguration { try await Task.sleep(nanoseconds: 20_000_000) }
                    try Task.checkCancellation()
                    guard state == .running, let value = pendingBrightness else { return }
                    try? await applyConfiguration { $0.brightness = value }
                    if pendingBrightness == value { pendingBrightness = nil }
                }
            } catch {}
        }
    }

    func applyConfiguration(_ change: (inout AppConfiguration) -> Void) async throws {
        guard !applyingConfiguration, !configuration.blocked else { throw ControlError.unavailable }
        var desired = configuration.desired
        change(&desired)
        guard desired != configuration.desired else { return }
        desired.revision += 1
        applyingConfiguration = true
        configurationMessage = "正在校验…"
        defer { applyingConfiguration = false }
        do {
            _ = try await request("validate_config", fields: ["config": desired.wire])
            try Task.checkCancellation()
            try configuration.save(desired)
            configurationMessage = "正在应用…"
            _ = try await request("apply_config", fields: ["config": desired.wire])
            configurationMessage = ""
        } catch {
            configurationMessage = configuration.desired == desired
                ? "已保存，尚未生效。" : "操作失败，原配置未变。"
            throw error
        }
    }

    func validatePet(_ url: URL) async throws {
        var settings = configuration.desired
        settings.petPath = url.path
        _ = try await request("validate_config", fields: ["config": settings.wire])
    }

    func importPet(_ url: URL) async throws {
        let installed = try await library.importLocal(url) { try await self.validatePet($0) }
        try await applyConfiguration { $0.petPath = installed.path }
    }

    func downloadPet(_ pet: CatalogPet) async throws {
        let installed = try await library.download(pet) { try await self.validatePet($0) }
        try await applyConfiguration { $0.petPath = installed.path }
    }

    func removePet(_ pet: InstalledPet) async throws {
        if configuration.desired.petPath == pet.content.path { try await applyConfiguration { $0.petPath = nil } }
        _ = try await request("apply_config", fields: ["config": configuration.desired.wire])
        try library.remove(pet, selectedPath: configuration.desired.petPath)
    }

    func restoreBuiltinConfiguration() {
        guard state == .failed, !configuration.blocked, !applyingConfiguration else { return }
        do {
            var desired = configuration.desired
            desired.petPath = nil
            desired.revision += 1
            try configuration.save(desired)
            restart()
        } catch { configurationMessage = "恢复失败，原配置未变。" }
    }

    func retryConfiguration() {
        guard !applyingConfiguration, !configuration.blocked else { return }
        applyingConfiguration = true
        Task { @MainActor in
            defer { applyingConfiguration = false }
            do {
                _ = try await request("apply_config", fields: ["config": configuration.desired.wire])
                configurationMessage = ""
            } catch { configurationMessage = "已保存，尚未生效。" }
        }
    }

    func perform(_ command: String) {
        Task { @MainActor in
            do { _ = try await request(command) }
            catch { detail = "操作未完成，请重试。" }
        }
    }

    func makePetPreview(scene: String, pet: PreviewPet = .current, thumbnail: Bool = false,
                        scale: Int = 1) async throws -> PetPreview {
        var fields: [String: Any] = ["scene": scene, "thumbnail": thumbnail, "scale": scale]
        switch pet {
        case .current: break
        case .builtin: fields["petPath"] = NSNull()
        case .path(let url): fields["petPath"] = url.path
        }
        let message = try await request("preview", fields: fields)
        guard let name = message.filename, name.hasPrefix("preview-"), name.hasSuffix(".png"),
              !name.contains("/"), !name.contains("\\"), !name.contains("..") else { throw ControlError.unavailable }
        return PetPreview(url: previewCache.appendingPathComponent(name), details: message.petDetails)
    }

    func makePreview(scene: String, pet: PreviewPet = .current, thumbnail: Bool = false, scale: Int = 1) async throws -> URL {
        try await makePetPreview(scene: scene, pet: pet, thumbnail: thumbnail, scale: scale).url
    }

    enum ControlError: Error { case unavailable, timeout, rejected }

    var stateText: String {
        switch state {
        case .stopped: return "已停止"
        case .starting: return "正在启动"
        case .running: return previewDirectory == nil ? "正在运行" : "离线预览运行中"
        case .stopping: return "正在停止"
        case .failed: return "启动失败"
        case .conflict: return "已有桌宠正在运行"
        }
    }

    var canRestart: Bool { !stopping && state != .starting && state != .stopping }

    func start() {
        guard process == nil, startupTask == nil, !stopping else { return }
        retryTask?.cancel()
        retryTask = nil
        if previewDirectory != nil { launchCore(); return }
        if legacyDefinitionExists() {
            showLegacyConflict("发现旧版服务，请先在“旧版迁移”中处理。")
            return
        }
        state = .starting
        screenText = "未启动"
        detail = ""
        let identifier = UUID()
        startupID = identifier
        startupTask = Task { @MainActor [weak self] in
            guard let self else { return }
            do {
                let loaded = try await LegacyMigration.serviceIsLoaded(runner: self.legacyRunner)
                guard self.startupID == identifier, !Task.isCancelled, !self.stopping else { return }
                self.startupTask = nil
                self.startupID = nil
                if loaded {
                    self.showLegacyConflict("旧版服务仍在运行，请先停止后再启动新版。")
                } else if self.legacyDefinitionExists() {
                    self.showLegacyConflict("发现旧版服务，请先在“旧版迁移”中处理。")
                } else { self.launchCore() }
            } catch {
                guard self.startupID == identifier, !Task.isCancelled, !self.stopping else { return }
                self.startupTask = nil
                self.startupID = nil
                self.state = .failed
                self.screenText = "未启动"
                self.detail = "无法检查旧版服务，请稍后重试。"
            }
        }
    }

    private func legacyDefinitionExists() -> Bool {
        let path = home.appendingPathComponent("Library/LaunchAgents/\(LegacyMigration.label).plist").path
        var info = stat()
        return lstat(path, &info) == 0 || errno != ENOENT
    }

    private func showLegacyConflict(_ message: String) {
        screenText = "未启动"
        detail = message
        state = .conflict
    }

    private func cancelStartup() {
        startupID = nil
        startupTask?.cancel()
        startupTask = nil
    }

    private func launchCore() {
        state = .starting
        detail = ""
        screenText = "正在连接"
        do {
            if !locked {
                let directory = previewDirectory ?? home
                    .appendingPathComponent("Library/Application Support/turing-desk-pet", isDirectory: true)
                try instanceLock.acquire(directory: directory)
                locked = true
            }
            guard let resources = Bundle.main.resourceURL else { throw LaunchError.missingCore }
            let executable = resources.appendingPathComponent("pet-core/pet-core")
            guard FileManager.default.isExecutableFile(atPath: executable.path) else {
                throw LaunchError.missingCore
            }
            openLog()
            let child = Process()
            let stdin = Pipe()
            let stdout = Pipe()
            let stderr = Pipe()
            let reader = CoreLineReader()
            child.executableURL = executable
            var arguments = previewDirectory.map { ["--preview-output", $0.path] } ?? []
            arguments += ["--preview-cache", previewCache.path]
            if !configuration.blocked, FileManager.default.fileExists(atPath: configuration.url.path) {
                arguments += ["--config", configuration.url.path]
            }
            child.arguments = arguments
            snapshot = nil
            child.currentDirectoryURL = resources
            child.environment = [
                "HOME": home.path,
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "LANG": "en_US.UTF-8",
                "TMPDIR": NSTemporaryDirectory(),
            ]
            child.standardInput = stdin
            child.standardOutput = stdout
            child.standardError = stderr
            stdout.fileHandleForReading.readabilityHandler = { [weak self] handle in
                let data = handle.availableData
                if data.isEmpty { handle.readabilityHandler = nil; return }
                let messages = reader.consume(data)
                Task { @MainActor [weak self] in
                    guard let self, self.process === child else { return }
                    for message in messages { self.receive(message) }
                }
            }
            stderr.fileHandleForReading.readabilityHandler = { [weak self] handle in
                let data = handle.availableData
                if data.isEmpty { handle.readabilityHandler = nil; return }
                Task { @MainActor [weak self] in
                    guard let self, self.process === child else { return }
                    self.appendLog(data)
                }
            }
            child.terminationHandler = { [weak self] child in
                Task { @MainActor [weak self] in self?.didExit(child) }
            }
            process = child
            input = stdin.fileHandleForWriting
            output = stdout.fileHandleForReading
            errors = stderr.fileHandleForReading
            try child.run()
        } catch {
            closePipes()
            process = nil
            state = error as? InstanceLock.LockError == .alreadyRunning ? .conflict : .failed
            screenText = "未启动"
            detail = error is LaunchError ? "缺少核心组件，请重新安装。" : "无法启动桌宠，请重试。"
        }
    }

    private func receive(_ message: CoreMessage) {
        if let requestId = message.requestId, message.type != "status" {
            finishRequest(requestId, result: message.ok == true || message.type == "ack"
                ? .success(message) : .failure(ControlError.rejected))
            return
        }
        if let snapshot = message.snapshot {
            self.snapshot = snapshot
            return
        }
        if message.type == "error" {
            if message.code == "already_running" {
                state = .conflict
                detail = "检测到旧版或另一个桌宠正在运行，请先处理。"
            } else {
                state = .failed
                detail = "启动失败，请查看运行诊断。"
            }
            return
        }
        guard message.type == "status" else { return }
        switch message.status {
        case "ready": if !stopping { state = .running }
        case "connected": screenText = previewDirectory == nil ? "已连接" : "离线预览"
        case "unavailable": screenText = "未连接，正在重试"
        case "off": screenText = "已关闭"
        case "paused": screenText = "已暂停"
        default: break
        }
    }

    func restart() {
        guard canRestart else { return }
        budget.reset()
        if process == nil {
            start()
        } else {
            restartAfterStop = true
            requestStop()
        }
    }

    func waitUntilRunning() async throws {
        let deadline = ContinuousClock.now.advanced(by: .seconds(30))
        while state == .starting && ContinuousClock.now < deadline {
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        guard state == .running else { throw ControlError.unavailable }
    }

    func stopForMigration() async throws {
        restartAfterStop = false
        retryTask?.cancel()
        retryTask = nil
        cancelStartup()
        guard process != nil else { state = .stopped; return }
        requestStop()
        let deadline = ContinuousClock.now.advanced(by: .seconds(20))
        while process != nil && ContinuousClock.now < deadline {
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        guard process == nil else { throw ControlError.timeout }
    }

    func terminate(completion: @escaping () -> Void) {
        termination = completion
        restartAfterStop = false
        retryTask?.cancel()
        retryTask = nil
        cancelStartup()
        if process == nil { finishTermination() } else { requestStop() }
    }

    private func requestStop() {
        guard let child = process else { return }
        brightnessTask?.cancel()
        pendingBrightness = nil
        stopping = true
        state = .stopping
        retryTask?.cancel()
        let request: [String: Any] = ["controlVersion": 1, "requestId": UUID().uuidString, "command": "stop"]
        if let handle = input, let data = try? JSONSerialization.data(withJSONObject: request) {
            writeQueue.async {
                try? handle.write(contentsOf: data + Data([10]))
                try? handle.close()
            }
        }
        input = nil
        stopTask?.cancel()
        stopTask = Task { @MainActor [weak self] in
            do { try await Task.sleep(nanoseconds: 15_000_000_000) } catch { return }
            guard let self, self.process === child, child.isRunning else { return }
            child.terminate()
            do { try await Task.sleep(nanoseconds: 2_000_000_000) } catch { return }
            if self.process === child, child.isRunning { Darwin.kill(child.processIdentifier, SIGKILL) }
        }
    }

    private func didExit(_ child: Process) {
        guard process === child else { return }
        stopTask?.cancel()
        stopTask = nil
        child.terminationHandler = nil
        closePipes()
        process = nil
        let requested = stopping
        stopping = false
        if termination != nil { finishTermination(); return }
        if restartAfterStop {
            restartAfterStop = false
            start()
            return
        }
        if requested { state = .stopped; return }
        if child.terminationStatus == 73 || state == .conflict {
            state = .conflict
            screenText = "未启动"
            detail = "检测到旧版或另一个桌宠正在运行，请先处理。"
            return
        }
        state = .failed
        screenText = "已断开"
        guard let delay = budget.nextDelay() else {
            detail = "多次启动失败，已停止自动重试。"
            return
        }
        detail = "将在 \(Int(delay)) 秒后重试。"
        retryTask = Task { @MainActor [weak self] in
            do { try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) } catch { return }
            self?.start()
        }
    }

    private func closePipes() {
        for requestId in Array(pending.keys) {
            finishRequest(requestId, result: .failure(ControlError.unavailable))
        }
        output?.readabilityHandler = nil
        errors?.readabilityHandler = nil
        try? input?.close()
        try? output?.close()
        try? errors?.close()
        input = nil
        output = nil
        errors = nil
    }

    private func openLog() {
        guard log == nil else { return }
        let directory = previewDirectory ?? home
            .appendingPathComponent("Library/Logs/turing-desk-pet", isDirectory: true)
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let url = directory.appendingPathComponent("native-core.log")
        if !FileManager.default.fileExists(atPath: url.path) {
            FileManager.default.createFile(atPath: url.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        log = try? FileHandle(forWritingTo: url)
        logBytes = Int((try? log?.seekToEnd()) ?? 0)
    }

    private func appendLog(_ data: Data) {
        guard logBytes < 1_048_576 else { return }
        let bounded = data.prefix(1_048_576 - logBytes)
        try? log?.write(contentsOf: bounded)
        logBytes += bounded.count
    }

    private func finishTermination() {
        state = .stopped
        stopping = true
        instanceLock.release()
        locked = false
        try? log?.close()
        log = nil
        let completion = termination
        termination = nil
        completion?()
    }

    private enum LaunchError: Error { case missingCore }
}

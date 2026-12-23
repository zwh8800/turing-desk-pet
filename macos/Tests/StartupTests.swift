import Darwin
import Foundation

@MainActor
struct StartupTests {
    @MainActor
    private final class Query {
        var calls = 0
        var returned = 0
        var waiting: [CheckedContinuation<Int32, Never>] = []

        func run(_ arguments: [String]) async -> Int32 {
            precondition(arguments == ["print", "gui/\(getuid())/\(LegacyMigration.label)"])
            calls += 1
            let result = await withCheckedContinuation { waiting.append($0) }
            returned += 1
            return result
        }

        func resolve(_ result: Int32) { waiting.removeFirst().resume(returning: result) }
    }

    private static func waitFor(_ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now.advanced(by: .seconds(5))
        while !condition() {
            precondition(ContinuousClock.now < deadline, "启动保护测试超时")
            try await Task.sleep(for: .milliseconds(10))
        }
    }

    private static func plist(_ home: URL) -> URL {
        home.appendingPathComponent("Library/LaunchAgents/\(LegacyMigration.label).plist")
    }

    private static func assertNoCore(_ app: CoreSupervisor) {
        for name in ["native-app.lock", "petd.sock"] {
            precondition(!FileManager.default.fileExists(atPath: app.configuration.directory.appendingPathComponent(name).path), "拒绝启动前已取得锁或创建 socket")
        }
    }

    private static func stop(_ app: CoreSupervisor) {
        var finished = false
        app.terminate { finished = true }
        precondition(finished && app.state == .stopped)
    }

    static func run() async throws {
        precondition(!FileManager.default.fileExists(atPath: Bundle.main.resourceURL!.appendingPathComponent("pet-core/pet-core").path), "正常模式专项必须使用不含核心的测试包")
        let root = URL(fileURLWithPath: "/private/tmp/turing-start-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: root) }

        let defaults = UserDefaults.standard
        let previousOnboarding = defaults.object(forKey: "onboardingFinished")
        defaults.set(false, forKey: "onboardingFinished")
        defer {
            if let previousOnboarding {
                defaults.set(previousOnboarding, forKey: "onboardingFinished")
            } else {
                defaults.removeObject(forKey: "onboardingFinished")
            }
        }
        let onboarding = CoreSupervisor(arguments: ["startup-tests"], home: root.appendingPathComponent("onboarding"), legacyRunner: { _ in
            preconditionFailure("设置窗口测试不应启动旧服务查询")
        })
        let settings = SettingsWindowController(supervisor: onboarding)
        settings.open()
        precondition(defaults.bool(forKey: "onboardingFinished"), "打开设置后仍未记录引导已展示，后续启动会再次自动弹出")
        precondition(settings.window?.level == .normal, "设置窗口不应浮动在其他应用窗口之上")
        settings.close()
        print("设置窗口首次打开后记录引导已展示，后续启动不再自动弹出；窗口层级为普通窗口")

        var calls = 0
        let loaded = CoreSupervisor(arguments: ["startup-tests"], home: root.appendingPathComponent("loaded"), legacyRunner: { arguments in
            precondition(arguments == ["print", "gui/\(getuid())/\(LegacyMigration.label)"])
            calls += 1
            return 0
        })
        loaded.start()
        try await waitFor { loaded.state != .starting }
        precondition(loaded.state == .conflict && calls == 1, "旧 Label 仍加载且无 plist 时没有阻止核心启动")
        assertNoCore(loaded)
        loaded.restart()
        try await waitFor { calls == 2 && loaded.state == .conflict }
        assertNoCore(loaded)
        stop(loaded)

        for result: Int32 in [113, 112, 1, 15, -1] {
            var queries = 0
            let app = CoreSupervisor(arguments: ["startup-tests"], home: root.appendingPathComponent("status-\(result)"), legacyRunner: { _ in
                queries += 1
                return result
            })
            app.start()
            precondition(app.state == .starting)
            try await waitFor { app.state != .starting }
            precondition(app.state == .failed && queries == 1)
            if result == 113 {
                precondition(app.detail.contains("缺少核心"), "明确不存在的旧 Label 未允许继续检查包内核心")
            } else {
                precondition(!app.detail.contains("缺少核心"), "无法查询旧 Label 却允许启动核心")
                assertNoCore(app)
                try await Task.sleep(for: .milliseconds(1100))
                precondition(queries == 1 && app.state == .failed, "旧服务状态不明时自动重试")
            }
            stop(app)
        }

        for cancelled in [false, true] {
            let app = CoreSupervisor(arguments: ["startup-tests"], home: root.appendingPathComponent("error-\(cancelled)"), legacyRunner: { _ in
                if cancelled { throw CancellationError() }
                throw HookInstaller.Failure.unavailable
            })
            app.start()
            try await waitFor { app.state != .starting }
            precondition(app.state == .failed && !app.detail.contains("缺少核心"))
            assertNoCore(app)
            stop(app)
        }

        for symlink in [false, true] {
            let home = root.appendingPathComponent("plist-\(symlink)")
            let definition = plist(home)
            try FileManager.default.createDirectory(at: definition.deletingLastPathComponent(), withIntermediateDirectories: true)
            if symlink {
                try FileManager.default.createSymbolicLink(at: definition, withDestinationURL: home.appendingPathComponent("missing"))
            } else { try Data("invalid definition".utf8).write(to: definition) }
            let app = CoreSupervisor(arguments: ["startup-tests"], home: home, legacyRunner: { _ in
                preconditionFailure("已存在旧定义时仍查询 launchd")
            })
            app.start()
            precondition(app.state == .conflict)
            assertNoCore(app)
            stop(app)
        }

        let changedHome = root.appendingPathComponent("changed")
        let changed = CoreSupervisor(arguments: ["startup-tests"], home: changedHome, legacyRunner: { _ in
            try HookInstaller.atomicWrite(Data("new definition".utf8), to: plist(changedHome), expected: nil, limit: 4096)
            return 113
        })
        changed.start()
        try await waitFor { changed.state != .starting }
        precondition(changed.state == .conflict, "查询期间新增的旧定义未被复核")
        assertNoCore(changed)
        stop(changed)

        let query = Query()
        let pending = CoreSupervisor(arguments: ["startup-tests"], home: root.appendingPathComponent("pending"), legacyRunner: query.run)
        pending.start()
        pending.start()
        pending.restart()
        try await waitFor { query.calls == 1 }
        precondition(pending.state == .starting && !pending.canRestart)
        assertNoCore(pending)
        try await pending.stopForMigration()
        precondition(pending.state == .stopped)
        pending.start()
        try await waitFor { query.calls == 2 }
        query.resolve(113)
        try await waitFor { query.returned == 1 }
        try await Task.sleep(for: .milliseconds(50))
        precondition(pending.state == .starting, "旧查询结果覆盖了新的启动")
        assertNoCore(pending)
        query.resolve(0)
        try await waitFor { pending.state == .conflict }
        assertNoCore(pending)
        stop(pending)

        let terminatingQuery = Query()
        let terminating = CoreSupervisor(arguments: ["startup-tests"], home: root.appendingPathComponent("terminating"), legacyRunner: terminatingQuery.run)
        terminating.start()
        try await waitFor { terminatingQuery.calls == 1 }
        stop(terminating)
        terminatingQuery.resolve(113)
        try await waitFor { terminatingQuery.returned == 1 }
        try await Task.sleep(for: .milliseconds(50))
        precondition(terminating.state == .stopped)
        assertNoCore(terminating)
        terminating.start()
        precondition(terminating.state == .stopped && terminatingQuery.calls == 1)

        let preview = root.appendingPathComponent("preview")
        let offline = CoreSupervisor(arguments: ["startup-tests", "--preview-output", preview.path], home: root, legacyRunner: { _ in
            preconditionFailure("离线预览查询了 launchd")
        })
        offline.start()
        precondition(offline.state == .failed && offline.detail.contains("缺少核心"))
        stop(offline)
        print("正常启动只读 Label 检查、定义复核、错误拒绝、重复启动、取消与迟到结果保护通过；测试包不含核心，未打开 USB 或改变真实服务")
    }
}

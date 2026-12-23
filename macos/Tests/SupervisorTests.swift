import AppKit
import Combine
import Darwin
import Foundation
import UniformTypeIdentifiers
import Vision

@main
@MainActor
struct SupervisorTests {
    static func waitFor(line: UInt = #line, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(30)
        while !condition() {
            precondition(Date() < deadline, "未在期限内满足测试条件", line: line)
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }

    static func accessibilityText(_ root: Any) -> [String] {
        var visited = Set<ObjectIdentifier>()
        func visit(_ root: Any) -> [String] {
            guard let object = root as? NSObject, visited.count < 5000,
                  visited.insert(ObjectIdentifier(object)).inserted else { return [] }
            func value(_ name: String) -> Any? {
                let selector = NSSelectorFromString(name)
                return object.responds(to: selector) ? object.perform(selector)?.takeUnretainedValue() : nil
            }
            let text = ["accessibilityTitle", "accessibilityLabel", "accessibilityValue"].compactMap { value($0) as? String }
            let children = (value("accessibilityChildren") as? [Any] ?? []) + ((object as? NSView)?.subviews ?? [])
            return text + children.flatMap(visit)
        }
        return visit(root)
    }

    static func recognizedText(_ bitmap: NSBitmapImageRep) throws -> [String] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        try VNImageRequestHandler(cgImage: bitmap.cgImage!, options: [:]).perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    static func testSettingsPages(_ controller: SettingsWindowController) async throws {
        let window = controller.window!
        let accessibilityWindow = window.contentView!
        let output = URL(fileURLWithPath: "build/settings-previews", isDirectory: true)
        try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let headings: [SettingsPage: String] = [.welcome: "欢迎使用 Turing 桌宠", .overview: "运行状态", .screen: "显示",
            .pet: "已安装桌宠", .weather: "天气与城市", .agents: "宿主检测", .general: "登录时打开",
            .migration: "旧版服务检测", .diagnostics: "运行诊断"]
        for (appearance, size) in [(NSAppearance.Name.aqua, NSSize(width: 860, height: 620)),
                                   (.darkAqua, NSSize(width: 680, height: 480))] {
            window.appearance = NSAppearance(named: appearance)
            window.setFrame(NSRect(origin: window.frame.origin, size: size), display: true)
            precondition(window.frame.size == size)
            for (index, page) in SettingsPage.allCases.enumerated() {
                let number = String(index + 1)
                let event = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                    characters: number, charactersIgnoringModifiers: number, isARepeat: false, keyCode: 0)!
                precondition(window.performKeyEquivalent(with: event), "页面快捷键未处理")
                try await Task.sleep(nanoseconds: 300_000_000)
                let view = window.contentView!
                view.layoutSubtreeIfNeeded()
                let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
                view.cacheDisplay(in: view.bounds, to: bitmap)
                precondition(bitmap.pixelsWide > 0 && bitmap.pixelsHigh > 0)
                let data = bitmap.representation(using: .png, properties: [:])!
                let path = output.appendingPathComponent("\(appearance == .aqua ? "light" : "dark")-\(index + 1).png")
                try data.write(to: path, options: .atomic)
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
                let rendered = try recognizedText(bitmap).map { $0.filter { !$0.isWhitespace } }
                let heading = headings[page]!.filter { !$0.isWhitespace }
                precondition(rendered.contains(heading), "实际渲染缺少页面标题：\(page.rawValue)，识别结果：\(rendered)")
                if ProcessInfo.processInfo.environment["TURING_TEST_AX"] == "1" {
                    try await waitFor { accessibilityText(accessibilityWindow).contains(headings[page]!) }
                }
            }
        }
        window.appearance = nil
        print("九页 ⌘1–⌘9 导航、实际渲染标题、深浅色与最小窗口内容渲染通过")
        if ProcessInfo.processInfo.environment["TURING_TEST_AX"] != "1" {
            print("完整无障碍树未验收；TURING_TEST_AX=1 保留九页无障碍标题断言，未模拟系统鼠标 / VoiceOver")
        }
    }

    static func testPreviewButton(_ controller: SettingsWindowController, supervisor: CoreSupervisor) async throws {
        controller.open()
        let window = controller.window!
        window.setFrame(NSRect(origin: window.frame.origin, size: NSSize(width: 860, height: 620)), display: true)
        let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "4", charactersIgnoringModifiers: "4", isARepeat: false, keyCode: 21)!
        precondition(window.performKeyEquivalent(with: page))
        try await Task.sleep(nanoseconds: 300_000_000)
        let view = window.contentView!
        view.layoutSubtreeIfNeeded()
        let topBitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: topBitmap)
        try topBitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "build/native-pet-page.png"))
        for scroll in views(view).compactMap({ $0 as? NSScrollView }) {
            if let document = scroll.documentView, document.bounds.width > 300 {
                let y = document.isFlipped ? document.bounds.maxY - 1 : document.bounds.minY
                document.scrollToVisible(NSRect(x: 0, y: y, width: 1, height: 1))
            }
        }
        try await Task.sleep(nanoseconds: 300_000_000)
        let before = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: before)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        try VNImageRequestHandler(cgImage: before.cgImage!, options: [:]).perform([request])
        guard let title = request.results?.compactMap({ $0.topCandidates(1).first }).first(where: { $0.string.contains("生成预览") }),
              let range = title.string.range(of: "生成预览"), let rectangle = try title.boundingBox(for: range)?.boundingBox else {
            let labels = try recognizedText(before)
            preconditionFailure("桌宠页缺少可见的生成预览按钮：\(labels)")
        }
        // 锁屏或后台运行（无法成为按键窗口）时，系统会吞掉首次点按；这不算功能失败，如实跳过点按验收。
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        let activationDeadline = Date().addingTimeInterval(2)
        while !window.isKeyWindow && Date() < activationDeadline { try await Task.sleep(nanoseconds: 100_000_000) }
        guard window.isKeyWindow else {
            controller.close()
            print("桌宠页已渲染出预览按钮与形象卡片，但桌面锁屏或未获焦点，跳过真实点按验收；解锁后重跑可补齐")
            return
        }
        let point = NSPoint(x: view.bounds.minX + rectangle.midX * view.bounds.width,
                            y: view.isFlipped ? view.bounds.maxY - rectangle.midY * view.bounds.height : view.bounds.minY + rectangle.midY * view.bounds.height)
        let location = view.convert(point, to: nil)
        let configuration = supervisor.configuration.desired
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            NSApp.postEvent(NSEvent.mouseEvent(with: type, location: location, modifierFlags: [],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                eventNumber: 0, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0)!, atStart: false)
        }
        try await Task.sleep(nanoseconds: 500_000_000)
        let afterClick = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: afterClick)
        try afterClick.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "build/native-hidpi-preview-after-click.png"))
        try await waitFor {
            view.layoutSubtreeIfNeeded()
            for scroll in views(view).compactMap({ $0 as? NSScrollView }) {
                if let document = scroll.documentView, document.bounds.width > 300 {
                    let y = document.isFlipped ? document.bounds.maxY - 1 : document.bounds.minY
                    document.scrollToVisible(NSRect(x: 0, y: y, width: 1, height: 1))
                }
            }
            let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
            view.cacheDisplay(in: view.bounds, to: bitmap)
            return (try? recognizedText(bitmap).joined())?.contains("休息中") == true
        }
        precondition(supervisor.configuration.desired == configuration && supervisor.state == .running)
        let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: bitmap)
        try bitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "build/native-hidpi-preview-ui.png"))
        controller.close()
        print("桌宠页真实生成预览按钮与画面内容通过；窗口 backingScaleFactor \(window.backingScaleFactor)，未模拟全局鼠标 / VoiceOver")
    }

    static func views(_ root: NSView) -> [NSView] { [root] + root.subviews.flatMap(views) }

    static func switchWithSpace(_ toggle: NSSwitch, in window: NSWindow) {
        precondition(window.makeFirstResponder(toggle), "原生开关未接受键盘焦点")
        for type in [NSEvent.EventType.keyDown, .keyUp] {
            NSApp.postEvent(NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                characters: " ", charactersIgnoringModifiers: " ", isARepeat: false, keyCode: 49)!, atStart: false)
        }
    }

    static func testScreenKeyboard(_ controller: SettingsWindowController, supervisor: CoreSupervisor) async throws {
        let window = controller.window!
        controller.open()
        window.setFrame(NSRect(origin: window.frame.origin, size: NSSize(width: 860, height: 620)), display: true)
        let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "3", charactersIgnoringModifiers: "3", isARepeat: false, keyCode: 20)!
        precondition(window.performKeyEquivalent(with: page))
        try await Task.sleep(nanoseconds: 300_000_000)
        let sliders = views(window.contentView!).compactMap { $0 as? NSSlider }
        precondition(sliders.count == 1, "屏幕页应有一个原生亮度滑块")
        let slider = sliders[0]
        func brightness() -> Int {
            Int(((slider.doubleValue - slider.minValue) / (slider.maxValue - slider.minValue) * 100).rounded())
        }
        print("原生亮度滑块：范围 \(slider.minValue)...\(slider.maxValue)，值 \(slider.doubleValue)，配置 \(supervisor.configuration.desired.brightness)")
        try await waitFor { brightness() == supervisor.configuration.desired.brightness && slider.isEnabled }
        precondition(window.makeFirstResponder(slider), "亮度滑块未接受键盘焦点")
        func arrow(_ right: Bool) {
            let character = String(UnicodeScalar(right ? NSRightArrowFunctionKey : NSLeftArrowFunctionKey)!)
            for type in [NSEvent.EventType.keyDown, .keyUp] {
                let event = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                    characters: character, charactersIgnoringModifiers: character, isARepeat: false,
                    keyCode: right ? 124 : 123)!
                NSApp.postEvent(event, atStart: false)
            }
        }
        for (initial, right, expected) in [(25, true, 26), (26, false, 25), (0, false, 0),
                                          (0, true, 1), (100, true, 100), (100, false, 99)] {
            try await supervisor.applyConfiguration { $0.brightness = initial }
            try await waitFor { !supervisor.applyingConfiguration && slider.isEnabled && brightness() == initial
                && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
            let revision = supervisor.configuration.desired.revision
            precondition(window.makeFirstResponder(slider))
            arrow(right)
            try await Task.sleep(nanoseconds: 300_000_000)
            print("亮度方向键：\(initial) → \(brightness())，期望 \(expected)，已保存 \(supervisor.configuration.desired.brightness)")
            try await waitFor { brightness() == expected }
            try await waitFor { supervisor.configuration.desired.brightness == expected && !supervisor.applyingConfiguration
                && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
            precondition(supervisor.configuration.desired.revision == revision + (initial == expected ? 0 : 1))
            precondition(ConfigurationStore(directory: supervisor.previewDirectory!).desired == supervisor.configuration.desired)
            precondition(window.firstResponder === slider, "保存亮度不应移走滑块焦点")
        }
        try await supervisor.applyConfiguration { $0.brightness = 25 }
        try await waitFor { brightness() == 25 && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
        var revision = supervisor.configuration.desired.revision
        precondition(window.makeFirstResponder(slider))
        for _ in 0..<10 { arrow(true) }
        try await Task.sleep(nanoseconds: 300_000_000)
        print("连续亮度方向键：25 → \(brightness())，已保存 \(supervisor.configuration.desired.brightness)，revision \(revision) → \(supervisor.configuration.desired.revision)")
        try await waitFor { brightness() == 35 && supervisor.configuration.desired.brightness == 35
            && !supervisor.applyingConfiguration && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
        precondition(supervisor.configuration.desired.revision == revision + 1, "连续方向键应合并保存最新亮度")
        revision = supervisor.configuration.desired.revision
        print("连续调整合并已显示；继续验证并行配置")
        var keyWhileApplying = false
        let monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            if event.keyCode == 123 && supervisor.applyingConfiguration {
                keyWhileApplying = true
                precondition(slider.isEnabled && window.firstResponder === slider)
            }
            return event
        }!
        defer { NSEvent.removeMonitor(monitor) }
        let updating = Task {
            try await supervisor.applyConfiguration {
                $0.animation = true
                for _ in 0..<10 { arrow(false) }
            }
        }
        try await updating.value
        try await waitFor { brightness() == 25 && supervisor.configuration.desired.brightness == 25
            && !supervisor.applyingConfiguration && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
        precondition(supervisor.configuration.desired.revision == revision + 2)
        precondition(keyWhileApplying, "未在其他配置生效前实际处理方向键")
        precondition(supervisor.configuration.desired.animation)
        print("其他配置应用期间的方向键与最新亮度保存通过")
        revision = supervisor.configuration.desired.revision
        supervisor.updateBrightness(25)
        supervisor.updateBrightness(75)
        try await waitFor { brightness() == 75 && supervisor.configuration.desired.brightness == 75
            && !supervisor.applyingConfiguration && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
        precondition(supervisor.configuration.desired.revision == revision + 1)
        precondition(ConfigurationStore(directory: supervisor.previewDirectory!).desired == supervisor.configuration.desired)
        try await Task.sleep(nanoseconds: 300_000_000)
        let view = window.contentView!
        view.layoutSubtreeIfNeeded()
        let toggles = views(view).compactMap { $0 as? NSSwitch }
        precondition(toggles.count == 3 && toggles.allSatisfy { $0.state == .on }, "原生屏幕开关与已保存配置不一致")
        let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: bitmap)
        let path = URL(fileURLWithPath: "build/native-screen-keyboard.png")
        try bitmap.representation(using: .png, properties: [:])!.write(to: path, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
        var changed = Set<WritableKeyPath<AppConfiguration, Bool>>()
        let paths: [WritableKeyPath<AppConfiguration, Bool>] = [\.followSleep, \.animation, \.showTitles]
        for toggle in toggles {
            for expectedState in [NSControl.StateValue.off, .on] {
                let before = supervisor.configuration.desired
                try await waitFor { toggle.isEnabled && toggle.state != expectedState }
                switchWithSpace(toggle, in: window)
                try await waitFor { !supervisor.applyingConfiguration && toggle.state == expectedState
                    && supervisor.configuration.desired.revision > before.revision
                    && supervisor.snapshot?.displayedRevision == supervisor.configuration.desired.revision }
                let after = supervisor.configuration.desired
                precondition(after.revision == before.revision + 1)
                let changedPaths = paths.filter { before[keyPath: $0] != after[keyPath: $0] }
                precondition(changedPaths.count == 1 && after[keyPath: changedPaths[0]] == (expectedState == .on))
                if expectedState == .off { precondition(changed.insert(changedPaths[0]).inserted) }
                precondition(ConfigurationStore(directory: supervisor.previewDirectory!).desired == after)
            }
        }
        precondition(changed.count == paths.count)
        precondition(window.makeFirstResponder(slider))
        controller.close()
        precondition(window.firstResponder !== slider && supervisor.state == .running)
        print("屏幕页原生滑块方向键、0/100 边界、焦点保留、连续调整合并、在途配置后应用最新亮度、共享预设通道与持久化通过；三个原生开关空格键往返与配置持久化通过；未模拟全局键鼠 / VoiceOver")
    }

    static func testLocalPickerCancellation(_ controller: SettingsWindowController, supervisor: CoreSupervisor) async throws {
        let window = controller.window!
        controller.open()
        defer { controller.close() }
        let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "4", charactersIgnoringModifiers: "4", isARepeat: false, keyCode: 21)!
        precondition(window.performKeyEquivalent(with: page))
        let open = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "o", charactersIgnoringModifiers: "o", isARepeat: false, keyCode: 31)!
        func picker() -> NSOpenPanel? {
            NSApp.windows.compactMap { $0 as? NSOpenPanel }.first { $0.isVisible && $0.prompt == "导入桌宠" }
        }
        let configuration = supervisor.configuration
        let before = configuration.desired
        let beforeFile = try Data(contentsOf: configuration.url)
        let libraryRoot = supervisor.library.root.path
        let beforeEntries = try FileManager.default.contentsOfDirectory(atPath: libraryRoot).sorted()
        let beforePets = supervisor.library.pets.map(\.id)
        for _ in 0..<2 {
            try await waitFor { window.performKeyEquivalent(with: open) }
            try await waitFor { picker() != nil }
            let panel = picker()!
            precondition(panel.canChooseDirectories && panel.canChooseFiles && !panel.allowsMultipleSelection)
            precondition(Set(panel.allowedContentTypes) == Set([.json, .zip]))
            panel.cancel(nil)
            try await waitFor { !panel.isVisible && picker() == nil }
            precondition(supervisor.state == .running && configuration.desired == before)
            let afterFile = try Data(contentsOf: configuration.url)
            let afterEntries = try FileManager.default.contentsOfDirectory(atPath: libraryRoot).sorted()
            precondition(afterFile == beforeFile && afterEntries == beforeEntries && supervisor.library.pets.map(\.id) == beforePets)
        }
        print("桌宠页原生文件选择器可打开、取消并再次打开；目录与 JSON/ZIP 单选策略正确，取消未改变配置或素材库")
    }

    static func testWeatherKeyboard(_ controller: SettingsWindowController, supervisor: CoreSupervisor) async throws {
        let city = WeatherCity(id: 42, name: "测试城市", admin: "", country: "", latitude: 35.25, longitude: 120.5)
        try await supervisor.applyConfiguration { $0.weatherCity = city }
        let window = controller.window!
        controller.open()
        defer { controller.close() }
        let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "5", charactersIgnoringModifiers: "5", isARepeat: false, keyCode: 23)!
        precondition(window.performKeyEquivalent(with: page))
        let view = window.contentView!
        func toggles() -> [NSSwitch] { views(view).compactMap { $0 as? NSSwitch } }
        try await waitFor { toggles().count == 1 }
        let toggle = toggles()[0]
        for (index, enabled) in [false, true, false].enumerated() {
            let expectedState: NSControl.StateValue = enabled ? .on : .off
            try await waitFor { toggle.isEnabled && toggle.state != expectedState }
            var expected = supervisor.configuration.desired
            expected.weatherEnabled = enabled
            expected.revision += 1
            switchWithSpace(toggle, in: window)
            try await waitFor { !supervisor.applyingConfiguration && toggle.isEnabled && toggle.state == expectedState
                && supervisor.configuration.desired == expected && supervisor.snapshot?.displayedRevision == expected.revision
                && supervisor.snapshot?.weather?.status == (enabled ? "unknown" : "disabled") }
            let directory = supervisor.previewDirectory!
            precondition(ConfigurationStore(directory: directory).desired == expected && expected.weatherCity == city)
            precondition(!FileManager.default.fileExists(atPath: directory.appendingPathComponent("weather.json").path))
            try await Task.sleep(nanoseconds: 300_000_000)
            view.layoutSubtreeIfNeeded()
            let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
            view.cacheDisplay(in: view.bounds, to: bitmap)
            let path = URL(fileURLWithPath: "build/settings-previews/weather-switch-\(index + 1).png")
            try bitmap.representation(using: .png, properties: [:])!.write(to: path, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
            let rendered = try recognizedText(bitmap).map { $0.filter { !$0.isWhitespace } }.joined(separator: "\n")
            let statusText = enabled ? "离线预览" : "已关闭"
            precondition(rendered.contains(city.name) && rendered.contains(statusText), "天气页未渲染已保存城市或状态：\(rendered)")
        }
        print("天气页原生开关空格键往返通过：保留自定义城市，配置与已显示 revision 一致，假屏未联网或写天气缓存")
    }

    static func testBlockedConfigurationUI() async throws {
        let manager = FileManager.default
        let output = URL(fileURLWithPath: "build/settings-previews", isDirectory: true)
        for (name, contents) in [("malformed", "{\"schemaVersion\":1,"), ("future", "{\"schemaVersion\":99,\"brightness\":25}")] {
            let directory = manager.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
            try manager.createDirectory(at: directory, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
            defer { try? manager.removeItem(at: directory) }
            let file = directory.appendingPathComponent("config.json")
            let original = Data(contents.utf8)
            try original.write(to: file, options: .atomic)
            try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)

            let app = CoreSupervisor(arguments: ["native-tests", "--preview-output", directory.path])
            let controller = SettingsWindowController(supervisor: app)
            app.start()
            try await waitFor { app.state == .running && app.screenText == "离线预览" && app.snapshot?.displayedRevision == 0 }
            precondition(app.configuration.blocked && app.configuration.desired == AppConfiguration())
            controller.open()
            let window = controller.window!
            let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                characters: "3", charactersIgnoringModifiers: "3", isARepeat: false, keyCode: 20)!
            precondition(window.performKeyEquivalent(with: page))
            let root = window.contentView!
            try await waitFor {
                let controls = views(root)
                let sliders = controls.compactMap { $0 as? NSSlider }
                let switches = controls.compactMap { $0 as? NSSwitch }
                return sliders.count == 1 && !sliders[0].isEnabled && switches.count == 3 && switches.allSatisfy { !$0.isEnabled }
            }
            root.layoutSubtreeIfNeeded()
            let bitmap = root.bitmapImageRepForCachingDisplay(in: root.bounds)!
            root.cacheDisplay(in: root.bounds, to: bitmap)
            let rendered = try recognizedText(bitmap).joined().filter { !$0.isWhitespace && !$0.isPunctuation }
            precondition(rendered.contains("配置无法读取") && rendered.contains("未作修改") && !rendered.contains("已生效"), rendered)
            precondition(app.configurationStateText == "使用默认设置（原配置未加载）", app.configurationStateText)
            let screenshot = output.appendingPathComponent("config-blocked-\(name).png")
            try bitmap.representation(using: .png, properties: [:])!.write(to: screenshot, options: .atomic)
            try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: screenshot.path)

            do {
                try await app.applyConfiguration { $0.brightness = 25 }
                preconditionFailure("受保护的配置可以被覆盖")
            } catch CoreSupervisor.ControlError.unavailable {}
            controller.close()
            var stopped = false
            app.terminate { stopped = true }
            try await waitFor { stopped && app.state == .stopped }
            let saved = try Data(contentsOf: file)
            let attributes = try manager.attributesOfItem(atPath: file.path)
            precondition(saved == original && (attributes[.posixPermissions] as? NSNumber)?.intValue == 0o600)
            precondition(!manager.fileExists(atPath: directory.appendingPathComponent("petd.sock").path))
        }
        print("实际设置窗口确认损坏 JSON / 未知版本提示、亮度和三个开关不可写；核心用默认配置出图，退出后原文件和权限未变")
    }

    static func testInterruptedConfiguration(in directory: URL, crash: Bool) async throws {
        let app = CoreSupervisor(arguments: ["native-tests", "--preview-output", directory.path])
        var saved = AppConfiguration()
        saved.revision = 1
        saved.brightness = 73
        saved.animation = false
        saved.weatherEnabled = false
        let starting = crash ? AppConfiguration() : saved
        precondition(app.configuration.desired == starting && !app.configuration.blocked)
        app.start()
        try await waitFor { app.state == .running && app.screenText == "离线预览"
            && app.snapshot?.activeRevision == starting.revision && app.snapshot?.displayedRevision == starting.revision
            && app.snapshot?.weather?.status == (starting.weatherEnabled ? "unknown" : "disabled") }
        if crash {
            print("ready")
            precondition(readLine() == "save")
            let onSave = app.configuration.$desired.dropFirst().sink { settings in
                precondition(settings == saved && ConfigurationStore(directory: directory).desired == saved)
                precondition(app.snapshot?.activeRevision == 0 && app.snapshot?.displayedRevision == 0)
                print("保存完成，核心仍在 revision 0；测试进程立即退出")
                Darwin._exit(42)
            }
            defer { onSave.cancel() }
            try await app.applyConfiguration {
                $0.brightness = saved.brightness
                $0.animation = saved.animation
                $0.weatherEnabled = saved.weatherEnabled
            }
            preconditionFailure("测试未在保存提交与发送应用命令之间退出")
        }

        precondition(app.configurationStateText == "已生效")
        var stopped = false
        app.terminate { stopped = true }
        try await waitFor { stopped && app.state == .stopped }
        precondition(!FileManager.default.fileExists(atPath: directory.appendingPathComponent("petd.sock").path))
        print("新测试进程读回 revision 1；真实打包核心已应用、显示并正常退出")
    }

    static func main() {
        setbuf(stdout, nil)
        NSApplication.shared.setActivationPolicy(.accessory)
        Task { @MainActor in
            do {
                let arguments = CommandLine.arguments
                if arguments.count == 3, ["--crash-after-save", "--resume-after-save"].contains(arguments[1]) {
                    let directory = URL(fileURLWithPath: arguments[2], isDirectory: true)
                    try await testInterruptedConfiguration(in: directory, crash: arguments[1] == "--crash-after-save")
                } else if arguments.contains("--startup-tests") {
                    try await StartupTests.run()
                } else { try await runTests() }
                exit(0)
            } catch { print("原生 App 测试失败：\(error)"); exit(1) }
        }
        NSApplication.shared.run()
    }

    static func runTests() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        NSApplication.shared.setActivationPolicy(.accessory)
        let arguments = ["native-tests", "--preview-output", directory.path]
        let first = CoreSupervisor(arguments: arguments)
        let settingsWindow = SettingsWindowController(supervisor: first)
        first.start()
        try await waitFor { first.state == .running && first.screenText == "离线预览" }
        let socket = directory.appendingPathComponent("petd.sock")
        precondition(FileManager.default.fileExists(atPath: socket.path))

        settingsWindow.open()
        try await Task.sleep(nanoseconds: 500_000_000)
        let view = settingsWindow.window!.contentView!
        view.layoutSubtreeIfNeeded()
        let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: bitmap)
        let image = bitmap.representation(using: .png, properties: [:])!
        try image.write(to: URL(fileURLWithPath: "build/native-settings.png"))
        precondition(settingsWindow.window!.isVisible)
        print("原生配置窗口已显示并渲染；完整鼠标与键盘操作仍待人工或已授权 UI 自动化验收")
        try await testSettingsPages(settingsWindow)
        settingsWindow.close()
        precondition(first.state == .running)

        let second = CoreSupervisor(arguments: arguments)
        second.start()
        precondition(second.state == .conflict)
        precondition(first.state == .running)
        var secondStopped = false
        second.terminate { secondStopped = true }
        precondition(secondStopped)

        let bad = AppConfiguration().wire.merging(["brightness": 101]) { _, value in value }
        do {
            _ = try await first.request("validate_config", fields: ["config": bad])
            preconditionFailure("无效配置被接受")
        } catch CoreSupervisor.ControlError.rejected {}
        precondition(first.state == .running)
        first.updateConfiguration { $0.brightness = 25; $0.animation = false }
        try await waitFor { !first.applyingConfiguration && first.snapshot?.displayedRevision == 1 }
        precondition(first.configuration.desired.revision == 1)
        precondition(first.configuration.desired.brightness == 25)
        let persisted = ConfigurationStore(directory: directory)
        precondition(persisted.desired == first.configuration.desired)
        try await testScreenKeyboard(settingsWindow, supervisor: first)
        _ = try await first.request("pause")
        try await waitFor { first.snapshot?.paused == true && first.screenText == "已暂停" }
        _ = try await first.request("resume")
        try await waitFor { first.snapshot?.paused == false && first.screenText == "离线预览" }
        let preview = try await first.makePreview(scene: "failed")
        let standardBitmap = NSBitmapImageRep(data: try Data(contentsOf: preview))!
        precondition(standardBitmap.pixelsWide == 480 && standardBitmap.pixelsHigh == 320)
        try Data(contentsOf: preview).write(to: URL(fileURLWithPath: "build/native-preview-1x.png"))
        try FileManager.default.removeItem(at: preview)
        let configurationBeforePreview = first.configuration.desired
        let sceneBeforePreview = first.snapshot?.scene
        for scene in ["idle", "working", "waiting", "done", "failed"] {
            let highResolution = try await first.makePreview(scene: scene, scale: 2)
            let bitmap = NSBitmapImageRep(data: try Data(contentsOf: highResolution))!
            precondition(bitmap.pixelsWide == 960 && bitmap.pixelsHigh == 640)
            if scene == "failed" {
                try Data(contentsOf: highResolution).write(to: URL(fileURLWithPath: "build/native-preview-2x.png"))
            }
            try FileManager.default.removeItem(at: highResolution)
        }
        do {
            _ = try await first.makePreview(scene: "idle", scale: 3)
            preconditionFailure("无效预览倍率被接受")
        } catch CoreSupervisor.ControlError.rejected {}
        precondition(first.configuration.desired == configurationBeforePreview)
        precondition(first.snapshot?.scene.kind == sceneBeforePreview?.kind
                     && first.snapshot?.scene.source == sceneBeforePreview?.source)
        let screenBitmap = NSBitmapImageRep(data: try Data(contentsOf: directory.appendingPathComponent("screen.png")))!
        precondition(screenBitmap.pixelsWide == 480 && screenBitmap.pixelsHigh == 320)
        print("五态 HiDPI 预览 960×640、无效倍率拒绝、配置与状态不变，假屏仍为 480×320")
        try await testPreviewButton(settingsWindow, supervisor: first)
        try testCatalogAndWeatherContracts()
        try await testCatalogThumbnailCache()
        try testDSHPluginPreparation(directory: directory)
        try await testManagedMaterialLibrary(supervisor: first, directory: directory)
        try await testLocalPickerCancellation(settingsWindow, supervisor: first)
        if ProcessInfo.processInfo.environment["TURING_TEST_PETDEX"] == "1" {
            await first.catalog.refresh()
            precondition(!first.catalog.pets.isEmpty, first.catalog.message)
            let candidate = first.catalog.pets[0]
            let desired = first.configuration.desired
            let thumbnail = try await first.library.preview(candidate) {
                try await first.makePreview(scene: "idle", pet: .path($0), thumbnail: true)
            }
            let thumbnailData = try PetLibrary.readFile(thumbnail, limit: 1024 * 1024)
            let thumbnailBitmap = NSBitmapImageRep(data: thumbnailData)!
            precondition(thumbnailBitmap.pixelsWide == 160 && thumbnailBitmap.pixelsHigh == 174)
            precondition(first.library.pets.isEmpty && first.configuration.desired == desired)
            try thumbnailData.write(to: URL(fileURLWithPath: "build/native-pet-thumbnail.png"))
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: "build/native-pet-thumbnail.png")
            try FileManager.default.removeItem(at: thumbnail)
            let cancelledPreview = Task {
                try await first.library.preview(candidate) { try await first.makePreview(scene: "idle", pet: .path($0), thumbnail: true) }
            }
            cancelledPreview.cancel()
            do { _ = try await cancelledPreview.value; preconditionFailure("取消预览没有失败") }
            catch is CancellationError {}
            let previewEntries = try FileManager.default.contentsOfDirectory(atPath: first.library.root.path)
            precondition(!previewEntries.contains { $0.hasPrefix(".import-") } && first.configuration.desired == desired)
            try await first.downloadPet(candidate)
            precondition(first.library.pets.count == 1)
            let downloadedPreview = try await first.makePreview(scene: "idle")
            precondition(NSImage(contentsOf: downloadedPreview) != nil)
            try await first.removePet(first.library.pets[0])
            let url = first.catalog.pets[0].petJsonUrl
            do { _ = try await SafeDownload.get(url, limit: 1); preconditionFailure("接受超出上限的响应") }
            catch SafeDownload.Failure.tooLarge {}
            let cancelled = Task { try await SafeDownload.get(url, limit: 256 * 1024) }
            cancelled.cancel()
            do { _ = try await cancelled.value; preconditionFailure("取消下载没有失败") }
            catch is CancellationError {}
            print("原生网络实测：Petdex 官方重定向、单项缩略图不安装、取消清理、下载、核心校验、预览、移除与响应上限通过")
        }
        try await testWeatherKeyboard(settingsWindow, supervisor: first)
        let beforeRestart = first.configuration.desired
        first.updateBrightness(10)
        first.restart()
        precondition(first.state == .stopping)
        try await waitFor { first.state == .running && first.screenText == "离线预览"
            && first.snapshot?.weather?.status == "disabled" && first.snapshot?.displayedRevision == beforeRestart.revision }
        precondition(FileManager.default.fileExists(atPath: socket.path))
        precondition(first.configuration.desired == beforeRestart && ConfigurationStore(directory: directory).desired == beforeRestart)
        var firstStopped = false
        first.terminate { firstStopped = true }
        try await waitFor { firstStopped }
        precondition(first.state == .stopped)
        precondition(!FileManager.default.fileExists(atPath: socket.path))
        let data = try Data(contentsOf: directory.appendingPathComponent("screen.json"))
        let state = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        precondition(state["powered"] as? Bool == false)
        precondition(state["connected"] as? Bool == false)
        print("Swift 真实打包核心与配置窗口：启动、校验、热更新、暂停恢复、预览、实例冲突、重启恢复、关屏与退出通过")
        try await testBlockedConfigurationUI()
    }
}

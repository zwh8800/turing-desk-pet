import AppKit
import Foundation
import Vision

@main
@MainActor
struct WeatherCityUI {
    struct Failed: Error, CustomStringConvertible { let description: String }

    static func wait<T>(_ name: String, seconds: TimeInterval = 8, _ condition: () -> T?) async throws -> T {
        let deadline = Date().addingTimeInterval(seconds)
        while true {
            if let value = condition() { return value }
            if Date() >= deadline { throw Failed(description: name) }
            try await Task.sleep(for: .milliseconds(35))
        }
    }

    static func objects(_ roots: [Any]) -> [NSObject] {
        var seen = Set<ObjectIdentifier>()
        func visit(_ item: Any) -> [NSObject] {
            guard let object = item as? NSObject, seen.count < 2500,
                  seen.insert(ObjectIdentifier(object)).inserted else { return [] }
            let childSelector = NSSelectorFromString("accessibilityChildren")
            let children = object.responds(to: childSelector) ? object.perform(childSelector)?.takeUnretainedValue() as? [Any] ?? [] : []
            return [object] + (children + ((object as? NSView)?.subviews ?? [])).flatMap(visit)
        }
        return roots.flatMap(visit)
    }

    static func texts(_ object: NSObject) -> [String] {
        ["accessibilityLabel", "accessibilityTitle", "accessibilityValue"].compactMap { name in
            let selector = NSSelectorFromString(name)
            return object.responds(to: selector) ? object.perform(selector)?.takeUnretainedValue() as? String : nil
        }
    }

    static func recognize(_ view: NSView, at path: URL? = nil) throws -> [(String, CGRect)] {
        view.layoutSubtreeIfNeeded()
        let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: bitmap)
        if let path { try bitmap.representation(using: .png, properties: [:])!.write(to: path, options: .atomic) }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        try VNImageRequestHandler(cgImage: bitmap.cgImage!, options: [:]).perform([request])
        var values: [(String, CGRect)] = []
        for observation in request.results ?? [] {
            guard let text = observation.topCandidates(1).first else { continue }
            values.append((text.string, observation.boundingBox))
            for word in ["查找候选城市", "选择此城市", "取消"] where text.string != word {
                if let range = text.string.range(of: word), let box = try text.boundingBox(for: range) {
                    values.append((word, box.boundingBox))
                    if word == "选择此城市", range.lowerBound != text.string.startIndex,
                       let label = try text.boundingBox(for: text.string.startIndex..<range.lowerBound) {
                        values.append((String(text.string[..<range.lowerBound]).trimmingCharacters(in: .whitespaces), label.boundingBox))
                    }
                }
            }
        }
        return values
    }

    static func click(_ location: CGRect, view: NSView, window: NSWindow) async throws {
        if !window.isKeyWindow || !NSApp.isActive {
            NSApp.activate(ignoringOtherApps: true)
            window.makeKeyAndOrderFront(nil)
            _ = try await wait("点击前未能重新激活自己的设置窗口") {
                NSApp.isActive && window.isKeyWindow ? true : nil
            }
            print("点击前重新激活自己的设置窗口")
        }
        let inView = NSPoint(x: view.bounds.minX + location.midX * view.bounds.width,
                             y: view.bounds.minY + (view.isFlipped ? 1 - location.midY : location.midY) * view.bounds.height)
        guard window.isKeyWindow, view.bounds.contains(inView) else {
            throw Failed(description: "事件前置条件不满足：窗口未成为键窗口或目标不在内容视图内")
        }
        let point = view.convert(inView, to: nil)
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            NSApp.postEvent(NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, eventNumber: 1, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0)!, atStart: false)
        }
    }

    static func normalized(_ text: String) -> String {
        text.filter { !$0.isWhitespace && !$0.isPunctuation && $0 != "·" }.lowercased()
    }

    static func drive(_ app: CoreSupervisor, root: URL) async throws {
        try await app.applyConfiguration { $0.weatherCity = WeatherCity(id: 42, name: "测试旧城市", admin: "", country: "", latitude: 35.25, longitude: 120.5) }
        let controller = SettingsWindowController(supervisor: app)
        controller.open()
        defer { controller.close() }
        let window = controller.window!
        window.setFrame(NSRect(origin: window.frame.origin, size: NSSize(width: 860, height: 820)), display: true)
        window.center()
        let view = window.contentView!
        NSApp.activate()
        window.makeKeyAndOrderFront(nil)
        _ = try await wait("LaunchServices 启动后 App 或设置窗口未处于激活状态") {
            NSApp.isActive && window.isKeyWindow ? true : nil
        }
        print("LaunchServices 测试 App 已激活，设置窗口是 AppKit 键窗口")
        let clicks = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .leftMouseUp]) { event in
            print("应用内事件：\(event.type.rawValue)，目标窗口匹配：\(event.windowNumber == window.windowNumber)")
            return event
        }
        defer { if let clicks { NSEvent.removeMonitor(clicks) } }
        let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "5", charactersIgnoringModifiers: "5", isARepeat: false, keyCode: 23)!
        guard window.performKeyEquivalent(with: page) else { throw Failed(description: "⌘5 未打开天气设置") }
        func nodes() -> [NSObject] { objects([window, view]) }
        func debug(_ nodes: [NSObject]) {
            for node in nodes {
                let labels = texts(node)
                if !labels.isEmpty || node is NSControl { print(type(of: node), labels, (node as? NSPopUpButton)?.itemTitles ?? []) }
            }
        }
        let file = app.configuration.url
        let initial = app.configuration.desired
        let initialBytes = try? Data(contentsOf: file)
        guard initial.weatherCity != nil && initial.weatherEnabled else { throw Failed(description: "隔离配置的城市初值无效") }
        do {
            let field = try await wait("未找到自定义城市文本框") {
                nodes().compactMap { $0 as? NSTextField }.first { $0.isEditable && $0.isEnabled }
            }
            func type(_ value: String) throws {
                guard window.makeFirstResponder(field), let editor = field.currentEditor() as? NSTextView else {
                    throw Failed(description: "城市名称文本框未接受输入焦点")
                }
                editor.insertText(value, replacementRange: NSRange(location: 0, length: editor.string.utf16.count))
                guard editor.string == value else { throw Failed(description: "公开测试城市名未进入文本编辑器") }
            }
            try type("Springfield")
            let firstSearch = try await wait("未找到可用的查找候选城市按钮") {
                (try? recognize(view))?.first { normalized($0.0) == "查找候选城市" }?.1
            }
            try await click(firstSearch, view: view, window: window)
            let cancel = try await wait("查询结束前未观察到在途取消按钮", seconds: 3) {
                (try? recognize(view))?.first { normalized($0.0) == "取消" }?.1
            }
            let searching = try recognize(view, at: root.appendingPathComponent("searching.png"))
            guard normalized(searching.map(\.0).joined()).contains("正在查找") else {
                throw Failed(description: "取消前未观察到正在查找状态")
            }
            try await click(cancel, view: view, window: window)
            _ = try await wait("点击取消后未显示取消结果") {
                let text = (try? recognize(view)) ?? []
                return normalized(text.map(\.0).joined()).contains("已取消没有修改城市") &&
                    text.contains { normalized($0.0) == "查找候选城市" } &&
                    !text.contains { normalized($0.0) == "选择此城市" } ? true : nil
            }
            guard app.configuration.desired == initial, (try? Data(contentsOf: file)) == initialBytes else {
                throw Failed(description: "在途取消改动了隔离城市配置")
            }
            _ = try recognize(view, at: root.appendingPathComponent("cancelled.png"))
            print("通过应用内鼠标事件在正在查找状态点击取消；恢复查询按钮，未生成候选，城市和配置字节未变")
            try type("Springfield")
            _ = try recognize(view, at: root.appendingPathComponent("search.png"))
            let search = try await wait("取消后未找到重试查询按钮") {
                (try? recognize(view))?.first { normalized($0.0) == "查找候选城市" }?.1
            }
            try await click(search, view: view, window: window)
            print("通过 AppKit 自身事件队列点击查找按钮（公开城市词 Springfield）")
            let options = try await wait("窗口未显示至少两个同名候选", seconds: 22) { () -> [(String, CGRect)]? in
                let text = (try? recognize(view)) ?? []
                let buttons = text.filter { normalized($0.0) == "选择此城市" }.sorted { $0.1.midY > $1.1.midY }
                return buttons.count >= 2 ? buttons : nil
            }
            let optionsImage = try recognize(view, at: root.appendingPathComponent("candidates.png"))
            print("候选界面文字：", optionsImage.map(\.0))
            guard app.configuration.desired == initial, (try? Data(contentsOf: file)) == initialBytes else {
                throw Failed(description: "结果列表在明确选择前改动了配置")
            }
            let second = options[1].1
            let labels = options.prefix(2).compactMap { option in
                optionsImage.filter { $0.1.maxX < option.1.minX && abs($0.1.midY - option.1.midY) < 0.016 }
                    .max(by: { $0.1.width < $1.1.width })?.0
            }
            guard labels.count == 2, normalized(labels[0]) != normalized(labels[1]) else {
                throw Failed(description: "未识别出行政区可区分的前两个城市标签")
            }
            try await click(second, view: view, window: window)
            print("通过 AppKit 自身事件队列点击第二项")
            let city = try await wait("选择后没有完成持久化和副屏 revision 同步", seconds: 15) { () -> WeatherCity? in
                let setting = app.configuration.desired
                guard !app.applyingConfiguration, app.snapshot?.displayedRevision == setting.revision,
                      setting.revision == initial.revision + 1, let city = setting.weatherCity,
                      ConfigurationStore(directory: app.previewDirectory!).desired == setting else { return nil }
                return city
            }
            guard !city.admin.isEmpty && !city.country.isEmpty && normalized(city.label) == normalized(labels[1]) else {
                throw Failed(description: "所选项不对应第二个候选：\(city.label) ≠ \(labels[1])")
            }
            let permissions = try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? NSNumber
            guard permissions?.intValue == 0o600,
                  !FileManager.default.fileExists(atPath: app.previewDirectory!.appendingPathComponent("weather.json").path) else {
                throw Failed(description: "设置权限异常或离线核心写了天气缓存")
            }
            print("选定 \(city.label)；文件 0600、配置已持久化、核心已显示最新 revision，离线核心无天气缓存")
            print("选择后窗口文字：", try recognize(view, at: root.appendingPathComponent("selected.png")).map(\.0))
        } catch {
            print("实际窗口文字：", (try? recognize(view, at: root.appendingPathComponent("last.png")).map(\.0)) ?? [])
            debug(nodes())
            throw error
        }
    }

    @MainActor
    final class MenuState {
        var menu: NSMenu?
        var begins = 0
        var ends = 0
        var actions = 0
    }

    static func keys(_ characters: String, code: UInt16, window: NSWindow) {
        for type in [NSEvent.EventType.keyDown, .keyUp] {
            NSApp.postEvent(NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, characters: characters, charactersIgnoringModifiers: characters,
                isARepeat: false, keyCode: code)!, atStart: false)
        }
    }

    static func edges(_ app: CoreSupervisor, root: URL) async throws {
        try await app.applyConfiguration { $0.weatherCity = WeatherCity(id: 42, name: "测试旧城市", admin: "", country: "", latitude: 35.25, longitude: 120.5) }
        let controller = SettingsWindowController(supervisor: app)
        controller.open()
        defer { controller.close() }
        let window = controller.window!
        window.setFrame(NSRect(origin: window.frame.origin, size: NSSize(width: 860, height: 820)), display: true)
        window.center()
        let view = window.contentView!
        let page = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
            characters: "5", charactersIgnoringModifiers: "5", isARepeat: false, keyCode: 23)!
        guard window.performKeyEquivalent(with: page) else { throw Failed(description: "⌘5 未打开天气设置") }
        #if WEATHER_SOURCE_UI
        let menus = MenuState()
        let observers = [NSMenu.didBeginTrackingNotification, NSMenu.didEndTrackingNotification,
                         NSMenu.willSendActionNotification, NSMenu.didSendActionNotification].map { name in
            NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { notification in
                MainActor.assumeIsolated {
                    guard let menu = notification.object as? NSMenu else { return }
                    if name == NSMenu.didBeginTrackingNotification { menus.menu = menu; menus.begins += 1 }
                    print("原生菜单通知：\(name.rawValue)，项目：\(menu.items.map(\.title))，高亮：\(menu.highlightedItem?.title ?? "无")")
                    if name == NSMenu.didEndTrackingNotification { menus.menu = nil; menus.ends += 1 }
                    if name == NSMenu.didSendActionNotification { menus.actions += 1 }
                }
            }
        }
        defer { observers.forEach(NotificationCenter.default.removeObserver) }
        let monitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .leftMouseUp, .keyDown, .keyUp]) { event in
            let characters = event.type == .keyDown || event.type == .keyUp ? event.characters?.debugDescription ?? "无" : "鼠标"
            print("菜单事件：\(event.type.rawValue)，字符：\(characters)，高亮：\(menus.menu?.highlightedItem?.title ?? "无")，窗口：\(event.windowNumber)")
            return event
        }
        defer { if let monitor { NSEvent.removeMonitor(monitor) } }
        #endif
        do {
            #if WEATHER_SOURCE_UI
            do {
            let custom = try await wait("未找到城市来源的自定义选项") {
                (try? recognize(view))?.first { normalized($0.0) == "自定义城市" }?.1
            }
            func popupLocation() throws -> CGRect {
                guard let control = objects([window, view]).compactMap({ $0 as? NSControl }).first(where: {
                    String(describing: Swift.type(of: $0)) == "SwiftUIPopupButton" && $0.window === window && $0.isEnabled
                }) else { throw Failed(description: "未找到原生城市来源菜单控件") }
                let rect = control.convert(control.bounds, to: view)
                let y = (rect.midY - view.bounds.minY) / view.bounds.height
                print("原生来源菜单控件：\(rect)，窗口内容：\(view.bounds)")
                return CGRect(x: (rect.maxX - 12 - view.bounds.minX) / view.bounds.width - 0.002,
                              y: (view.isFlipped ? 1 - y : y) - 0.002, width: 0.004, height: 0.004)
            }
            print("城市来源文字已显示：\(custom)")
            let revision = app.configuration.desired.revision
            try await click(popupLocation(), view: view, window: window)
            keys("\u{f700}", code: 126, window: window)
            keys("\r", code: 36, window: window)
            _ = try await wait("来源菜单未切换自动城市并完成配置应用", seconds: 15) {
                let setting = app.configuration.desired
                return setting.weatherCity == nil && setting.revision == revision + 1 &&
                    app.snapshot?.displayedRevision == setting.revision && !app.applyingConfiguration ? true : nil
            }
            _ = try await wait("第一张来源菜单未结束动作与跟踪") {
                menus.menu == nil && menus.begins == 1 && menus.ends == 1 && menus.actions == 1 ? true : nil
            }
            let automatic = try await wait("自动来源文案未显示") {
                (try? recognize(view))?.first { normalized($0.0).contains("自动公网出口城市") }?.1
            }
            _ = try recognize(view, at: root.appendingPathComponent("automatic.png"))
            let saved = app.configuration.desired
            let file = app.configuration.url
            let bytes = try Data(contentsOf: file)
            print("自动来源文字已显示：\(automatic)")
            try await click(popupLocation(), view: view, window: window)
            keys("\u{f701}", code: 125, window: window)
            keys("\r", code: 36, window: window)
            _ = try await wait("第二张来源菜单未结束动作与跟踪") {
                menus.menu == nil && menus.begins == 2 && menus.ends == 2 && menus.actions == 2 ? true : nil
            }
            _ = try await wait("来源菜单未切回自定义城市文本框") {
                objects([window, view]).compactMap { $0 as? NSTextField }.first { $0.isEditable && $0.isEnabled }
            }
            guard app.configuration.desired == saved, try Data(contentsOf: file) == bytes else {
                throw Failed(description: "尚未选城时切回自定义来源改动了配置")
            }
            print("通过自身鼠标与菜单方向键，从自定义切到自动并清除旧城市，再切回自定义；尚未选择时不写配置")
            _ = try recognize(view, at: root.appendingPathComponent("custom.png"))
            }
            #else
            let field = try await wait("未找到自定义城市文本框") {
                objects([window, view]).compactMap { $0 as? NSTextField }.first { $0.isEditable && $0.isEnabled }
            }
            let saved = app.configuration.desired
            let file = app.configuration.url
            let bytes = try Data(contentsOf: file)
            func type(_ value: String) throws {
                guard window.makeFirstResponder(field), let editor = field.currentEditor() as? NSTextView else {
                    throw Failed(description: "城市输入框未接受焦点")
                }
                editor.insertText(value, replacementRange: NSRange(location: 0, length: editor.string.utf16.count))
                guard editor.string == value else { throw Failed(description: "测试词未进入城市文本编辑器") }
            }
            func search() async throws {
                let button = try await wait("未找到查询按钮") {
                    (try? recognize(view))?.first { normalized($0.0) == "查找候选城市" }?.1
                }
                try await click(button, view: view, window: window)
            }
            try type("S")
            try await search()
            try await Task.sleep(for: .milliseconds(150))
            let short = try recognize(view, at: root.appendingPathComponent("short.png"))
            guard !normalized(short.map(\.0).joined()).contains("正在查找"),
                  !short.contains(where: { normalized($0.0) == "取消" || normalized($0.0) == "选择此城市" }),
                  app.configuration.desired == saved, try Data(contentsOf: file) == bytes else {
                throw Failed(description: "单字符点击开启了查询或改动了配置")
            }
            print("单字符输入时查询按钮不执行，无在途状态、候选或配置变化")
            try type(String(repeating: "x", count: 129))
            try await search()
            _ = try await wait("超长查询未显示失败文案") {
                normalized(((try? recognize(view)) ?? []).map(\.0).joined()).contains("查询失败没有修改城市") ? true : nil
            }
            _ = try recognize(view, at: root.appendingPathComponent("invalid.png"))
            guard app.configuration.desired == saved, try Data(contentsOf: file) == bytes else {
                throw Failed(description: "参数校验失败改动了配置")
            }
            print("129 字符触发本地参数校验失败文案，城市与配置不变；这不是网络故障注入")
            try type("TuringWeatherNoSuchCityQQZZ")
            try await search()
            _ = try await wait("公开查询未显示空候选文案", seconds: 22) {
                normalized(((try? recognize(view)) ?? []).map(\.0).joined()).contains("没有找到候选城市请换一个名称") ? true : nil
            }
            _ = try recognize(view, at: root.appendingPathComponent("empty.png"))
            guard app.configuration.desired == saved, try Data(contentsOf: file) == bytes else {
                throw Failed(description: "空候选改动了配置")
            }
            print("Open-Meteo 空候选文案已显示，未选城且配置不变")
            try type("北京")
            try await search()
            _ = try await wait("失败与空结果后重试未恢复候选", seconds: 22) {
                let values = (try? recognize(view)) ?? []
                return values.contains { normalized($0.0) == "选择此城市" } &&
                    normalized(values.map(\.0).joined()).contains("请选择具体城市") ? true : nil
            }
            _ = try recognize(view, at: root.appendingPathComponent("recovered.png"))
            guard app.configuration.desired == saved, try Data(contentsOf: file) == bytes,
                  app.snapshot?.displayedRevision == saved.revision else {
                throw Failed(description: "只查询未选择却改动了配置或显示 revision")
            }
            print("参数失败、空结果后重试北京返回候选；查询全过程不保存城市，显示 revision 保持一致")
            #endif
        } catch {
            print("边界窗口文字：", (try? recognize(view, at: root.appendingPathComponent("last.png")).map(\.0)) ?? [])
            throw error
        }
    }

    static func main() {
        guard CommandLine.arguments.count == 3, CommandLine.arguments[1] == "--preview-output" else { exit(2) }
        let root = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
        guard freopen(root.appendingPathComponent("ui.log").path, "w", stdout) != nil else { exit(2) }
        setbuf(stdout, nil)
        NSApplication.shared.setActivationPolicy(.accessory)
        Task { @MainActor in
            let home = root.appendingPathComponent("isolated-state", isDirectory: true)
            let app = CoreSupervisor(arguments: ["WeatherCityUI", "--preview-output", home.path])
            var status: Int32 = 0
            app.start()
            do {
                _ = try await wait("离线核心未启动", seconds: 25) { app.state == .running ? true : nil }
                #if WEATHER_EDGE_UI
                try await edges(app, root: root)
                #else
                try await drive(app, root: root)
                #endif
            } catch {
                print("天气 UI 验收未通过：\(error)")
                status = 1
            }
            var stopped = false
            app.terminate { stopped = true }
            do { _ = try await wait("离线核心未退出") { stopped ? true : nil } }
            catch { print(error); status = 1 }
            if FileManager.default.fileExists(atPath: home.appendingPathComponent("petd.sock").path) { status = 1 }
            do { try Data("\(status)\n".utf8).write(to: root.appendingPathComponent("result.txt"), options: .atomic) }
            catch { print(error); exit(2) }
            exit(status)
        }
        NSApp.run()
    }
}

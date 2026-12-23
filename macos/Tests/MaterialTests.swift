import AppKit
import Combine
import Foundation

@MainActor
func testCatalogAndWeatherContracts() throws {
    let allowed = URL(string: "https://assets.petdex.dev/pets/example/petjson.json")!
    precondition(SafeDownload.allows(allowed))
    for string in ["http://assets.petdex.dev/x", "https://assets.petdex.dev.evil.test/x", "file:///tmp/x",
                   "https://user@assets.petdex.dev/x", "https://assets.petdex.dev:444/x", "https://127.0.0.1/x"] {
        precondition(!SafeDownload.allows(URL(string: string)!))
    }
    let pet: [String: Any] = ["slug": "test", "displayName": "测试", "submittedBy": "作者",
                               "spritesheetUrl": "https://assets.petdex.dev/pets/test/sprite.webp",
                               "petJsonUrl": allowed.absoluteString]
    let data = try JSONSerialization.data(withJSONObject: ["generatedAt": "2026-12-22", "total": 1, "pets": [pet]])
    precondition(tryManifest(data)?.pets.count == 1)
    let duplicates = try JSONSerialization.data(withJSONObject: ["generatedAt": "date", "total": 2, "pets": [pet, pet]])
    precondition(tryManifest(duplicates) == nil)
    let invalid = try JSONSerialization.data(withJSONObject: ["generatedAt": "date", "total": 2, "pets": [pet]])
    precondition(tryManifest(invalid) == nil)
    for path in ["../sprite.png", "/sprite.png", "a\\sprite.webp", "a//b.png", "a/./b.png", "a:b.webp", "entry.json"] {
        let manifest = try JSONSerialization.data(withJSONObject: ["spritesheetPath": path])
        do { _ = try PetLibrary.spritePath(manifest, sourceURL: allowed); preconditionFailure("接受非法图集路径") }
        catch PetLibrary.Failure.invalid {}
    }
    let city = Data("{\"results\":[{\"id\":1,\"name\":\"北京\",\"admin1\":\"北京\",\"country\":\"中国\",\"latitude\":39.9,\"longitude\":116.4}]}".utf8)
    let candidates = try WeatherSearch.decode(city)
    precondition(candidates.count == 1 && candidates[0].label == "北京 · 北京 · 中国")
    let wrong = Data("{\"results\":[{\"id\":1,\"name\":\"北京\",\"latitude\":91,\"longitude\":116.4}]}".utf8)
    do { _ = try WeatherSearch.decode(wrong); preconditionFailure("接受非法城市坐标") }
    catch ConfigurationStore.StoreError.invalid {}
    var settings = AppConfiguration()
    settings.weatherCity = candidates[0]
    let wire = try JSONSerialization.data(withJSONObject: settings.wire)
    let decoded = try JSONDecoder().decode(AppConfiguration.self, from: wire)
    precondition(decoded == settings)
    print("原生目录、下载 URL 白名单、素材路径与候选城市协议测试通过")
}

private final class RenderCounter: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0

    func increment() {
        lock.lock()
        count += 1
        lock.unlock()
    }

    var value: Int {
        lock.lock()
        defer { lock.unlock() }
        return count
    }
}

@MainActor
func testCatalogThumbnailCache() async throws {
    let manager = FileManager.default
    let root = manager.temporaryDirectory.appendingPathComponent("turing-catalog-cache-\(UUID().uuidString)", isDirectory: true)
    defer { try? manager.removeItem(at: root) }
    let cache = root.appendingPathComponent("petdex/manifest.json")
    let pet = CatalogPet(
        slug: "cache-test", displayName: "缓存测试", submittedBy: "测试",
        spritesheetUrl: URL(string: "https://assets.petdex.dev/pets/cache-test/sprite.webp")!,
        petJsonUrl: URL(string: "https://assets.petdex.dev/pets/cache-test/petjson.json")!)
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 16, pixelsHigh: 16, bitsPerSample: 8,
                                  samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                  bytesPerRow: 0, bitsPerPixel: 0)!
    let image = NSImage(size: NSSize(width: 16, height: 16))
    image.addRepresentation(bitmap)
    let renders = RenderCounter()

    let first = PetdexCatalog(cache: cache)
    await first.loadThumbnails(for: [pet], scale: 2) { _ in
        renders.increment()
        return image
    }
    let file = first.thumbnailFileURL(for: pet, scale: 2)
    let attributes = try manager.attributesOfItem(atPath: file.path)
    precondition(renders.value == 1 && first.thumbnails[pet.id] != nil)
    precondition(file.path.hasPrefix(first.thumbnailDirectory.path + "/"))
    precondition((attributes[.posixPermissions] as? NSNumber)?.intValue == 0o600)
    let saved = try Data(contentsOf: file)
    precondition(NSImage(data: saved) != nil)

    let second = PetdexCatalog(cache: cache)
    await second.loadThumbnails(for: [pet], scale: 2) { _ in
        renders.increment()
        return image
    }
    precondition(renders.value == 1 && second.thumbnails[pet.id] != nil, "重启后仍重新下载或渲染缩略图")
    print("目录缩略图写入磁盘缓存，重启后直接复用且不再下载渲染；缓存文件权限 0600")
}

@MainActor
func testDSHPluginPreparation(directory: URL) throws {
    let source = directory.appendingPathComponent("plugin-source")
    let target = directory.appendingPathComponent("managed-plugin")
    try HookInstaller.atomicWrite(Data("trusted plugin".utf8), to: source.appendingPathComponent("index.js"), expected: nil, limit: 4096)
    try HookInstaller.atomicWrite(Data("{}".utf8), to: source.appendingPathComponent("package.json"), expected: nil, limit: 4096)
    try HookInstaller.atomicWrite(Data("{}".utf8), to: source.appendingPathComponent("locale/zh-CN.json"), expected: nil, limit: 4096)
    let package = DSHPluginPackage(source: source, directory: target)
    let installed = try package.prepare()
    let repeated = try package.prepare()
    precondition(installed == repeated)
    let contents = try HookInstaller.read(installed.appendingPathComponent("index.js"), limit: 4096)
    precondition(contents == Data("trusted plugin".utf8))
    try HookInstaller.atomicWrite(Data("user change".utf8), to: installed.appendingPathComponent("index.js"), expected: contents, limit: 4096)
    do { _ = try package.prepare(); preconditionFailure("已准备插件的用户修改被覆盖") }
    catch HookInstaller.Failure.changed {}
    try FileManager.default.createSymbolicLink(at: source.appendingPathComponent("link"), withDestinationURL: installed)
    do { _ = try package.prepare(); preconditionFailure("插件链接被复制") }
    catch HookInstaller.Failure.invalid {}
    print("DSH 稳定托管路径、重复准备、用户修改保护与链接拒绝通过；未调用宿主安装接口")
}

@MainActor
private func tryManifest(_ data: Data) -> PetdexCatalog.Manifest? { try? PetdexCatalog.decode(data) }

@MainActor
private func testMissingMaterialRecovery(supervisor: CoreSupervisor, installed: InstalledPet, directory: URL, builtin: Data) async throws {
    let manager = FileManager.default
    let original = supervisor.configuration.desired
    let moved = directory.appendingPathComponent("moved-pet", isDirectory: true)
    let files = ["pet.json", "spritesheet.png", "entry.json"]
    let originalFiles = try files.map { try Data(contentsOf: installed.folder.appendingPathComponent($0)) }
    try manager.moveItem(at: installed.folder, to: moved)
    supervisor.restart()
    try await SupervisorTests.waitFor { supervisor.state == .failed && supervisor.detail.contains("已停止自动重试") }
    precondition(ConfigurationStore(directory: directory).desired == original)
    precondition(!manager.fileExists(atPath: directory.appendingPathComponent("petd.sock").path))

    let controller = SettingsWindowController(supervisor: supervisor)
    controller.open()
    defer { controller.close() }
    try await Task.sleep(nanoseconds: 500_000_000)
    let view = controller.window!.contentView!
    view.layoutSubtreeIfNeeded()
    let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
    view.cacheDisplay(in: view.bounds, to: bitmap)
    let rendered = try SupervisorTests.recognizedText(bitmap).joined().filter { !$0.isWhitespace && !$0.isPunctuation }
    precondition(rendered.contains("启动失败") && rendered.contains("已停止自动重试"), rendered)
    precondition(rendered.contains("恢复内置橘猫"), rendered)
    let screenshot = URL(fileURLWithPath: "build/settings-previews/missing-material.png")
    try bitmap.representation(using: .png, properties: [:])!.write(to: screenshot, options: .atomic)
    try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: screenshot.path)

    supervisor.restoreBuiltinConfiguration()
    var expected = original
    expected.petPath = nil
    expected.revision += 1
    try await SupervisorTests.waitFor { supervisor.state == .running && supervisor.screenText == "离线预览"
        && supervisor.snapshot?.displayedRevision == expected.revision }
    precondition(supervisor.configuration.desired == expected && ConfigurationStore(directory: directory).desired == expected)
    let restored = try await supervisor.makePreview(scene: "idle", thumbnail: true)
    defer { try? manager.removeItem(at: restored) }
    let restoredPreview = try Data(contentsOf: restored)
    let movedFiles = try files.map { try Data(contentsOf: moved.appendingPathComponent($0)) }
    precondition(restoredPreview == builtin && movedFiles == originalFiles)
    precondition(!manager.fileExists(atPath: installed.folder.path))
    try manager.moveItem(at: moved, to: installed.folder)
    print("素材移走后实际设置窗口显示启动失败、停止重试与恢复入口；调用同一恢复动作后显示内置橘猫，其他配置与素材字节未变")
}

@MainActor
private func testRetrySavedMaterial(supervisor: CoreSupervisor, installed: InstalledPet, directory: URL, builtin: Data, selected: Data) async throws {
    let manager = FileManager.default
    let before = supervisor.configuration.desired
    precondition(before.petPath == nil && supervisor.snapshot?.displayedRevision == before.revision)
    let moved = directory.appendingPathComponent("interrupted-selection", isDirectory: true)
    var expected = before
    expected.petPath = installed.content.path
    expected.revision += 1
    var moveError: Error?
    let saved = supervisor.configuration.$desired.dropFirst().sink { settings in
        guard settings == expected else { return }
        precondition(ConfigurationStore(directory: directory).desired == expected)
        do { try manager.moveItem(at: installed.folder, to: moved) }
        catch { moveError = error }
    }
    defer { saved.cancel() }
    do {
        try await supervisor.applyConfiguration { $0.petPath = installed.content.path }
        preconditionFailure("打包核心应用了保存后已移走的素材")
    } catch CoreSupervisor.ControlError.rejected {}
    if let moveError { throw moveError }
    precondition(manager.fileExists(atPath: moved.path) && !manager.fileExists(atPath: installed.folder.path))
    let url = supervisor.configuration.url
    let savedBytes = try Data(contentsOf: url)
    let savedAttributes = try manager.attributesOfItem(atPath: url.path)
    let savedInode = savedAttributes[.systemFileNumber] as? NSNumber
    let savedTime = savedAttributes[.modificationDate] as? Date
    precondition(savedInode != nil && savedTime != nil && (savedAttributes[.posixPermissions] as? NSNumber)?.intValue == 0o600)
    precondition(supervisor.configuration.desired == expected && ConfigurationStore(directory: directory).desired == expected)
    precondition(supervisor.state == .running && supervisor.snapshot?.activeRevision == before.revision
        && supervisor.snapshot?.displayedRevision == before.revision && supervisor.configurationStateText == "已保存，尚未生效。")
    let retained = try await supervisor.makePreview(scene: "idle", thumbnail: true)
    defer { try? manager.removeItem(at: retained) }
    let retainedBytes = try Data(contentsOf: retained)
    precondition(retainedBytes == builtin)

    try manager.moveItem(at: moved, to: installed.folder)
    supervisor.retryConfiguration()
    try await SupervisorTests.waitFor { !supervisor.applyingConfiguration && supervisor.snapshot?.displayedRevision == expected.revision }
    precondition(supervisor.snapshot?.activeRevision == expected.revision && supervisor.configuration.desired == expected
        && supervisor.configurationStateText == "已生效")
    let retryBytes = try Data(contentsOf: url)
    let retryAttributes = try manager.attributesOfItem(atPath: url.path)
    precondition(retryBytes == savedBytes && retryAttributes[.systemFileNumber] as? NSNumber == savedInode
        && retryAttributes[.modificationDate] as? Date == savedTime && (retryAttributes[.posixPermissions] as? NSNumber)?.intValue == 0o600)
    let updated = try await supervisor.makePreview(scene: "idle", thumbnail: true)
    defer { try? manager.removeItem(at: updated) }
    let updatedBytes = try Data(contentsOf: updated)
    precondition(updatedBytes == selected)
    print("真实核心：校验后保存成功、应用失败时保留原画面与不同 revision；恢复素材后重试同一配置，不再次写配置")
}

@MainActor
func testManagedMaterialLibrary(supervisor: CoreSupervisor, directory: URL) async throws {
    let source = directory.appendingPathComponent("source", isDirectory: true)
    try FileManager.default.createDirectory(at: source, withIntermediateDirectories: true)
    let manifest = Data("{\"id\":\"native-test\",\"displayName\":\"测试桌宠\",\"spriteVersionNumber\":1,\"spritesheetPath\":\"spritesheet.png\"}".utf8)
    try manifest.write(to: source.appendingPathComponent("pet.json"))
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1536, pixelsHigh: 1872, bitsPerSample: 8,
                                  samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                  bytesPerRow: 0, bitsPerPixel: 0)!
    try bitmap.representation(using: .png, properties: [:])!.write(to: source.appendingPathComponent("spritesheet.png"))
    let before = supervisor.configuration.desired
    precondition(before.petPath == nil)
    let builtinPreview = try await supervisor.makePreview(scene: "idle", thumbnail: true)
    defer { try? FileManager.default.removeItem(at: builtinPreview) }
    let builtin = try Data(contentsOf: builtinPreview)
    let thumbnail = try await supervisor.makePreview(scene: "idle", pet: .path(source), thumbnail: true)
    defer { try? FileManager.default.removeItem(at: thumbnail) }
    let thumbnailData = try PetLibrary.readFile(thumbnail, limit: 1024 * 1024)
    let thumbnailBitmap = NSBitmapImageRep(data: thumbnailData)!
    precondition(thumbnailBitmap.pixelsWide == 160 && thumbnailBitmap.pixelsHigh == 174 && thumbnailData != builtin)
    precondition(supervisor.configuration.desired == before && supervisor.library.pets.isEmpty)
    try await supervisor.importPet(source.appendingPathComponent("pet.json"))
    precondition(supervisor.library.pets.count == 1)
    let installed = supervisor.library.pets[0]
    precondition(supervisor.configuration.desired.petPath == installed.content.path)
    precondition(installed.content.path != source.path)
    precondition(installed.record.name == "测试桌宠")
    let permissions = try FileManager.default.attributesOfItem(atPath: installed.content.appendingPathComponent("spritesheet.png").path)
    precondition(permissions[.posixPermissions] as? Int == 0o600)
    try FileManager.default.removeItem(at: source)
    let preview = try await supervisor.makePreview(scene: "working")
    precondition(FileManager.default.fileExists(atPath: preview.path))
    do { try supervisor.library.remove(installed, selectedPath: installed.content.path); preconditionFailure("移除了当前桌宠") }
    catch PetLibrary.Failure.invalid {}
    try await testMissingMaterialRecovery(supervisor: supervisor, installed: installed, directory: directory, builtin: builtin)
    try await testRetrySavedMaterial(supervisor: supervisor, installed: installed, directory: directory, builtin: builtin, selected: thumbnailData)
    try await supervisor.removePet(installed)
    precondition(supervisor.library.pets.isEmpty && supervisor.configuration.desired.petPath == nil)

    let bad = directory.appendingPathComponent("bad", isDirectory: true)
    try FileManager.default.createDirectory(at: bad, withIntermediateDirectories: true)
    try manifest.write(to: bad.appendingPathComponent("pet.json"))
    try FileManager.default.createSymbolicLink(at: bad.appendingPathComponent("spritesheet.png"), withDestinationURL: preview)
    do { try await supervisor.importPet(bad); preconditionFailure("导入了符号链接") } catch {}
    precondition(supervisor.library.pets.isEmpty && supervisor.configuration.desired.petPath == nil)
    try FileManager.default.removeItem(at: bad.appendingPathComponent("spritesheet.png"))
    do {
        _ = try await supervisor.library.importLocal(bad.appendingPathComponent("pet.json")) { _ in throw CancellationError() }
        preconditionFailure("取消导入没有失败")
    } catch is CancellationError {}
    let entries = try FileManager.default.contentsOfDirectory(atPath: supervisor.library.root.path)
    precondition(!entries.contains { $0.hasPrefix(".import-") })
    print("真实核心：候选素材缩略图不改配置、托管导入、持久配置、离线预览、安全移除、链接拒绝与失败清理通过")
}

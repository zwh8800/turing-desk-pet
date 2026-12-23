import AppKit
import Combine
import Darwin
import Foundation

struct InstalledPet: Identifiable {
    struct Record: Codable {
        let name: String
        let author: String?
        let source: String?
        let license: String
        let archive: Bool
    }
    let folder: URL
    let record: Record
    var id: String { folder.lastPathComponent }
    var content: URL { record.archive ? folder.appendingPathComponent("pack.zip") : folder }
}

@MainActor
final class PetLibrary: ObservableObject {
    enum Failure: Error { case invalid, tooLarge, missing }
    @Published private(set) var pets: [InstalledPet] = []
    @Published private(set) var importing = false
    @Published private(set) var message = ""
    private(set) var root: URL

    init(root: URL) { self.root = (try? Self.realDirectory(root)) ?? root; reload() }

    nonisolated private static func realDirectory(_ url: URL) throws -> URL {
        let values = try url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard values.isDirectory == true, values.isSymbolicLink != true,
              let path = Darwin.realpath(url.path, nil) else { throw Failure.invalid }
        defer { free(path) }
        return URL(fileURLWithPath: String(cString: path), isDirectory: true)
    }

    func reload() {
        let entries = (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: [.isSymbolicLinkKey])) ?? []
        pets = entries.compactMap { folder in
            guard UUID(uuidString: folder.lastPathComponent) != nil,
                  (try? folder.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey]).isDirectory) == true,
                  (try? folder.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) != true,
                  let data = try? Self.readFile(folder.appendingPathComponent("entry.json"), limit: 4096),
                  let record = try? JSONDecoder().decode(InstalledPet.Record.self, from: data),
                  !record.name.isEmpty, record.name.count <= 256, (record.author?.count ?? 0) <= 256,
                  (record.source?.count ?? 0) <= 2048, record.license.count <= 1024 else { return nil }
            return InstalledPet(folder: folder, record: record)
        }.sorted { $0.record.name.localizedStandardCompare($1.record.name) == .orderedAscending }
    }

    private func stage() throws -> URL {
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        root = try Self.realDirectory(root)
        let folder = root.appendingPathComponent(".import-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        return folder
    }

    nonisolated private static func copyLocal(_ url: URL, into stage: URL) throws -> Bool {
        let values = try url.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey, .fileSizeKey])
        guard values.isSymbolicLink != true else { throw Failure.invalid }
        if values.isRegularFile == true && url.pathExtension.lowercased() == "zip" {
            guard (values.fileSize ?? Int.max) <= 64 * 1024 * 1024 else { throw Failure.tooLarge }
            try copyFile(url, to: stage.appendingPathComponent("pack.zip"), limit: 64 * 1024 * 1024)
            return true
        }
        let selected = values.isRegularFile == true && url.lastPathComponent == "pet.json" ? url.deletingLastPathComponent() : url
        let sourceValues = try selected.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey])
        guard sourceValues.isDirectory == true, sourceValues.isSymbolicLink != true else { throw Failure.invalid }
        let source = try realDirectory(selected)
        var enumerationFailed = false
        guard let enumerator = FileManager.default.enumerator(at: source, includingPropertiesForKeys:
                [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey, .fileSizeKey],
                errorHandler: { _, _ in enumerationFailed = true; return false }) else {
            throw Failure.invalid
        }
        var count = 0
        var bytes = 0
        for case let entry as URL in enumerator {
            try Task.checkCancellation()
            count += 1
            guard count <= 128 else { throw Failure.tooLarge }
            guard entry.path.hasPrefix(source.path + "/") else { throw Failure.invalid }
            let properties = try entry.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey, .fileSizeKey])
            guard properties.isSymbolicLink != true else { throw Failure.invalid }
            let relative = String(entry.path.dropFirst(source.path.count + 1))
            let destination = stage.appendingPathComponent(relative)
            if properties.isDirectory == true {
                try FileManager.default.createDirectory(at: destination, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            } else if properties.isRegularFile == true {
                bytes += properties.fileSize ?? 128 * 1024 * 1024
                guard bytes <= 128 * 1024 * 1024 else { throw Failure.tooLarge }
                try copyFile(entry, to: destination, limit: 32 * 1024 * 1024)
            } else { throw Failure.invalid }
        }
        guard !enumerationFailed else { throw Failure.invalid }
        return false
    }

    nonisolated static func readFile(_ url: URL, limit: Int) throws -> Data {
        let descriptor = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { throw Failure.invalid }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { throw Failure.invalid }
        guard info.st_size >= 0, info.st_size <= limit else { throw Failure.tooLarge }
        let data = try handle.read(upToCount: limit + 1) ?? Data()
        guard data.count <= limit else { throw Failure.tooLarge }
        return data
    }

    nonisolated private static func copyFile(_ source: URL, to destination: URL, limit: Int) throws {
        let data = try readFile(source, limit: limit)
        try Task.checkCancellation()
        try data.write(to: destination, options: .withoutOverwriting)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
    }

    private func commit(_ stage: URL, record: InstalledPet.Record) throws -> URL {
        try Task.checkCancellation()
        let data = try JSONEncoder().encode(record)
        let entry = stage.appendingPathComponent("entry.json")
        try data.write(to: entry, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: entry.path)
        let final = root.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.moveItem(at: stage, to: final)
        reload()
        return record.archive ? final.appendingPathComponent("pack.zip") : final
    }

    func importLocal(_ url: URL, validate: @escaping (URL) async throws -> Void) async throws -> URL {
        guard !importing else { throw Failure.invalid }
        importing = true
        message = "正在导入…"
        defer { importing = false }
        let stage = try stage()
        defer { try? FileManager.default.removeItem(at: stage) }
        do {
            let copy = Task.detached { try Self.copyLocal(url, into: stage) }
            let archive = try await withTaskCancellationHandler { try await copy.value } onCancel: { copy.cancel() }
            let content = archive ? stage.appendingPathComponent("pack.zip") : stage
            try Task.checkCancellation()
            try await validate(content)
            let name = archive ? url.deletingPathExtension().lastPathComponent : Self.localName(stage)
            let result = try commit(stage, record: .init(name: String(name.prefix(256)), author: nil, source: nil,
                                                       license: "许可未注明", archive: archive))
            message = "已导入。"
            return result
        } catch {
            message = error is CancellationError ? "已取消。" : "导入失败。"
            throw error
        }
    }

    private static func localName(_ folder: URL) -> String {
        guard let data = try? readFile(folder.appendingPathComponent("pet.json"), limit: 256 * 1024),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return "本地桌宠" }
        return object["displayName"] as? String ?? object["id"] as? String ?? "本地桌宠"
    }

    static func spritePath(_ manifest: Data, sourceURL: URL) throws -> String {
        guard let object = try JSONSerialization.jsonObject(with: manifest) as? [String: Any] else { throw Failure.invalid }
        let path = object["spritesheetPath"] as? String ?? (sourceURL.pathExtension.lowercased() == "png" ? "spritesheet.png" : "spritesheet.webp")
        let parts = path.split(separator: "/", omittingEmptySubsequences: false)
        guard !path.isEmpty, path.count <= 1024, !path.hasPrefix("/"), !path.contains("\\"), !path.contains(":"),
              !path.contains("\0"), !parts.contains(".."), !parts.contains("."), !parts.contains(""),
              ["png", "webp"].contains(URL(fileURLWithPath: path).pathExtension.lowercased()) else { throw Failure.invalid }
        return path
    }

    private func fetch(_ pet: CatalogPet, into stage: URL) async throws {
        let manifest = try await SafeDownload.get(pet.petJsonUrl, limit: 256 * 1024)
        let path = try Self.spritePath(manifest, sourceURL: pet.spritesheetUrl)
        let sprite = try await SafeDownload.get(pet.spritesheetUrl, limit: 32 * 1024 * 1024)
        let destination = stage.appendingPathComponent(path)
        try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try manifest.write(to: stage.appendingPathComponent("pet.json"))
        try sprite.write(to: destination)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: stage.appendingPathComponent("pet.json").path)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
        try Task.checkCancellation()
    }

    func preview(_ pet: CatalogPet, render: @escaping (URL) async throws -> URL) async throws -> URL {
        guard !importing else { throw Failure.invalid }
        try pet.validate()
        importing = true
        message = "正在加载预览…"
        defer { importing = false }
        let stage = try stage()
        defer { try? FileManager.default.removeItem(at: stage) }
        do {
            try await fetch(pet, into: stage)
            let image = try await render(stage)
            message = "预览已生成。"
            return image
        } catch {
            message = error is CancellationError ? "已取消。" : "预览失败。"
            throw error
        }
    }

    /// 目录画廊的自动缩略图：不占用导入/预览的互斥状态，也不改写页面提示。
    func thumbnail(_ pet: CatalogPet, render: @escaping @Sendable (URL) async throws -> URL) async throws -> NSImage {
        try pet.validate()
        let stage = try stage()
        defer { try? FileManager.default.removeItem(at: stage) }
        try await fetch(pet, into: stage)
        try Task.checkCancellation()
        let output = try await render(stage)
        defer { try? FileManager.default.removeItem(at: output) }
        try Task.checkCancellation()
        let data = try Self.readFile(output, limit: 1024 * 1024)
        guard let image = NSImage(data: data) else { throw Failure.invalid }
        return image
    }

    func download(_ pet: CatalogPet, validate: @escaping (URL) async throws -> Void) async throws -> URL {
        guard !importing else { throw Failure.invalid }
        try pet.validate()
        importing = true
        message = "正在下载…"
        defer { importing = false }
        let stage = try stage()
        defer { try? FileManager.default.removeItem(at: stage) }
        do {
            try await fetch(pet, into: stage)
            try await validate(stage)
            let result = try commit(stage, record: .init(name: pet.displayName, author: pet.submittedBy,
                                                       source: pet.petJsonUrl.absoluteString,
                                                       license: "许可未注明", archive: false))
            message = "已下载。"
            return result
        } catch {
            message = error is CancellationError ? "已取消。" : "下载失败。"
            throw error
        }
    }

    func remove(_ pet: InstalledPet, selectedPath: String?) throws {
        guard pet.folder.deletingLastPathComponent().standardizedFileURL == root.standardizedFileURL,
              UUID(uuidString: pet.id) != nil, selectedPath != pet.content.path else { throw Failure.invalid }
        try FileManager.default.removeItem(at: pet.folder)
        reload()
    }
}

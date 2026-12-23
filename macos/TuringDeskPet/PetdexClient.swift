import AppKit
import Combine
import CryptoKit
import Foundation

struct CatalogPet: Decodable, Identifiable {
    let slug: String
    let displayName: String
    let submittedBy: String?
    let spritesheetUrl: URL
    let petJsonUrl: URL
    var id: String { slug }

    func validate() throws {
        guard !slug.isEmpty, slug.count <= 256, !displayName.isEmpty, displayName.count <= 256,
              (submittedBy?.count ?? 0) <= 256,
              SafeDownload.allows(spritesheetUrl), SafeDownload.allows(petJsonUrl) else {
            throw SafeDownload.Failure.invalidURL
        }
    }
}

final class SafeDownload: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    enum Failure: Error { case invalidURL, response, tooLarge }
    private let limit: Int
    private let allowedHosts: Set<String>
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Data, Error>?
    private var session: URLSession?
    private var data = Data()
    private var finished = false
    private var redirects = 0

    init(limit: Int, allowedHosts: Set<String>) {
        self.limit = limit
        self.allowedHosts = allowedHosts
    }

    static func allows(_ url: URL, hosts: Set<String> = ["petdex.dev", "assets.petdex.dev"]) -> Bool {
        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.scheme == "https", let host = components.host, hosts.contains(host.lowercased()),
              components.user == nil, components.password == nil, components.fragment == nil,
              components.port == nil || components.port == 443 else { return false }
        return true
    }

    static func get(_ url: URL, limit: Int, hosts: Set<String> = ["petdex.dev", "assets.petdex.dev"]) async throws -> Data {
        guard allows(url, hosts: hosts) else { throw Failure.invalidURL }
        let download = SafeDownload(limit: limit, allowedHosts: hosts)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { download.start(url, continuation: $0) }
        } onCancel: { download.finish(.failure(CancellationError())) }
    }

    private func start(_ url: URL, continuation: CheckedContinuation<Data, Error>) {
        lock.lock()
        guard !finished else {
            lock.unlock()
            continuation.resume(throwing: CancellationError())
            return
        }
        self.continuation = continuation
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 15
        configuration.timeoutIntervalForResource = 60
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
        self.session = session
        var request = URLRequest(url: url)
        request.setValue("TuringDeskPet/0.2", forHTTPHeaderField: "User-Agent")
        let task = session.dataTask(with: request)
        lock.unlock()
        task.resume()
    }

    private func finish(_ result: Result<Data, Error>) {
        lock.lock()
        guard !finished else { lock.unlock(); return }
        finished = true
        let continuation = self.continuation
        self.continuation = nil
        let session = self.session
        self.session = nil
        lock.unlock()
        session?.invalidateAndCancel()
        continuation?.resume(with: result)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        redirects += 1
        guard redirects <= 5, let url = request.url, Self.allows(url, hosts: allowedHosts) else {
            completionHandler(nil)
            finish(.failure(Failure.invalidURL))
            return
        }
        completionHandler(request)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard let response = response as? HTTPURLResponse, (200...299).contains(response.statusCode),
              let url = response.url, Self.allows(url, hosts: allowedHosts) else {
            completionHandler(.cancel)
            finish(.failure(Failure.response))
            return
        }
        guard response.expectedContentLength <= limit else {
            completionHandler(.cancel)
            finish(.failure(Failure.tooLarge))
            return
        }
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive chunk: Data) {
        lock.lock()
        if finished { lock.unlock(); return }
        guard chunk.count <= limit - data.count else {
            lock.unlock()
            finish(.failure(Failure.tooLarge))
            return
        }
        data.append(chunk)
        lock.unlock()
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let data = self.data
        lock.unlock()
        finish(error.map { .failure($0) } ?? .success(data))
    }
}

@MainActor
final class PetdexCatalog: ObservableObject {
    struct Manifest: Decodable {
        let generatedAt: String
        let total: Int
        let pets: [CatalogPet]
    }

    @Published private(set) var pets: [CatalogPet] = []
    @Published private(set) var loading = false
    @Published private(set) var message = ""
    @Published private(set) var thumbnails: [String: NSImage] = [:]
    @Published private(set) var failedThumbnails: Set<String> = []
    @Published private(set) var loadingThumbnails: Set<String> = []
    @Published private(set) var revision = 0
    let cache: URL
    /// 页面上同时展示的形象有限，内存只保留最近使用的这些；旧的由卡片上的按钮按需重载。
    /// 渲染后的缩略图按图集、配置 URL 和显示倍率写入磁盘，刷新目录或重启应用都无需重新下载。
    let thumbnailLimit = 48
    private var thumbnailOrder: [String] = []

    var thumbnailDirectory: URL {
        cache.deletingLastPathComponent().appendingPathComponent("thumbnails", isDirectory: true)
    }

    init(cache: URL) {
        self.cache = cache
        if let data = try? Self.readCache(cache), let manifest = try? Self.decode(data) {
            pets = manifest.pets
            message = "已载入 \(pets.count) 个桌宠"
        }
    }

    static func decode(_ data: Data) throws -> Manifest {
        guard data.count <= 4 * 1024 * 1024 else { throw SafeDownload.Failure.tooLarge }
        let manifest = try JSONDecoder().decode(Manifest.self, from: data)
        guard manifest.pets.count <= 10_000, manifest.total == manifest.pets.count,
              Set(manifest.pets.map(\.slug)).count == manifest.pets.count else { throw SafeDownload.Failure.response }
        for pet in manifest.pets { try pet.validate() }
        return manifest
    }

    private static func readCache(_ url: URL) throws -> Data {
        return try PetLibrary.readFile(url, limit: 4 * 1024 * 1024)
    }

    func refresh() async {
        guard !loading else { return }
        loading = true
        defer { loading = false }
        do {
            let data = try await SafeDownload.get(URL(string: "https://petdex.dev/api/manifest")!, limit: 4 * 1024 * 1024)
            let manifest = try Self.decode(data)
            try Task.checkCancellation()
            try FileManager.default.createDirectory(at: cache.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            try data.write(to: cache, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: cache.path)
            pets = manifest.pets
            message = "已更新 · \(pets.count) 个桌宠"
            revision += 1
            thumbnails.removeAll()
            thumbnailOrder.removeAll()
            failedThumbnails.removeAll()
        } catch is CancellationError {
            message = "已取消。"
        } catch {
            message = "加载失败，请重试。"
        }
    }

    func clearThumbnailFailure(_ id: String) {
        failedThumbnails.remove(id)
    }

    /// Swift 6.4 的优化构建会丢掉 TaskGroup 子任务返回的 `(String, Result<…>)` 元组首元素
    /// （swiftlang/swift#92698），所以用命名 struct 带回 id。
    private struct ThumbnailOutcome {
        let id: String
        let result: Result<NSImage, Error>
    }

    /// 为 (可见的) 目录项加载缩略图：优先读磁盘缓存，未命中才下载并渲染；跳过已失败和正在加载的项，最多同时下载三个。
    /// `render` 负责抓取和调用核心生成小场景图；本方法只管理缓存与状态。
    func loadThumbnails(for pets: [CatalogPet], scale: Int = 1, limit: Int = 3,
                        render: @escaping @Sendable (CatalogPet) async throws -> NSImage) async {
        var pending: [CatalogPet] = []
        for pet in pets {
            guard thumbnails[pet.id] == nil, !failedThumbnails.contains(pet.id),
                  !loadingThumbnails.contains(pet.id) else { continue }
            if let image = readCachedThumbnail(for: pet, scale: scale) {
                storeThumbnail(image, for: pet.id)
            } else {
                pending.append(pet)
            }
        }
        guard !pending.isEmpty else { return }
        await withTaskGroup(of: ThumbnailOutcome.self) { group in
            var nextIndex = 0
            let initial = min(max(1, limit), pending.count)
            while nextIndex < initial {
                let pet = pending[nextIndex]
                nextIndex += 1
                loadingThumbnails.insert(pet.id)
                group.addTask {
                    do { return ThumbnailOutcome(id: pet.id, result: .success(try await render(pet))) }
                    catch { return ThumbnailOutcome(id: pet.id, result: .failure(error)) }
                }
            }
            while let outcome = await group.next() {
                let id = outcome.id
                loadingThumbnails.remove(id)
                switch outcome.result {
                case .success(let image):
                    storeThumbnail(image, for: id)
                    if let pet = pending.first(where: { $0.id == id }) {
                        writeCachedThumbnail(image, for: pet, scale: scale)
                    }
                case .failure:
                    if !Task.isCancelled { failedThumbnails.insert(id) }
                }
                if !Task.isCancelled, nextIndex < pending.count {
                    let pet = pending[nextIndex]
                    nextIndex += 1
                    loadingThumbnails.insert(pet.id)
                    group.addTask {
                        do { return ThumbnailOutcome(id: pet.id, result: .success(try await render(pet))) }
                        catch { return ThumbnailOutcome(id: pet.id, result: .failure(error)) }
                    }
                }
            }
        }
    }

    private func storeThumbnail(_ image: NSImage, for id: String) {
        failedThumbnails.remove(id)
        if thumbnails[id] == nil {
            thumbnailOrder.removeAll { $0 == id }
            thumbnailOrder.append(id)
            while thumbnailOrder.count > thumbnailLimit {
                thumbnails.removeValue(forKey: thumbnailOrder.removeFirst())
            }
        }
        thumbnails[id] = image
    }

    func thumbnailFileURL(for pet: CatalogPet, scale: Int) -> URL {
        let key = "\(pet.spritesheetUrl.absoluteString)\n\(pet.petJsonUrl.absoluteString)\n\(scale)"
        let digest = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
        return thumbnailDirectory.appendingPathComponent("\(digest).png")
    }

    private func readCachedThumbnail(for pet: CatalogPet, scale: Int) -> NSImage? {
        let url = thumbnailFileURL(for: pet, scale: scale)
        guard let data = try? PetLibrary.readFile(url, limit: 1024 * 1024) else { return nil }
        return NSImage(data: data)
    }

    private func writeCachedThumbnail(_ image: NSImage, for pet: CatalogPet, scale: Int) {
        guard let tiff = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
              let data = bitmap.representation(using: .png, properties: [:]) else { return }
        let url = thumbnailFileURL(for: pet, scale: scale)
        do {
            try FileManager.default.createDirectory(at: thumbnailDirectory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch {
            // 磁盘缓存失败只影响下次是否重新下载，不打断当前缩略图展示。
        }
    }
}

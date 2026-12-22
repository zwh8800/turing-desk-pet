import Combine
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
    @Published private(set) var message = "点击读取公开目录；不会发送 Agent 数据。"
    let cache: URL

    init(cache: URL) {
        self.cache = cache
        if let data = try? Self.readCache(cache), let manifest = try? Self.decode(data) {
            pets = manifest.pets
            message = "使用本机缓存 · \(pets.count) 个桌宠"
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
            message = "公开目录已更新 · \(pets.count) 个桌宠"
        } catch is CancellationError {
            message = "已取消，保留本机目录。"
        } catch {
            message = "目录读取失败，保留本机缓存；可稍后重试。"
        }
    }
}

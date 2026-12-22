import Combine
import Darwin
import Foundation

struct WeatherCity: Codable, Equatable, Identifiable {
    let id: Int
    let name: String
    let admin: String
    let country: String
    let latitude: Double
    let longitude: Double

    func validate() throws {
        guard (0...9_007_199_254_740_991).contains(id), !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              [name, admin, country].allSatisfy({ $0.count <= 128 && !$0.contains("\0") }),
              latitude.isFinite, longitude.isFinite, (-90...90).contains(latitude), (-180...180).contains(longitude) else {
            throw ConfigurationStore.StoreError.invalid
        }
    }

    var label: String { [name, admin, country].filter { !$0.isEmpty }.joined(separator: " · ") }
    var wire: [String: Any] {
        ["id": id, "name": name, "admin": admin, "country": country, "latitude": latitude, "longitude": longitude]
    }
}

struct AppConfiguration: Codable, Equatable {
    var schemaVersion = 1
    var revision = 0
    var brightness = 100
    var petPath: String? = nil
    var followSleep = true
    var animation = true
    var showTitles = true
    var doneSeconds = 20
    var failedSeconds = 30
    var weatherEnabled = true
    var weatherCity: WeatherCity? = nil

    enum CodingKeys: String, CodingKey {
        case schemaVersion, revision, brightness, petPath, followSleep, animation, showTitles, doneSeconds, failedSeconds
        case weatherEnabled, weatherCity
    }

    init() {}

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        schemaVersion = try values.decode(Int.self, forKey: .schemaVersion)
        revision = try values.decodeIfPresent(Int.self, forKey: .revision) ?? 0
        brightness = try values.decodeIfPresent(Int.self, forKey: .brightness) ?? 100
        petPath = try values.decodeIfPresent(String.self, forKey: .petPath)
        followSleep = try values.decodeIfPresent(Bool.self, forKey: .followSleep) ?? true
        animation = try values.decodeIfPresent(Bool.self, forKey: .animation) ?? true
        showTitles = try values.decodeIfPresent(Bool.self, forKey: .showTitles) ?? true
        doneSeconds = try values.decodeIfPresent(Int.self, forKey: .doneSeconds) ?? 20
        failedSeconds = try values.decodeIfPresent(Int.self, forKey: .failedSeconds) ?? 30
        weatherEnabled = values.contains(.weatherEnabled) ? try values.decode(Bool.self, forKey: .weatherEnabled) : true
        weatherCity = try values.decodeIfPresent(WeatherCity.self, forKey: .weatherCity)
    }

    var wire: [String: Any] {
        ["schemaVersion": schemaVersion, "revision": revision, "brightness": brightness,
         "petPath": petPath as Any? ?? NSNull(), "followSleep": followSleep,
         "animation": animation, "showTitles": showTitles,
         "doneSeconds": doneSeconds, "failedSeconds": failedSeconds,
         "weatherEnabled": weatherEnabled, "weatherCity": weatherCity?.wire as Any? ?? NSNull()]
    }

    func validate() throws {
        guard schemaVersion == 1, (0...9_007_199_254_740_991).contains(revision),
              (0...100).contains(brightness), (5...120).contains(doneSeconds),
              (5...120).contains(failedSeconds),
              petPath == nil || (petPath!.hasPrefix("/") && petPath!.count <= 4096 && !petPath!.contains("\0")) else {
            throw ConfigurationStore.StoreError.invalid
        }
        try weatherCity?.validate()
    }
}

@MainActor
final class ConfigurationStore: ObservableObject {
    enum StoreError: Error { case invalid, changed, unavailable }

    @Published private(set) var desired = AppConfiguration()
    @Published private(set) var issue = ""
    @Published private(set) var blocked = false
    let directory: URL
    var url: URL { directory.appendingPathComponent("config.json") }
    private var lastData: Data?

    init(directory: URL) {
        self.directory = directory
        do {
            lastData = try readExisting()
            if let data = lastData {
                let object = try JSONSerialization.jsonObject(with: data) as? [String: Any]
                guard let object, Set(object.keys).isSubset(of: Set(AppConfiguration().wire.keys)),
                      object["schemaVersion"] as? Int == 1 else { throw StoreError.invalid }
                let settings = try JSONDecoder().decode(AppConfiguration.self, from: data)
                try settings.validate()
                desired = settings
            }
        } catch {
            issue = "配置损坏、版本不支持或无法读取；已保留原文件，禁止覆盖。"
            blocked = true
        }
    }

    private func readExisting() throws -> Data? {
        var entry = stat()
        if lstat(url.path, &entry) != 0 {
            if errno == ENOENT { return nil }
            throw StoreError.unavailable
        }
        guard entry.st_mode & S_IFMT == S_IFREG else { throw StoreError.invalid }
        let descriptor = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard descriptor >= 0 else { throw StoreError.unavailable }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == getuid(), info.st_size <= 16 * 1024 else { throw StoreError.invalid }
        return try handle.readToEnd() ?? Data()
    }

    func save(_ settings: AppConfiguration) throws {
        guard !blocked else { throw StoreError.invalid }
        try settings.validate()
        guard settings.revision > desired.revision else { throw StoreError.invalid }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        guard try readExisting() == lastData else { throw StoreError.changed }
        let data = try JSONSerialization.data(withJSONObject: settings.wire, options: [.sortedKeys])
        let temporary = directory.appendingPathComponent(".config-\(UUID().uuidString)")
        let descriptor = Darwin.open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { throw StoreError.unavailable }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer {
            try? handle.close()
            try? FileManager.default.removeItem(at: temporary)
        }
        try handle.write(contentsOf: data)
        try handle.synchronize()
        guard try readExisting() == lastData else { throw StoreError.changed }
        guard Darwin.rename(temporary.path, url.path) == 0 else { throw StoreError.unavailable }
        lastData = data
        desired = settings
        issue = ""
    }
}

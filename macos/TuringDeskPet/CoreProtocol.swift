import Foundation

struct CoreSnapshot: Decodable {
    struct Scene: Decodable {
        let kind: String
        let source: String?
    }
    struct Source: Decodable {
        let event: String
        let receivedAt: Double
    }
    struct Weather: Decodable {
        let status: String
        let city: String?
        let text: String?
        let fetchedAt: Double?
    }
    let weather: Weather?
    let activeRevision: Int
    let displayedRevision: Int?
    let paused: Bool
    let screen: String
    let scene: Scene
    let sources: [String: Source]
}

struct DiagnosticReport: Encodable {
    let version = 1
    let generatedAt: Date
    let appVersion: String
    let coreState: String
    let desiredRevision: Int
    let activeRevision: Int?
    let displayedRevision: Int?
    let paused: Bool?
    let screen: String?
    let weatherEnabled: Bool
    let weatherStatus: String?
    let sourceEvents: [String: String]

    init(snapshot: CoreSnapshot?, desiredRevision: Int, weatherEnabled: Bool,
         coreState: String, appVersion: String, now: Date = Date()) {
        generatedAt = now
        self.appVersion = appVersion
        self.coreState = coreState
        self.desiredRevision = desiredRevision
        self.weatherEnabled = weatherEnabled
        activeRevision = snapshot?.activeRevision
        displayedRevision = snapshot?.displayedRevision
        paused = snapshot?.paused
        screen = snapshot?.screen
        weatherStatus = snapshot?.weather?.status
        sourceEvents = (snapshot?.sources ?? [:]).filter { ["dsh", "codex"].contains($0.key) }.mapValues(\.event)
    }
}

/// 素材 manifest 中可展示的短文本；由核心清洗后随预览结果返回。
struct PetDetails: Decodable, Equatable {
    let name: String
    let description: String
    let author: String?
    let kind: String?
    let tags: [String]
    let vibes: [String]

    init(name: String, description: String = "", author: String? = nil, kind: String? = nil,
         tags: [String] = [], vibes: [String] = []) {
        self.name = name
        self.description = description
        self.author = author
        self.kind = kind
        self.tags = tags
        self.vibes = vibes
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        description = try container.decodeIfPresent(String.self, forKey: .description) ?? ""
        author = try container.decodeIfPresent(String.self, forKey: .author)
        kind = try container.decodeIfPresent(String.self, forKey: .kind)
        tags = try container.decodeIfPresent([String].self, forKey: .tags) ?? []
        vibes = try container.decodeIfPresent([String].self, forKey: .vibes) ?? []
    }

    private enum CodingKeys: String, CodingKey {
        case name, description, author, kind, tags, vibes
    }

    /// 标签与氛围合并去重（忽略大小写），优先保留标签的写法。
    var keywords: [String] {
        var seen = Set<String>()
        var result: [String] = []
        for value in tags + vibes {
            let key = value.lowercased()
            if seen.insert(key).inserted { result.append(value) }
        }
        return result
    }
}

struct CoreMessage: Decodable {
    let controlVersion: Int
    let type: String
    let status: String?
    let code: String?
    let requestId: String?
    let ok: Bool?
    let phase: String?
    let revision: Int?
    let filename: String?
    let snapshot: CoreSnapshot?
    let name: String?
    let description: String?
    let author: String?
    let kind: String?
    let tags: [String]?
    let vibes: [String]?

    var petDetails: PetDetails? {
        guard let name else { return nil }
        return PetDetails(name: name, description: description ?? "", author: author, kind: kind,
                          tags: tags ?? [], vibes: vibes ?? [])
    }

    static func decode(_ data: Data) -> CoreMessage? {
        guard data.count <= 16 * 1024,
              let message = try? JSONDecoder().decode(CoreMessage.self, from: data),
              message.controlVersion == 1,
              ["status", "error", "ack", "result", "snapshot"].contains(message.type) else { return nil }
        return message
    }
}

final class CoreLineReader {
    private var buffer = Data()
    private var discarding = false
    private let lock = NSLock()

    func consume(_ data: Data) -> [CoreMessage] {
        lock.lock()
        defer { lock.unlock() }
        var messages: [CoreMessage] = []
        for byte in data {
            if byte == 10 {
                if !discarding, let message = CoreMessage.decode(buffer) {
                    messages.append(message)
                }
                buffer.removeAll(keepingCapacity: true)
                discarding = false
            } else if !discarding {
                if buffer.count < 16 * 1024 {
                    buffer.append(byte)
                } else {
                    buffer.removeAll(keepingCapacity: true)
                    discarding = true
                }
            }
        }
        return messages
    }
}

struct RestartBudget {
    private var attempts: [Date] = []

    mutating func nextDelay(now: Date = Date()) -> Double? {
        attempts.removeAll { now.timeIntervalSince($0) >= 300 }
        guard attempts.count < 3 else { return nil }
        let delay = [1.0, 3.0, 10.0][attempts.count]
        attempts.append(now)
        return delay
    }

    mutating func reset() {
        attempts.removeAll()
    }
}

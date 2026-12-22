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

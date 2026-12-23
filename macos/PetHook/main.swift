import CryptoKit
import Darwin
import Foundation

let maximumInput = 64 * 1024
let maximumEvent = 16 * 1024
let events = ["UserPromptSubmit": "turn.started", "PermissionRequest": "input.waiting",
              "PostToolUse": "turn.progress", "Stop": "turn.finished", "Interrupt": "turn.interrupted",
              "SessionEnd": "session.ended"]

func clipped(_ value: Any?, _ limit: Int) -> String? {
    guard let value = value as? String, !value.isEmpty else { return nil }
    return String(String.UnicodeScalarView(value.unicodeScalars.prefix(limit)))
}

func wait(_ descriptor: Int32, for events: Int16, until deadline: UInt64) -> Bool {
    while DispatchTime.now().uptimeNanoseconds < deadline {
        let remaining = deadline - min(deadline, DispatchTime.now().uptimeNanoseconds)
        var item = pollfd(fd: descriptor, events: events, revents: 0)
        let result = poll(&item, 1, Int32(max(1, remaining / 1_000_000)))
        if result > 0 { return item.revents & (events | Int16(POLLHUP)) != 0 }
        if result == 0 || errno != EINTR { return false }
    }
    return false
}

func readInput() -> Data? {
    let deadline = DispatchTime.now().uptimeNanoseconds + 200_000_000
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while wait(STDIN_FILENO, for: Int16(POLLIN), until: deadline) {
        let count = Darwin.read(STDIN_FILENO, &buffer, buffer.count)
        if count == 0 { return data }
        if count < 0 { if errno == EINTR { continue }; return nil }
        guard count <= maximumInput - data.count else { return nil }
        data.append(contentsOf: buffer.prefix(count))
    }
    return nil
}

func sessionTitle(_ session: String) -> String? {
    let environment = ProcessInfo.processInfo.environment
    let home = environment["CODEX_HOME"].flatMap { $0.isEmpty ? nil : $0 }
        ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".codex").path
    let path = URL(fileURLWithPath: home).appendingPathComponent("session_index.jsonl").path
    let descriptor = Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return nil }
    defer { Darwin.close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_size >= 0 else { return nil }
    let limit = 4 * 1024 * 1024
    let offset = max(0, info.st_size - off_t(limit))
    guard lseek(descriptor, offset, SEEK_SET) >= 0 else { return nil }
    var bytes = [UInt8](repeating: 0, count: min(limit, Int(info.st_size)))
    let count = Darwin.read(descriptor, &bytes, bytes.count)
    guard count >= 0 else { return nil }
    var lines = Data(bytes.prefix(count)).split(separator: 10)
    if offset > 0, !lines.isEmpty { lines.removeFirst() }
    var title: String?
    for line in lines where line.count <= maximumInput {
        guard let record = (try? JSONSerialization.jsonObject(with: Data(line))) as? [String: Any],
              record["id"] as? String == session else { continue }
        title = clipped((record["thread_name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), 512)
    }
    return title
}

func translate(_ payload: Any, at: Int64) -> [String: Any]? {
    guard let payload = payload as? [String: Any], let kind = payload["hook_event_name"] as? String,
          let event = events[kind], let session = clipped(payload["session_id"], 256) else { return nil }
    let turn = clipped(payload["turn_id"], 256)
    guard kind == "SessionEnd" || turn != nil else { return nil }
    var result: [String: Any] = ["v": 2, "source": "codex", "event": event, "session_id": session, "at": at]
    if kind != "SessionEnd", let turn { result["turn_id"] = turn }
    let cwd = clipped(payload["cwd"], 1024)
    if let cwd { result["cwd"] = cwd }
    let fallback = cwd.flatMap { clipped(URL(fileURLWithPath: $0).lastPathComponent, 512) ?? clipped($0, 512) }
    if let title = sessionTitle(session) ?? fallback { result["title"] = title }
    if kind == "PermissionRequest" {
        let raw = "codex:\(session):\(turn!):permission"
        let request = raw.unicodeScalars.count <= 256 ? raw
            : "codex:" + SHA256.hash(data: Data(raw.utf8)).map { String(format: "%02x", $0) }.joined()
        let tool = clipped(payload["tool_name"], 128)
        result["request_id"] = request
        result["summary"] = "需要你批准：\(tool ?? "工具调用")"
        var detail: [String: String] = ["request_kind": "approval"]
        if let tool { detail["tool"] = tool }
        result["detail"] = detail
    } else if kind == "Stop" {
        result["summary"] = "本轮结束"
        result["detail"] = ["result": "ended"]
    }
    return result
}

func send(_ event: [String: Any]) {
    guard var data = try? JSONSerialization.data(withJSONObject: event), data.count + 1 <= maximumEvent else { return }
    data.append(10)
    let path = ProcessInfo.processInfo.environment["TURING_PET_SOCKET"]
        ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/turing-desk-pet/petd.sock").path
    var address = sockaddr_un()
    address.sun_family = sa_family_t(AF_UNIX)
    address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
    let pathBytes = Array(path.utf8) + [0]
    guard path.hasPrefix("/"), !path.contains("\0"), pathBytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { return }
    withUnsafeMutableBytes(of: &address.sun_path) { buffer in buffer.copyBytes(from: pathBytes) }
    let descriptor = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
    guard descriptor >= 0 else { return }
    defer { Darwin.close(descriptor) }
    var noPipe: Int32 = 1
    guard setsockopt(descriptor, SOL_SOCKET, SO_NOSIGPIPE, &noPipe, socklen_t(MemoryLayout.size(ofValue: noPipe))) == 0,
          fcntl(descriptor, F_SETFL, O_NONBLOCK) == 0 else { return }
    let deadline = DispatchTime.now().uptimeNanoseconds + 100_000_000
    let connected = withUnsafePointer(to: &address) { pointer in
        pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            Darwin.connect(descriptor, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
        }
    }
    if connected != 0 {
        guard errno == EINPROGRESS, wait(descriptor, for: Int16(POLLOUT), until: deadline) else { return }
        var error: Int32 = 0
        var length = socklen_t(MemoryLayout.size(ofValue: error))
        guard getsockopt(descriptor, SOL_SOCKET, SO_ERROR, &error, &length) == 0, error == 0 else { return }
    }
    data.withUnsafeBytes { bytes in
        var offset = 0
        while offset < bytes.count, DispatchTime.now().uptimeNanoseconds < deadline {
            let sent = Darwin.send(descriptor, bytes.baseAddress!.advanced(by: offset), bytes.count - offset, 0)
            if sent > 0 { offset += sent }
            else if sent < 0 && errno == EINTR { continue }
            else if sent < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) {
                if !wait(descriptor, for: Int16(POLLOUT), until: deadline) { return }
            } else { return }
        }
    }
}

if let data = readInput(), let payload = try? JSONSerialization.jsonObject(with: data),
   let event = translate(payload, at: Int64(Date().timeIntervalSince1970 * 1000)) {
    send(event)
}
exit(0)

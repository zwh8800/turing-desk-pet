import Darwin
import Foundation

final class InstanceLock {
    private var descriptor: Int32 = -1

    func acquire(directory: URL) throws {
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        let path = directory.appendingPathComponent("native-app.lock").path
        let fd = Darwin.open(path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw LockError.unavailable }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_uid == getuid(),
              (info.st_mode & S_IFMT) == S_IFREG, info.st_nlink == 1 else {
            Darwin.close(fd)
            throw LockError.unavailable
        }
        guard fchmod(fd, 0o600) == 0 else {
            Darwin.close(fd)
            throw LockError.unavailable
        }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            let conflict = errno == EWOULDBLOCK
            Darwin.close(fd)
            throw conflict ? LockError.alreadyRunning : LockError.unavailable
        }
        descriptor = fd
    }

    func release() {
        if descriptor >= 0 {
            Darwin.close(descriptor)
            descriptor = -1
        }
    }

    deinit { release() }

    enum LockError: Error {
        case alreadyRunning
        case unavailable
    }
}

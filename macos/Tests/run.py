"""用本机 Swift 编译器验证协议和真实核心生命周期，不需要 XCTest。"""

import json
import os
from pathlib import Path
import plistlib
import select
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
SOURCE = ROOT / "macos" / "TuringDeskPet"
TESTS = ROOT / "macos" / "Tests"
CORE = BUILD / "core" / "pet-core"


def run(arguments):
    subprocess.run(list(map(str, arguments)), cwd=ROOT, check=True)


def test_interrupted_configuration(executable):
    with tempfile.TemporaryDirectory(prefix="turing-save-", dir="/private/tmp") as path:
        directory = Path(path)
        endpoint = directory / "petd.sock"
        with subprocess.Popen([executable, "--crash-after-save", path], cwd=ROOT, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as first:
            try:
                assert select.select([first.stdout], [], [], 35)[0], "测试进程未就绪"
                ready = first.stdout.readline()
                assert ready == "ready\n", ready
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(3)
                    client.connect(str(endpoint))
                    sol_local, local_peerpid = 0, 0x002
                    core_pid, = struct.unpack("=i", client.getsockopt(sol_local, local_peerpid, 4))
                children = subprocess.check_output(["/usr/bin/pgrep", "-P", str(first.pid)], text=True, timeout=5)
                assert children.split() == [str(core_pid)]
                output, _ = first.communicate("save\n", timeout=35)
                print(output, end="", flush=True)
                assert first.returncode == 42 and "核心仍在 revision 0" in output
            finally:
                if first.poll() is None:
                    first.kill()
                    first.wait(timeout=5)

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                os.kill(core_pid, 0)
            except ProcessLookupError:
                if not endpoint.exists():
                    break
            time.sleep(0.05)
        else:
            raise AssertionError("管道 EOF 后旧核心或 socket 未清理")
        screen = directory / "screen.json"
        off = json.loads(screen.read_text())
        assert not off["connected"] and not off["powered"] and off["fullFrames"] >= 1
        print("旧核心收到 EOF 后退出、关假屏并清理 socket", flush=True)

        config = directory / "config.json"
        original = config.read_bytes()
        identity = config.stat()
        frame = directory / "screen.png"
        previous = frame.stat().st_ino
        assert stat.S_IMODE(identity.st_mode) == 0o600
        run([executable, "--resume-after-save", path])
        current = config.stat()
        assert config.read_bytes() == original and (current.st_ino, current.st_mtime_ns, current.st_mode) == (
            identity.st_ino, identity.st_mtime_ns, identity.st_mode)
        assert frame.stat().st_ino != previous and not endpoint.exists()
        off = json.loads(screen.read_text())
        assert not off["connected"] and not off["powered"] and off["fullFrames"] >= 1
        print("新核心首次出图使用已保存配置，未重写 0600 配置；退出后假屏关闭", flush=True)


def main():
    if not (CORE / "pet-core").is_file():
        raise SystemExit("请先运行 packaging/build.py 构建核心")
    # SwiftUIMacros 的插件服务在部分受限环境里会被 sandbox-exec 拒绝；这里只编译本地测试代码。
    compiler = ["/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-disable-sandbox"]
    shared = [SOURCE / "CoreProtocol.swift", SOURCE / "InstanceLock.swift", SOURCE / "ConfigurationStore.swift"]
    protocol_tests = BUILD / "native-tests"
    run([*compiler, *shared, SOURCE / "HookInstaller.swift", TESTS / "HookTests.swift", TESTS / "main.swift", "-o", protocol_tests])
    run([protocol_tests])
    migration_tests = BUILD / "migration-tests"
    run([*compiler, "-parse-as-library", SOURCE / "HookInstaller.swift", SOURCE / "LegacyMigration.swift",
         TESTS / "MigrationTests.swift", "-o", migration_tests])
    run([migration_tests])
    with tempfile.TemporaryDirectory(prefix="native-tests-", dir=BUILD) as temporary:
        contents = Path(temporary) / "SupervisorTests.app" / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        (contents / "Resources").mkdir()
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleExecutable": "SupervisorTests",
            "CFBundleIdentifier": "com.turing-desk-pet.supervisor-tests",
            "CFBundlePackageType": "APPL",
        }))
        executable = contents / "MacOS" / "SupervisorTests"
        run([*compiler, "-parse-as-library", *shared, SOURCE / "CoreSupervisor.swift",
             SOURCE / "PetdexClient.swift", SOURCE / "PetLibrary.swift", SOURCE / "PetSettingsView.swift", SOURCE / "WeatherSettingsView.swift",
             SOURCE / "SettingsWindow.swift", SOURCE / "SystemSettingsView.swift", SOURCE / "HookInstaller.swift", SOURCE / "AgentSettingsView.swift", SOURCE / "LegacyMigration.swift", SOURCE / "MigrationSettingsView.swift", TESTS / "MaterialTests.swift", TESTS / "StartupTests.swift", TESTS / "SupervisorTests.swift", "-o", executable])
        run([executable, "--startup-tests"])
        (contents / "Resources" / "pet-core").symlink_to(CORE, target_is_directory=True)
        result = subprocess.run([str(executable)], cwd=ROOT, text=True, capture_output=True)
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        result.check_returncode()
        if "AttributeGraph: cycle detected" in result.stdout + result.stderr:
            raise AssertionError("原生窗口出现 SwiftUI 更新循环")
        test_interrupted_configuration(executable)


if __name__ == "__main__":
    main()

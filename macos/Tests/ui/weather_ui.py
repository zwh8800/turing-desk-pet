import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from driver import ROOT, UI, ensure as ensure_driver

assert sys.argv[1:] in ([], ["edges"], ["source"])
EDGES = bool(sys.argv[1:])
SOURCE = sys.argv[1:] == ["source"]
PREFIX = "weather-source-ui" if SOURCE else "weather-edge-ui" if EDGES else "weather-ui"
HOME = Path.home()
PATHS = [HOME / "Library/LaunchAgents/com.turing-desk-pet.daemon.plist",
         HOME / ".codex/hooks.json", HOME / ".codex/config.toml",
         HOME / "Library/Application Support/turing-desk-pet/config.json",
         HOME / "Library/Preferences/com.turing-desk-pet.app.plist"]


def identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    assert stat.S_ISREG(info.st_mode)
    return [info.st_ino, info.st_mode, info.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest()]


def old_pid():
    text = subprocess.check_output(["/bin/launchctl", "print", f"gui/{os.getuid()}/com.turing-desk-pet.daemon"], text=True)
    match = re.search(r"^\s*pid = (\d+)$", text, re.M)
    assert match
    return int(match[1])


def processes():
    text = subprocess.check_output(["/bin/ps", "-ww", "-eo", "pid=,ppid=,comm="], text=True)
    rows = []
    for line in text.splitlines():
        parts = line.strip().split(maxsplit=2)
        if len(parts) == 3:
            rows.append((int(parts[0]), int(parts[1]), Path(parts[2]).resolve()))
    return rows


sys.path.insert(0, str(ROOT))
from pet.screen_state import read_screen_state
assert read_screen_state() == (False, False), "桌面锁定或主屏休眠，未启动天气窗口"
before_pid = old_pid()
before = [identity(path) for path in PATHS]
scratch = Path(tempfile.mkdtemp(prefix="turing-weather-ls-", dir="/private/tmp"))
os.chmod(scratch, 0o700)
app = scratch / "WeatherCityFixture.app"
contents = app / "Contents"
executable = contents / "MacOS/WeatherCityFixture"
executable.parent.mkdir(parents=True)
resources = contents / "Resources"
resources.mkdir()
core = (ROOT / "build/core/pet-core/pet-core").resolve()
if not core.is_file():
    raise SystemExit(f"缺少测试核心 {core}，先运行 macos/Tests/run.py")
(resources / "pet-core").symlink_to(core.parent, target_is_directory=True)
(contents / "Info.plist").write_bytes(plistlib.dumps({
    "CFBundleName": "Weather City Fixture", "CFBundleDisplayName": "Weather City Fixture",
    "CFBundleExecutable": executable.name, "CFBundleIdentifier": "com.turing-desk-pet.weather-ui-fixture",
    "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "LSUIElement": True,
    "NSHighResolutionCapable": True,
}))
home = scratch / "home"
home.mkdir(mode=0o700)
source = ROOT / "macos/TuringDeskPet"
sources = sorted(path for path in source.glob("*.swift") if path.name != "TuringDeskPetApp.swift")
print(f"隔离验收目录：{scratch}", flush=True)
flags = (["-D", "WEATHER_EDGE_UI"] if EDGES else []) + (["-D", "WEATHER_SOURCE_UI"] if SOURCE else [])
subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-parse-as-library", *flags, *sources,
                UI / "WeatherCityUI.swift", "-o", executable], cwd=ROOT, check=True, timeout=65)
driver = ensure_driver()
report = json.loads(subprocess.check_output([driver, "launch-isolated", app, home,
                                              "--preview-output", scratch], text=True, timeout=25))
assert report["accessory"] and report["finishedLaunching"]
pid = report["pid"]
core_pids = set()


def running():
    rows = processes()
    core_pids.update(child for child, parent, path in rows if parent == pid and path == core)
    return any(child == pid and path == executable.resolve() for child, _, path in rows)


status = 1
try:
    deadline = time.monotonic() + 110
    while running() and time.monotonic() < deadline:
        time.sleep(0.1)
    if running():
        raise TimeoutError("隔离天气 App 未在期限内退出")
    result = scratch / "result.txt"
    if not result.is_file():
        raise RuntimeError("隔离天气 App 未写入验收结果")
    status = int(result.read_text())
finally:
    if running():
        subprocess.run([driver, "quit", app, str(pid)], check=True, timeout=15)
    deadline = time.monotonic() + 25
    while any(child in core_pids and path == core for child, _, path in processes()) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not any(child in core_pids and path == core for child, _, path in processes()), "验收核心未退出，保留目录"
    assert not (scratch / "isolated-state/petd.sock").exists(), "验收 socket 未清理，保留目录"
    assert old_pid() == before_pid and [identity(path) for path in PATHS] == before, "真实服务或文件变化，保留目录"
    log = scratch / "ui.log"
    if log.is_file():
        print(log.read_text(), end="", flush=True)
    record = {"directory": str(scratch), "pid": pid, "corePIDs": sorted(core_pids), "oldPID": before_pid,
              "status": status, "realFilesAndOldPIDUnchanged": True, "normalExitNoRemnants": True,
              "sourceIsFixture": True, "previewOnly": True}
    result_path = ROOT / f"build/{PREFIX}-result.json"
    result_path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    os.chmod(result_path, 0o600)
    if status == 0:
        output = ROOT / f"build/{PREFIX}-artifacts"
        output.mkdir(exist_ok=True, mode=0o700)
        for path in [*scratch.glob("*.png"), log]:
            if path.is_file():
                shutil.copyfile(path, output / path.name)
                os.chmod(output / path.name, 0o600)
        shutil.rmtree(scratch)
raise SystemExit(status)

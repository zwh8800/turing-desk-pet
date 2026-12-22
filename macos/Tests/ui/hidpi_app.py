import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

from PIL import Image

from driver import ROOT, ensure as ensure_driver

DRIVER = ensure_driver()
SOURCE = Path(os.environ.get("TURING_APP", ROOT / "build/DerivedData/Build/Products/Release/Turing 桌宠.app"))
HOME = Path.home()
PATHS = [HOME / "Library/LaunchAgents/com.turing-desk-pet.daemon.plist",
         HOME / ".codex/hooks.json", HOME / ".codex/config.toml",
         HOME / "Library/Application Support/turing-desk-pet/config.json",
         HOME / "Library/Preferences/com.turing-desk-pet.app.plist",
         HOME / "Downloads/abg.zip"]
SESSION = ROOT / "build/hidpi-app-session.json"


def identity(path):
    if not path.exists():
        return None
    info = path.lstat()
    assert stat.S_ISREG(info.st_mode)
    return [info.st_ino, info.st_mode, info.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest()]


def old_pid():
    text = subprocess.check_output(["/bin/launchctl", "print", f"gui/{os.getuid()}/com.turing-desk-pet.daemon"], text=True)
    match = re.search(r"^\s*pid = (\d+)$", text, re.M)
    assert match
    return int(match[1])


def own_processes(app):
    executable = (app / "Contents/MacOS/TuringDeskPet").resolve()
    core = (app / "Contents/Resources/pet-core/pet-core").resolve()
    rows = subprocess.check_output(["/bin/ps", "-ww", "-eo", "pid=,ppid=,comm="], text=True)
    result = []
    for line in rows.splitlines():
        fields = line.strip().split(maxsplit=2)
        if len(fields) == 3 and Path(fields[2]).resolve() in {executable, core}:
            result.append((int(fields[0]), int(fields[1]), Path(fields[2]).resolve()))
    return result


def quit_app(app):
    executable = (app / "Contents/MacOS/TuringDeskPet").resolve()
    for pid, _, path in own_processes(app):
        if path == executable:
            subprocess.run([DRIVER, "quit", app, str(pid)], check=True, timeout=10)
    deadline = time.monotonic() + 30
    while own_processes(app) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not own_processes(app), "测试 App 或核心尚未退出，保留目录"


def check_real(record):
    assert old_pid() == record["oldPID"]
    assert [identity(path) for path in PATHS] == record["identities"], "真实文件发生变化，保留记录"


if len(sys.argv) != 2 or sys.argv[1] not in ("launch", "finish"):
    raise SystemExit("仅支持 launch / finish")
if sys.argv[1] == "launch":
    folder = Path(tempfile.mkdtemp(prefix="turing-hidpi-ui-", dir="/private/tmp"))
    os.chmod(folder, 0o700)
    app = folder / "Turing 桌宠.app"
    preview = folder / "preview"
    home = folder / "home"
    record = {"directory": str(folder), "oldPID": old_pid(), "identities": [identity(path) for path in PATHS]}
    try:
        home.mkdir(mode=0o700)
        preview.mkdir(mode=0o700)
        shutil.copytree(SOURCE, app, symlinks=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
        (preview / "config.json").write_text(json.dumps({"schemaVersion": 1, "revision": 0,
                                                       "animation": False, "weatherEnabled": False}))
        os.chmod(preview / "config.json", 0o600)
        launched = json.loads(subprocess.check_output([DRIVER, "launch-isolated", app, home,
                                                       "-onboardingFinished", "YES", "--preview-output", preview,
                                                       "--show-settings"], text=True, timeout=25))
        assert launched["accessory"] and launched["finishedLaunching"] and launched["windows"]
        deadline = time.monotonic() + 40
        while not (preview / "screen.png").is_file():
            assert own_processes(app) and time.monotonic() < deadline
            time.sleep(0.1)
        rows = own_processes(app)
        core = (app / "Contents/Resources/pet-core/pet-core").resolve()
        cores = [(pid, parent) for pid, parent, path in rows if path == core]
        assert len(rows) == 2 and len(cores) == 1 and cores[0][1] == launched["pid"]
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(preview / "petd.sock"))
            assert struct.unpack("=i", client.getsockopt(0, 2, 4))[0] == cores[0][0]
        command = subprocess.check_output(["/bin/ps", "-ww", "-p", str(cores[0][0]), "-o", "command="], text=True)
        match = re.search(r"(?:^|\s)--preview-output\s+(\S+)", command)
        assert match and Path(match[1]).resolve() == preview.resolve()
        with Image.open(preview / "screen.png") as frame:
            assert frame.size == (480, 320)
        record.update(pid=launched["pid"], corePID=cores[0][0], startup=launched,
                      previewOnly=True, physicalScreenUnchanged=True)
        check_real(record)
        SESSION.write_text(json.dumps(record, ensure_ascii=False, indent=2))
        os.chmod(SESSION, 0o600)
        print(json.dumps({key: record[key] for key in ("directory", "pid", "corePID", "oldPID", "previewOnly")}, ensure_ascii=False))
    except BaseException:
        quit_app(app)
        check_real(record)
        shutil.rmtree(folder)
        raise
elif sys.argv[1] == "finish":
    record = json.loads(SESSION.read_text())
    folder = Path(record["directory"]).resolve()
    assert folder.parent == Path("/private/tmp").resolve() and folder.name.startswith("turing-hidpi-ui-")
    app = folder / "Turing 桌宠.app"
    preview = folder / "preview"
    quit_app(app)
    check_real(record)
    assert not (preview / "petd.sock").exists()
    screen = json.loads((preview / "screen.json").read_text())
    assert not screen["connected"] and not screen["powered"]
    record.update(normalExitNoRemnants=True, realFilesAndOldPIDUnchanged=True, exitScreen=screen)
    (ROOT / "build/hidpi-app-result.json").write_text(json.dumps(record, ensure_ascii=False, indent=2))
    shutil.rmtree(folder)
    print("HiDPI 验收 App 与核心正常退出，假屏关闭、socket 清理，真实文件与旧服务未变")

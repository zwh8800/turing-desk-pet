"""编译并定位 LaunchServices 启动驱动，供天气 UI 与 HiDPI 验收脚本共用。"""
import subprocess
from pathlib import Path

UI = Path(__file__).resolve().parent
ROOT = UI.parents[2]
DRIVER = ROOT / "build/ui-tests/startup-window"


def ensure() -> Path:
    source = UI / "StartupWindow.swift"
    if DRIVER.is_file() and DRIVER.stat().st_mtime >= source.stat().st_mtime:
        return DRIVER
    DRIVER.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "5", str(source), "-o", str(DRIVER)],
                   cwd=ROOT, check=True, timeout=65)
    return DRIVER

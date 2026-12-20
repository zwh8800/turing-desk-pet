#!/usr/bin/env python3
"""安装、升级、卸载当前用户的桌宠 LaunchAgent。"""

from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pet.pets import PetSkinError, load_petdex  # noqa: E402

LABEL = "com.turing-desk-pet.daemon"
DEFAULT_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
WEATHER_LABEL = "com.turing-desk-pet.weather"
DEFAULT_WEATHER_PLIST = (
    Path.home() / "Library" / "LaunchAgents" / f"{WEATHER_LABEL}.plist"
)
DEFAULT_LOG_DIR = Path.home() / "Library" / "Logs" / "turing-desk-pet"
APP_BUNDLE = REPO_ROOT / "launchd" / "Turing 桌宠.app"
APP_EXECUTABLE = APP_BUNDLE / "Contents" / "MacOS" / "TuringDeskPet"
WEATHER_APP_BUNDLE = REPO_ROOT / "launchd" / "Turing 桌宠天气.app"
WEATHER_APP_EXECUTABLE = (
    WEATHER_APP_BUNDLE / "Contents" / "MacOS" / "TuringDeskPetWeather"
)
# bootout 返回后 launchd 移除旧作业可能超过数秒；只重试 bootstrap，不跳过等待。
BOOTSTRAP_ATTEMPTS = 40
BOOTSTRAP_RETRY_SECONDS = 0.25
LdRunner = Callable[..., subprocess.CompletedProcess[str]]


def _launchctl(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *arguments], capture_output=True, text=True)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _resolve_pet(pet: str | Path | None) -> Path | None:
    if pet is None:
        return None
    resolved = Path(pet).expanduser().resolve()
    try:
        load_petdex(resolved)
    except PetSkinError as exc:
        raise ValueError(str(exc)) from exc
    return resolved


def build_document(
    pet: str | Path | None = None,
    *,
    executable: str | Path = APP_EXECUTABLE,
    log_dir: str | Path = DEFAULT_LOG_DIR,
    repo_root: str | Path = REPO_ROOT,
) -> dict:
    """生成 plist 内容；不访问 launchctl，方便测试和离线检查。"""

    arguments = [str(executable)]
    if pet is not None:
        resolved_pet = Path(pet).expanduser().resolve()
        arguments.extend(["--pet", str(resolved_pet)])
    log_root = Path(log_dir)
    return {
        "Label": LABEL,
        "ProgramArguments": arguments,
        "WorkingDirectory": str(Path(repo_root)),
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(log_root / "petd.log"),
        "StandardErrorPath": str(log_root / "petd.err.log"),
    }


def build_weather_document(
    *,
    executable: str | Path = WEATHER_APP_EXECUTABLE,
    log_dir: str | Path = DEFAULT_LOG_DIR,
    repo_root: str | Path = REPO_ROOT,
) -> dict:
    """独立的天气缓存刷新服务；与屏幕服务分开，不打开 USB 设备。"""

    log_root = Path(log_dir)
    return {
        "Label": WEATHER_LABEL,
        "ProgramArguments": [str(executable)],
        "WorkingDirectory": str(Path(repo_root)),
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(log_root / "weather.log"),
        "StandardErrorPath": str(log_root / "weather.err.log"),
    }


def write_document(path: str | Path, document: dict) -> None:
    """原子写入 plist；保留明确的 Label，避免覆盖无关的服务定义。"""

    destination = Path(path)
    label = document.get("Label")
    if label not in {LABEL, WEATHER_LABEL}:
        raise ValueError(f"拒绝写入未知的 LaunchAgent Label：{label!r}")
    if destination.exists():
        try:
            existing = plistlib.loads(destination.read_bytes())
        except (OSError, plistlib.InvalidFileException) as exc:
            raise ValueError(f"已有 plist 无法读取：{destination}（{exc}）") from exc
        if not isinstance(existing, dict) or existing.get("Label") != label:
            raise ValueError(f"拒绝覆盖不属于 {label} 的 plist：{destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = plistlib.dumps(document, fmt=plistlib.FMT_XML, sort_keys=False)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _restart(
    label: str,
    plist_path: Path,
    launchctl: LdRunner,
    sleep: Callable[[float], None],
) -> int:
    service = f"{_domain()}/{label}"
    launchctl("bootout", service)
    result = None
    for attempt in range(BOOTSTRAP_ATTEMPTS):
        result = launchctl("bootstrap", _domain(), str(plist_path))
        if result.returncode == 0:
            return 0
        if attempt + 1 < BOOTSTRAP_ATTEMPTS:
            # bootout 后 launchd 释放旧作业需要一点时间，立即 bootstrap 可能返回 5。
            sleep(BOOTSTRAP_RETRY_SECONDS)
    detail = (result.stderr or result.stdout or "").strip() if result is not None else ""
    print(
        f"加载 LaunchAgent {label} 失败：{detail or 'launchctl 返回非零'}",
        file=sys.stderr,
    )
    return 1


def install(
    pet: str | Path | None = None,
    *,
    plist_path: str | Path = DEFAULT_PLIST,
    weather_plist_path: str | Path = DEFAULT_WEATHER_PLIST,
    log_dir: str | Path = DEFAULT_LOG_DIR,
    executable: str | Path = APP_EXECUTABLE,
    weather_executable: str | Path = WEATHER_APP_EXECUTABLE,
    launchctl: LdRunner = _launchctl,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """写入两个 plist 并加载服务；已有同 Label 服务会先卸载再加载。"""

    resolved_pet = _resolve_pet(pet)
    destination = Path(plist_path)
    weather_destination = Path(weather_plist_path)
    log_root = Path(log_dir)
    document = build_document(
        resolved_pet,
        executable=executable,
        log_dir=log_root,
    )
    weather_document = build_weather_document(
        executable=weather_executable,
        log_dir=log_root,
    )
    log_root.mkdir(parents=True, exist_ok=True)
    write_document(destination, document)
    write_document(weather_destination, weather_document)
    code = _restart(LABEL, destination, launchctl, sleep)
    if code != 0:
        return code
    return _restart(WEATHER_LABEL, weather_destination, launchctl, sleep)


def uninstall(
    *,
    plist_path: str | Path = DEFAULT_PLIST,
    weather_plist_path: str | Path = DEFAULT_WEATHER_PLIST,
    launchctl: LdRunner = _launchctl,
) -> int:
    """卸载当前用户的两个服务并删除 plist；日志、状态目录和缓存保留。"""

    for label, path in (
        (LABEL, Path(plist_path)),
        (WEATHER_LABEL, Path(weather_plist_path)),
    ):
        launchctl("bootout", f"{_domain()}/{label}")
        path.unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安装或卸载桌宠与天气缓存 LaunchAgent")
    subcommands = parser.add_subparsers(dest="action", required=True)
    install_parser = subcommands.add_parser("install", help="安装、更新并启动屏幕与天气服务")
    install_parser.add_argument(
        "--pet",
        type=Path,
        help="本地 Petdex 素材目录或 zip 压缩包（默认使用内置橘猫）",
    )
    subcommands.add_parser("uninstall", help="停止并删除当前用户的屏幕与天气 LaunchAgent")
    arguments = parser.parse_args(argv)

    try:
        if arguments.action == "install":
            code = install(arguments.pet)
            if code == 0:
                print(
                    f"已安装并启动 {LABEL} 和 {WEATHER_LABEL}；日志目录：{DEFAULT_LOG_DIR}"
                )
            return code
        uninstall()
        print(f"已卸载 {LABEL} 和 {WEATHER_LABEL}")
        return 0
    except (OSError, ValueError) as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

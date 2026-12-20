"""用户级 LaunchAgent 安装器：plist 内容、原子写入、加载与卸载。"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import plistlib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
INSTALL_FILE = ROOT / "launchd" / "install.py"
APP_BUNDLE = ROOT / "launchd" / "Turing 桌宠.app"
APP_EXECUTABLE = (
    APP_BUNDLE / "Contents" / "MacOS" / "TuringDeskPet"
)
WEATHER_APP_BUNDLE = ROOT / "launchd" / "Turing 桌宠天气.app"
WEATHER_APP_EXECUTABLE = (
    WEATHER_APP_BUNDLE / "Contents" / "MacOS" / "TuringDeskPetWeather"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("launchd_install", INSTALL_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = _load_module()


def valid_pet_zip(path: Path) -> Path:
    sheet = Image.new("RGBA", (384, 468), (12, 34, 56, 255))
    with zipfile.ZipFile(path, "w") as bundle:
        image = io.BytesIO()
        sheet.save(image, "WEBP", lossless=True)
        with bundle.open("spritesheet.webp", "w") as handle:
            handle.write(image.getvalue())
        bundle.writestr(
            "pet.json",
            json.dumps(
                {
                    "id": "test-pet",
                    "displayName": "测试桌宠",
                    "spritesheetPath": "spritesheet.webp",
                    "spriteVersionNumber": 1,
                },
                ensure_ascii=False,
            ),
        )
    return path


def fake_launchctl(calls, *, returncode=0, stderr=""):
    def run(*arguments):
        calls.append(arguments)
        return SimpleNamespace(returncode=returncode, stdout="", stderr=stderr)

    return run


def test_build_document_contains_paths_and_service_policy(tmp_path) -> None:
    pet = tmp_path / "abg.zip"
    document = installer.build_document(
        pet,
        executable=APP_EXECUTABLE,
        log_dir=tmp_path / "logs",
        repo_root="/repo",
    )

    assert document == {
        "Label": "com.turing-desk-pet.daemon",
        "ProgramArguments": [
            str(APP_EXECUTABLE),
            "--pet",
            str(pet.resolve()),
        ],
        "WorkingDirectory": "/repo",
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(tmp_path / "logs" / "petd.log"),
        "StandardErrorPath": str(tmp_path / "logs" / "petd.err.log"),
    }
    plain = installer.build_document(
        executable=APP_EXECUTABLE, log_dir=tmp_path, repo_root="/repo"
    )
    assert plain["ProgramArguments"] == [str(APP_EXECUTABLE)]


def test_app_bundle_uses_friendly_login_item_name_and_launcher() -> None:
    info = plistlib.loads((APP_BUNDLE / "Contents" / "Info.plist").read_bytes())

    assert info["CFBundleDisplayName"] == "Turing 桌宠"
    assert info["CFBundleName"] == "Turing 桌宠"
    assert info["CFBundleIdentifier"] == "com.turing-desk-pet.app"
    assert info["CFBundlePackageType"] == "APPL"
    executable = APP_BUNDLE / "Contents" / "MacOS" / info["CFBundleExecutable"]
    assert executable == APP_EXECUTABLE
    assert executable.is_file() and os.access(executable, os.X_OK)
    launcher = executable.read_text(encoding="utf-8")
    assert 'exec "$REPO_ROOT/.venv/bin/python" -m pet.daemon "$@"' in launcher
    icon = APP_BUNDLE / "Contents" / "Resources" / f"{info['CFBundleIconFile']}.icns"
    assert icon.is_file() and icon.stat().st_size > 0


def test_weather_app_bundle_uses_friendly_name_and_watcher_launcher() -> None:
    info = plistlib.loads((WEATHER_APP_BUNDLE / "Contents" / "Info.plist").read_bytes())

    assert info["CFBundleDisplayName"] == "Turing 桌宠天气"
    assert info["CFBundleName"] == "Turing 桌宠天气"
    assert info["CFBundleIdentifier"] == "com.turing-desk-pet.weather.app"
    assert info["CFBundlePackageType"] == "APPL"
    executable = WEATHER_APP_BUNDLE / "Contents" / "MacOS" / info["CFBundleExecutable"]
    assert executable == WEATHER_APP_EXECUTABLE
    assert executable.is_file() and os.access(executable, os.X_OK)
    launcher = executable.read_text(encoding="utf-8")
    assert 'exec "$REPO_ROOT/.venv/bin/python" -m pet.weather --watch "$@"' in launcher
    icon = WEATHER_APP_BUNDLE / "Contents" / "Resources" / f"{info['CFBundleIconFile']}.icns"
    assert icon.is_file() and icon.stat().st_size > 0


def test_build_weather_document_is_independent_from_daemon(tmp_path) -> None:
    document = installer.build_weather_document(
        executable=WEATHER_APP_EXECUTABLE,
        log_dir=tmp_path / "logs",
        repo_root="/repo",
    )

    assert document == {
        "Label": "com.turing-desk-pet.weather",
        "ProgramArguments": [str(WEATHER_APP_EXECUTABLE)],
        "WorkingDirectory": "/repo",
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(tmp_path / "logs" / "weather.log"),
        "StandardErrorPath": str(tmp_path / "logs" / "weather.err.log"),
    }
    assert document["Label"] != installer.LABEL
    assert installer.WEATHER_APP_EXECUTABLE != installer.APP_EXECUTABLE


def test_write_document_is_valid_plist_and_protects_unrelated_file(tmp_path) -> None:
    destination = tmp_path / "LaunchAgents" / "com.turing-desk-pet.daemon.plist"
    document = installer.build_document(log_dir=tmp_path / "logs")

    installer.write_document(destination, document)

    assert plistlib.loads(destination.read_bytes()) == document
    assert destination.read_bytes().startswith(b"<?xml")
    unrelated = dict(document, Label="com.example.other")
    original = plistlib.dumps(unrelated)
    destination.write_bytes(original)
    with pytest.raises(ValueError, match="拒绝覆盖不属于"):
        installer.write_document(destination, document)
    assert destination.read_bytes() == original


def test_install_writes_plist_with_pet_and_bootstraps(tmp_path) -> None:
    plist_path = tmp_path / "agents" / "com.turing-desk-pet.daemon.plist"
    weather_plist_path = tmp_path / "agents" / "com.turing-desk-pet.weather.plist"
    log_dir = tmp_path / "logs"
    calls = []

    code = installer.install(
        valid_pet_zip(tmp_path / "abg.zip"),
        plist_path=plist_path,
        weather_plist_path=weather_plist_path,
        log_dir=log_dir,
        executable=APP_EXECUTABLE,
        weather_executable=WEATHER_APP_EXECUTABLE,
        launchctl=fake_launchctl(calls),
    )

    assert code == 0
    domain = f"gui/{os.getuid()}"
    assert calls == [
        ("bootout", f"{domain}/com.turing-desk-pet.daemon"),
        ("bootstrap", domain, str(plist_path)),
        ("bootout", f"{domain}/com.turing-desk-pet.weather"),
        ("bootstrap", domain, str(weather_plist_path)),
    ]
    document = plistlib.loads(plist_path.read_bytes())
    assert document["Label"] == "com.turing-desk-pet.daemon"
    assert document["RunAtLoad"] is True
    assert document["KeepAlive"] is True
    assert document["ProgramArguments"][-2:] == ["--pet", str((tmp_path / "abg.zip").resolve())]
    assert document["StandardErrorPath"] == str(log_dir / "petd.err.log")
    weather_document = plistlib.loads(weather_plist_path.read_bytes())
    assert weather_document["Label"] == "com.turing-desk-pet.weather"
    assert weather_document["ProgramArguments"] == [str(WEATHER_APP_EXECUTABLE)]
    assert weather_document["RunAtLoad"] is True
    assert weather_document["KeepAlive"] is True
    assert weather_document["StandardOutPath"] == str(log_dir / "weather.log")
    assert weather_document["StandardErrorPath"] == str(log_dir / "weather.err.log")
    assert log_dir.is_dir()


def test_install_reports_invalid_pet_without_touching_plist(tmp_path) -> None:
    plist_path = tmp_path / "com.turing-desk-pet.daemon.plist"
    weather_plist_path = tmp_path / "com.turing-desk-pet.weather.plist"
    calls = []

    with pytest.raises(ValueError, match="桌宠压缩包不存在"):
        installer.install(
            tmp_path / "missing.zip",
            plist_path=plist_path,
            weather_plist_path=weather_plist_path,
            log_dir=tmp_path / "logs",
            launchctl=fake_launchctl(calls),
        )

    assert not plist_path.exists()
    assert not weather_plist_path.exists()
    assert calls == []


def test_install_reports_bootstrap_failure_after_writing_plist(tmp_path, capsys) -> None:
    plist_path = tmp_path / "com.turing-desk-pet.daemon.plist"
    weather_plist_path = tmp_path / "com.turing-desk-pet.weather.plist"
    calls = []
    sleeps = []

    code = installer.install(
        plist_path=plist_path,
        weather_plist_path=weather_plist_path,
        log_dir=tmp_path / "logs",
        executable=APP_EXECUTABLE,
        launchctl=fake_launchctl(calls, returncode=5, stderr="Bootstrap failed: 5"),
        sleep=sleeps.append,
    )

    assert code == 1
    assert "Bootstrap failed: 5" in capsys.readouterr().err
    assert plist_path.is_file()
    assert weather_plist_path.is_file()
    domain = f"gui/{os.getuid()}"
    assert calls == [("bootout", f"{domain}/com.turing-desk-pet.daemon")] + [
        ("bootstrap", domain, str(plist_path))
    ] * installer.BOOTSTRAP_ATTEMPTS
    assert sleeps == [installer.BOOTSTRAP_RETRY_SECONDS] * (
        installer.BOOTSTRAP_ATTEMPTS - 1
    )


def test_install_retries_transient_bootstrap_failure(tmp_path) -> None:
    plist_path = tmp_path / "com.turing-desk-pet.daemon.plist"
    weather_plist_path = tmp_path / "com.turing-desk-pet.weather.plist"
    calls = []
    sleeps = []
    outcomes = iter(
        [
            SimpleNamespace(returncode=5, stdout="", stderr="Bootstrap failed: 5"),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
        ]
    )

    def launchctl(*arguments):
        calls.append(arguments)
        return SimpleNamespace(returncode=0, stdout="", stderr="") if arguments[0] == "bootout" else next(outcomes)

    code = installer.install(
        plist_path=plist_path,
        weather_plist_path=weather_plist_path,
        log_dir=tmp_path / "logs",
        executable=APP_EXECUTABLE,
        launchctl=launchctl,
        sleep=sleeps.append,
    )

    assert code == 0
    domain = f"gui/{os.getuid()}"
    assert calls == [
        ("bootout", f"{domain}/com.turing-desk-pet.daemon"),
        ("bootstrap", domain, str(plist_path)),
        ("bootstrap", domain, str(plist_path)),
        ("bootout", f"{domain}/com.turing-desk-pet.weather"),
        ("bootstrap", domain, str(weather_plist_path)),
    ]
    assert sleeps == [installer.BOOTSTRAP_RETRY_SECONDS]


def test_uninstall_boots_out_and_removes_plist(tmp_path) -> None:
    plist_path = tmp_path / "com.turing-desk-pet.daemon.plist"
    weather_plist_path = tmp_path / "com.turing-desk-pet.weather.plist"
    installer.write_document(
        plist_path, installer.build_document(log_dir=tmp_path / "logs")
    )
    installer.write_document(
        weather_plist_path, installer.build_weather_document(log_dir=tmp_path / "logs")
    )
    calls = []

    code = installer.uninstall(
        plist_path=plist_path,
        weather_plist_path=weather_plist_path,
        launchctl=fake_launchctl(calls, returncode=3),
    )

    assert code == 0
    assert calls == [
        ("bootout", f"gui/{os.getuid()}/com.turing-desk-pet.daemon"),
        ("bootout", f"gui/{os.getuid()}/com.turing-desk-pet.weather"),
    ]
    assert not plist_path.exists()
    assert not weather_plist_path.exists()
    # 未加载时仍可重复卸载。
    assert installer.uninstall(
        plist_path=plist_path,
        weather_plist_path=weather_plist_path,
        launchctl=fake_launchctl([]),
    ) == 0


def test_install_weather_bootstrap_failure_keeps_plists_and_reports(tmp_path, capsys) -> None:
    plist_path = tmp_path / "com.turing-desk-pet.daemon.plist"
    weather_plist_path = tmp_path / "com.turing-desk-pet.weather.plist"
    calls = []

    def launchctl(*arguments):
        calls.append(arguments)
        if arguments[0] == "bootstrap" and arguments[-1] == str(weather_plist_path):
            return SimpleNamespace(returncode=5, stdout="", stderr="weather bootstrap failed")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    code = installer.install(
        plist_path=plist_path,
        weather_plist_path=weather_plist_path,
        log_dir=tmp_path / "logs",
        launchctl=launchctl,
        sleep=lambda _seconds: None,
    )

    assert code == 1
    assert "加载 LaunchAgent com.turing-desk-pet.weather 失败" in capsys.readouterr().err
    assert plist_path.is_file() and weather_plist_path.is_file()
    domain = f"gui/{os.getuid()}"
    assert calls[:2] == [
        ("bootout", f"{domain}/com.turing-desk-pet.daemon"),
        ("bootstrap", domain, str(plist_path)),
    ]
    assert calls[2] == ("bootout", f"{domain}/com.turing-desk-pet.weather")
    assert calls[3:] == [("bootstrap", domain, str(weather_plist_path))] * installer.BOOTSTRAP_ATTEMPTS


def test_main_reports_invalid_pet_as_chinese_error(tmp_path, capsys) -> None:
    code = installer.main(["install", "--pet", str(tmp_path / "missing.zip")])

    assert code == 1
    assert "操作失败：桌宠压缩包不存在" in capsys.readouterr().err

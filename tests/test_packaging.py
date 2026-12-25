import importlib.util
import json
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("release_tools", ROOT / "packaging/release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
BUILD_SPEC = importlib.util.spec_from_file_location("build_tools", ROOT / "packaging/build.py")
build = importlib.util.module_from_spec(BUILD_SPEC)
BUILD_SPEC.loader.exec_module(build)


@pytest.mark.parametrize("name", ["/opt/homebrew/lib/libusb.dylib", "/Users/test/lib.dylib", "../../lib.dylib", "lib.dylib", "@unknown/lib.dylib"])
def test_release_rejects_external_dependencies(name):
    with pytest.raises(ValueError):
        release.check_dependency(name)


def test_release_dependency_and_rpath_parsing():
    output = "binary:\n\t@rpath/Python (compatibility version 3.14.0, current version 3.14.0)\n\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
    assert release.dependencies(output) == ["@rpath/Python", "/usr/lib/libSystem.B.dylib"]
    commands = "cmd LC_ID_DYLIB\ncmdsize 48\nname @rpath/Python (offset 24)\n"
    assert release.install_name(commands) == "@rpath/Python"
    assert release.dependencies(output, release.install_name(commands)) == ["/usr/lib/libSystem.B.dylib"]
    assert release.rpaths("Load command 3\n cmd LC_RPATH\n cmdsize 48\n path @executable_path/_internal (offset 12)\n") == ["@executable_path/_internal"]


def test_release_resolves_only_in_bundle_paths(tmp_path):
    app = tmp_path / "App"
    executable = app / "Contents/MacOS/main"
    binary = app / "Contents/Resources/core/lib/module.so"
    assert release.expand_path("@loader_path/../libusb.dylib", binary, executable, app) == binary.parent.parent / "libusb.dylib"
    assert release.expand_path("@executable_path/../Resources", binary, executable, app) == app / "Contents/Resources"
    with pytest.raises(ValueError):
        release.expand_path("@loader_path/../../../../../outside", binary, executable, app)
    with pytest.raises(ValueError):
        release.expand_path("@rpath/Python", binary, executable, app)


def test_release_rejects_outside_links_and_finds_macho(tmp_path):
    app = tmp_path / "App"
    app.mkdir()
    executable = app / "main"
    executable.write_bytes(bytes.fromhex("cffaedfe") + b"fake binary, never executed")
    (app / "inside").symlink_to(executable)
    assert release.binaries(app) == [executable]
    (app / "outside").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError):
        release.binaries(app)


def test_release_audit_checks_every_binary_without_running_app(tmp_path, monkeypatch):
    app = tmp_path / "App"
    resources = app / "Contents/Resources"
    resources.mkdir(parents=True)
    info = {"CFBundleIdentifier": "com.turing-desk-pet.app", "LSUIElement": True, "CFBundleShortVersionString": "0.2.0"}
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    for bundle in release.SPARKLE_IDENTIFIERS:
        (app / bundle).mkdir(parents=True, exist_ok=True)
    files = [app / "Contents/MacOS/TuringDeskPet", resources / "pet-core/pet-core", resources / "hook/pet-hook"]
    for file in files:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(bytes.fromhex("cffaedfe") + b"fake, never executed")
    for name in ["dsh-plugin/index.js", "notices/components.json", "notices/libusb-LICENSE.txt",
                 "notices/Python-LICENSE.txt", "notices/Sparkle-LICENSE.txt"]:
        file = resources / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{}" if file.suffix == ".json" else "test")
    commands = []
    def run(*arguments):
        commands.append(arguments)
        if arguments[0].endswith("otool") and arguments[1] == "-L":
            return "binary:\n\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
        if "--entitlements" in arguments:
            return plistlib.dumps(release.ADHOC_ENTITLEMENTS).decode()
        return ""
    monkeypatch.setattr(release, "run", run)
    def inspect_signature(arguments, **kwargs):
        if arguments[1] == "-dv":
            bundle = Path(arguments[-1])
            relative = bundle.relative_to(app).as_posix() if bundle != app else ""
            identifier = release.SPARKLE_IDENTIFIERS.get(relative, "com.turing-desk-pet.app")
            return subprocess.CompletedProcess(arguments, 0, "", f"Identifier={identifier}\nSignature=adhoc\n")
        raise AssertionError(arguments)
    monkeypatch.setattr(release.subprocess, "run", inspect_signature)
    report = release.audit(app)
    assert report["binaryCount"] == 3 and report["adHoc"] is True
    assert len([command for command in commands if "--verify" in command]) == 8
    assert len(report["binaries"]) == 3 and all(len(binary["sha256"]) == 64 for binary in report["binaries"])
    assert str(tmp_path) not in json.dumps(report)


@pytest.mark.parametrize("identity", ["-", "Developer ID Application: 测试 (TEAMID)"])
def test_release_signing_keeps_adhoc_python_core_loadable(tmp_path, monkeypatch, identity):
    app = tmp_path / "App"
    core = app / "Contents/Resources/pet-core/pet-core"
    main = app / "Contents/MacOS/TuringDeskPet"
    hook = app / "Contents/Resources/hook/pet-hook"
    library = app / "Contents/Resources/pet-core/_internal/module.so"
    framework = app / "Contents/Resources/pet-core/_internal/Python.framework"
    framework.mkdir(parents=True)
    monkeypatch.setattr(release, "binaries", lambda _: [library, core, hook, main])
    monkeypatch.setattr(release, "thin_arm64", lambda _: None)
    commands = []
    monkeypatch.setattr(release, "run", lambda *arguments: commands.append(arguments))
    release.sign(app, identity)
    assert [command[-1] for command in commands] == list(map(str, [library, core, hook, main, framework, app]))
    for command in commands:
        options = command[command.index("--options") + 1]
        assert options == ("0" if identity == "-" and command[-1] == str(core) else "runtime")
        assert ("--timestamp" in command) == (identity != "-")
        assert ("--entitlements" in command) == (identity == "-" and command[-1] == str(app))


@pytest.mark.parametrize("load_fails", [False, True])
def test_release_package_checks_signed_core_before_dmg(tmp_path, monkeypatch, load_fails):
    app = tmp_path / "App"
    (app / "Contents/Resources").mkdir(parents=True)
    monkeypatch.setattr(release, "sign", lambda *args: None)
    monkeypatch.setattr(release, "audit", lambda _: {"version": "0.2.0"})
    commands = []
    monkeypatch.setattr(release, "run", lambda *args: commands.append(args))
    layout_mounts = []
    monkeypatch.setattr(release, "write_dmg_layout", lambda mount: layout_mounts.append(mount))
    def launch(arguments, **kwargs):
        assert arguments[-1] == "--help" and arguments[0].endswith("/pet-core/pet-core")
        assert kwargs["timeout"] == 30 and kwargs["check"] is True
        assert kwargs["cwd"].name == "Resources"
        if load_fails:
            raise subprocess.CalledProcessError(1, arguments)
        return subprocess.CompletedProcess(arguments, 0, b"help", b"")
    monkeypatch.setattr(release.subprocess, "run", launch)
    output = tmp_path / "output"
    if load_fails:
        with pytest.raises(subprocess.CalledProcessError):
            release.package(app, output, "-", None)
        assert not commands and not list(output.rglob("*.dmg"))
    else:
        dmg = release.package(app, output, "-", None)
        assert dmg.name == "TuringDeskPet-0.2.0-arm64.dmg"
        assert [command[1] for command in commands] == ["create", "attach", "detach", "convert", "verify"]
        assert commands[0][6:8] == ("-format", "UDRW")
        assert commands[1][commands[1].index("-mountpoint") + 1] == str(dmg.parent / "mnt")
        assert layout_mounts == [dmg.parent / "mnt"]
        assert (dmg.parent / "payload" / ".background.tiff").read_bytes() == release.DMG_BACKGROUND.read_bytes()
        assert not (dmg.parent / "layout-rw.dmg").exists() and not (dmg.parent / "mnt").exists()
        assert json.loads((dmg.parent / "audit.json").read_text())["coreLaunchChecked"] is True


def test_release_package_detaches_after_layout_failure(tmp_path, monkeypatch):
    app = tmp_path / "App"
    (app / "Contents/Resources").mkdir(parents=True)
    monkeypatch.setattr(release, "sign", lambda *args: None)
    monkeypatch.setattr(release, "audit", lambda _: {"version": "0.2.0"})
    monkeypatch.setattr(release.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, b"", b""))
    commands = []
    monkeypatch.setattr(release, "run", lambda *args: commands.append(args))
    def fail_layout(mount):
        raise ValueError("底图写入失败")
    monkeypatch.setattr(release, "write_dmg_layout", fail_layout)
    with pytest.raises(ValueError, match="底图写入失败"):
        release.package(app, tmp_path / "output", "-", None)
    assert [command[1] for command in commands] == ["create", "attach", "detach"]
    assert commands[-1][2] == "-force"
    assert not list((tmp_path / "output").rglob("*.dmg"))


def test_dmg_layout_metadata_and_mounted_alias(tmp_path, monkeypatch):
    ds_store = pytest.importorskip("ds_store")
    pytest.importorskip("mac_alias")
    background = tmp_path / ".background.tiff"
    shutil.copyfile(release.DMG_BACKGROUND, background)
    seen = []
    class AliasStub:
        @staticmethod
        def for_file(path):
            seen.append(path)
            return AliasStub()
        def to_bytes(self):
            return b"background-alias"
    monkeypatch.setattr("mac_alias.Alias", AliasStub)
    release.write_dmg_layout(tmp_path)
    assert seen == [str(background)]
    entries = {}
    with ds_store.DSStore.open(str(tmp_path / ".DS_Store"), "r") as store:
        for entry in store:
            entries[entry.filename, entry.code] = entry.value
    assert entries[".", b"vSrn"] == 1
    assert entries[".", b"icvl"] == b"icnv"
    assert entries[".", b"bwsp"]["WindowBounds"] == "{{140, 120}, {660, 440}}"
    icon_view = entries[".", b"icvp"]
    assert icon_view["backgroundType"] == 2
    assert icon_view["backgroundImageAlias"] == b"background-alias"
    assert icon_view["iconSize"] == 128.0 and icon_view["textSize"] == 13.0
    assert icon_view["labelOnBottom"] is True and icon_view["showIconPreview"] is True
    assert entries["Turing 桌宠.app", b"Iloc"] == (180, 214)
    assert entries["Applications", b"Iloc"] == (480, 214)


def test_dmg_background_has_retina_tiff_and_layout_requires_background(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    with Image.open(release.DMG_BACKGROUND) as image:
        assert image.size == release.DMG_WINDOW_SIZE
        assert image.n_frames == 2
        image.seek(1)
        assert image.size == (1320, 880)
    with pytest.raises(ValueError, match="缺少 DMG 背景图"):
        release.write_dmg_layout(tmp_path)
    assert not (tmp_path / ".DS_Store").exists()


def test_release_requires_explicit_valid_identity_for_notarization(tmp_path):
    with pytest.raises(ValueError):
        release.package(tmp_path / "App", tmp_path / "output", "-", "profile")
    with pytest.raises(ValueError):
        release.package(tmp_path / "App", tmp_path / "output", "Apple Development: test", None)
    assert not (tmp_path / "output").exists()


def runtime_notice_fixture(tmp_path, monkeypatch, openssl_major="3", openssl_version="3.6.3"):
    directory = tmp_path / "build"
    analysis = directory / "pyinstaller/pet-core/Analysis-00.toc"
    analysis.parent.mkdir(parents=True)
    destination = directory / "notices"
    destination.mkdir()
    records = []
    prefixes = {}
    for library, component, version, license_name in (
        (f"libssl.{openssl_major}.dylib", "OpenSSL", openssl_version, "LICENSE.txt"),
        (f"libcrypto.{openssl_major}.dylib", "OpenSSL", openssl_version, "LICENSE.txt"),
        ("libzstd.1.dylib", "zstd", "1.5.7_1", "LICENSE"),
        ("libmpdec.4.dylib", "mpdecimal", "4.0.1", "COPYRIGHT.txt"),
    ):
        prefix = tmp_path / "sources" / component / version
        (prefix / "lib").mkdir(parents=True, exist_ok=True)
        source = prefix / "lib" / library
        source.write_bytes(b"fixture, never executed")
        (prefix / license_name).write_text(f"{component} license fixture\n")
        prefixes[component] = (prefix, license_name)
        records.append((library, str(source), "BINARY"))
    analysis.write_text(repr([[], records]))
    monkeypatch.setattr(build, "BUILD", directory)
    return analysis, destination, records, prefixes


def test_runtime_notices_follow_actual_build_sources(tmp_path, monkeypatch):
    _, destination, _, prefixes = runtime_notice_fixture(tmp_path, monkeypatch)
    (prefixes["OpenSSL"][0] / "NOTICE.txt").write_text("copyright fixture\n")
    components = {}
    build.build_runtime_notices(destination, components)
    assert components == {"OpenSSL": "3.6.3", "zstd": "1.5.7_1", "mpdecimal": "4.0.1"}
    for component, (prefix, license_name) in prefixes.items():
        assert (destination / f"{component}-LICENSE.txt").read_bytes() == (prefix / license_name).read_bytes()
    assert (destination / "OpenSSL-NOTICE.txt").read_text() == "copyright fixture\n"
    assert str(tmp_path) not in json.dumps(components)


@pytest.mark.parametrize("component", ["OpenSSL", "zstd", "mpdecimal"])
@pytest.mark.parametrize("empty", [False, True])
def test_runtime_notices_reject_missing_or_empty_license(tmp_path, monkeypatch, component, empty):
    _, destination, _, prefixes = runtime_notice_fixture(tmp_path, monkeypatch)
    prefix, name = prefixes[component]
    if empty:
        (prefix / name).write_bytes(b"")
    else:
        (prefix / name).unlink()
    with pytest.raises(ValueError, match="对应版本的许可文本"):
        build.build_runtime_notices(destination, {})


def test_runtime_notices_require_all_expected_libraries(tmp_path, monkeypatch):
    analysis, destination, records, _ = runtime_notice_fixture(tmp_path, monkeypatch)
    analysis.write_text(repr([records[1:]]))
    with pytest.raises(ValueError, match="缺少预期动态库"):
        build.build_runtime_notices(destination, {})


def test_runtime_notices_accept_newer_openssl_major(tmp_path, monkeypatch):
    _, destination, _, prefixes = runtime_notice_fixture(tmp_path, monkeypatch, "4", "4.0.3")
    components = {}
    build.build_runtime_notices(destination, components)
    assert components["OpenSSL"] == "4.0.3"
    assert (destination / "OpenSSL-LICENSE.txt").read_bytes() == (prefixes["OpenSSL"][0] / "LICENSE.txt").read_bytes()


def test_runtime_notices_reject_mixed_openssl_versions(tmp_path, monkeypatch):
    analysis, destination, records, _ = runtime_notice_fixture(tmp_path, monkeypatch)
    source = tmp_path / "sources/OpenSSL/other-version/lib/libcrypto.3.dylib"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fixture, never executed")
    records[1] = ("libcrypto.3.dylib", str(source), "BINARY")
    analysis.write_text(repr([records]))
    with pytest.raises(ValueError, match="不同版本"):
        build.build_runtime_notices(destination, {})


@pytest.mark.parametrize("library,component", [("libssl.3.dylib", "OpenSSL"), ("libcrypto.4.dylib", "OpenSSL"),
                                              ("libzstd.1.dylib", "zstd"), ("libzstd.2.dylib", "zstd"),
                                              ("libmpdec.4.dylib", "mpdecimal"), ("libmpdec.5.dylib", "mpdecimal")])
@pytest.mark.parametrize("empty", [False, True])
def test_release_rejects_runtime_library_without_license(tmp_path, library, component, empty):
    app = tmp_path / "App"
    resources = app / "Contents/Resources"
    resources.mkdir(parents=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.turing-desk-pet.app", "LSUIElement": True}))
    for name in ["pet-core/pet-core", "hook/pet-hook", "dsh-plugin/index.js", "notices/components.json",
                 "notices/libusb-LICENSE.txt", "notices/Python-LICENSE.txt", "notices/Sparkle-LICENSE.txt",
                 f"pet-core/_internal/{library}"]:
        path = resources / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture, never executed")
    if empty:
        (resources / "notices" / f"{component}-LICENSE.txt").write_bytes(b"")
    with pytest.raises(ValueError, match=f"缺少 {component} 动态库的许可文本"):
        release.audit(app)

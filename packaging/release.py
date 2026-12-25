"""审计包内依赖，按显式参数制作本地签名副本 / DMG；不安装或公开发布。"""

from __future__ import annotations

import argparse
import hashlib
import json
import plistlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAGICS = {bytes.fromhex(value) for value in ("feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca")}
SYSTEM_PREFIXES = ("/usr/lib/", "/System/Library/")
ADHOC_ENTITLEMENTS = {"com.apple.security.cs.disable-library-validation": True}
ADHOC_ENTITLEMENTS_FILE = ROOT / "macos" / "TuringDeskPet" / "TuringDeskPet.entitlements"
NESTED_BUNDLE_SUFFIXES = (".app", ".xpc", ".framework")
DMG_VOLUME_NAME = "Turing 桌宠"
DMG_BACKGROUND = ROOT / "packaging" / "dmg" / "background.tiff"
DMG_WINDOW_ORIGIN = (140, 120)
DMG_WINDOW_SIZE = (660, 440)
DMG_ICON_SIZE = 128.0
DMG_TEXT_SIZE = 13.0
DMG_ICON_POSITIONS = (("Turing 桌宠.app", (180, 214)), ("Applications", (480, 214)))
SPARKLE_IDENTIFIERS = {
    "Contents/Frameworks/Sparkle.framework": "org.sparkle-project.Sparkle",
    "Contents/Frameworks/Sparkle.framework/Versions/B/Updater.app": "org.sparkle-project.Sparkle.Updater",
    "Contents/Frameworks/Sparkle.framework/Versions/B/XPCServices/Downloader.xpc": "org.sparkle-project.DownloaderService",
    "Contents/Frameworks/Sparkle.framework/Versions/B/XPCServices/Installer.xpc": "org.sparkle-project.InstallerLauncher",
}
RUNTIME_LIBRARIES = (
    (re.compile(r"lib(?:ssl|crypto)\.\d+\.dylib"), "OpenSSL"),
    (re.compile(r"libzstd\.\d+\.dylib"), "zstd"),
    (re.compile(r"libmpdec\.\d+\.dylib"), "mpdecimal"),
)


def run(*arguments: str) -> str:
    result = subprocess.run(arguments, cwd=ROOT, check=True, capture_output=True, text=True)
    return result.stdout


def binaries(app: Path) -> list[Path]:
    result = []
    for path in app.rglob("*"):
        if path.is_symlink():
            if not path.resolve().is_relative_to(app):
                raise ValueError(f"应用包含出包链接：{path.relative_to(app)}")
            continue
        if path.is_file():
            with path.open("rb") as stream:
                if stream.read(4) in MAGICS:
                    result.append(path)
    return sorted(result, key=lambda path: len(path.parts), reverse=True)


def nested_bundles(app: Path) -> list[Path]:
    bundles = [
        path for path in app.rglob("*")
        if path.suffix in NESTED_BUNDLE_SUFFIXES and path.is_dir() and not path.is_symlink()
    ]
    return sorted(bundles, key=lambda path: (len(path.parts), str(path)), reverse=True)


def bundle_identifier(bundle: Path) -> str:
    result = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", str(bundle)],
                            capture_output=True, text=True, check=True)
    match = re.search(r"^Identifier=(.+)$", result.stderr, re.MULTILINE)
    if match is None:
        raise ValueError(f"无法读取签名标识：{bundle.name}")
    return match.group(1)


def main_app_entitlements(app: Path) -> dict:
    values = run("/usr/bin/codesign", "-d", "--entitlements", ":-", str(app))
    return plistlib.loads(values.encode()) if values.strip() else {}


def dependencies(output: str, identity: str | None = None) -> list[str]:
    names = [line.strip().split(" (compatibility version", 1)[0] for line in output.splitlines()[1:] if line.strip()]
    if identity is not None and names and names[0] == identity:
        names.pop(0)
    return names


def install_name(output: str) -> str | None:
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == "cmd LC_ID_DYLIB":
            for item in lines[index + 1:index + 4]:
                if item.strip().startswith("name "):
                    return item.strip()[5:].split(" (offset", 1)[0]
    return None


def check_dependency(name: str) -> None:
    if name.startswith("/") and not name.startswith(SYSTEM_PREFIXES):
        raise ValueError(f"非系统绝对依赖：{name}")
    if not name.startswith(("/", "@rpath/", "@loader_path/", "@executable_path/")):
        raise ValueError(f"未识别的动态库路径：{name}")


def rpaths(output: str) -> list[str]:
    lines = output.splitlines()
    result = []
    for index, line in enumerate(lines):
        if line.strip() == "cmd LC_RPATH":
            for item in lines[index + 1:index + 4]:
                if item.strip().startswith("path "):
                    result.append(item.strip()[5:].split(" (offset", 1)[0])
    return result


def expand_path(name: str, binary: Path, executable: Path, app: Path) -> Path:
    check_dependency(name.rstrip("/") + "/")
    if name.startswith("@loader_path"):
        path = binary.parent / name.removeprefix("@loader_path").lstrip("/")
    elif name.startswith("@executable_path"):
        path = executable.parent / name.removeprefix("@executable_path").lstrip("/")
    elif name.startswith("/"):
        path = Path(name)
    else:
        raise ValueError(f"无法解析动态库搜索路径：{name}")
    resolved = path.resolve()
    if not resolved.is_relative_to(app) and not str(resolved).startswith(SYSTEM_PREFIXES):
        raise ValueError("动态库搜索路径出包")
    return resolved


def audit(app: Path) -> dict:
    app = app.resolve(strict=True)
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if info.get("CFBundleIdentifier") != "com.turing-desk-pet.app" or info.get("LSUIElement") is not True:
        raise ValueError("不是预期的菜单栏桌宠应用")
    resources = app / "Contents/Resources"
    for name in ("pet-core/pet-core", "hook/pet-hook", "dsh-plugin/index.js", "notices/components.json",
                 "notices/libusb-LICENSE.txt", "notices/Python-LICENSE.txt", "notices/Sparkle-LICENSE.txt"):
        if not (resources / name).is_file():
            raise ValueError(f"应用缺少资源：{name}")
    internal = resources / "pet-core/_internal"
    names = {path.name for path in internal.iterdir() if path.is_file()} if internal.is_dir() else set()
    for pattern, notice in RUNTIME_LIBRARIES:
        if any(pattern.fullmatch(name) for name in names):
            license_path = resources / "notices" / f"{notice}-LICENSE.txt"
            if not license_path.is_file() or license_path.stat().st_size == 0:
                raise ValueError(f"应用缺少 {notice} 动态库的许可文本")
    records = []
    main_executable = app / "Contents/MacOS/TuringDeskPet"
    core_executable = resources / "pet-core/pet-core"
    hook_executable = resources / "hook/pet-hook"
    for path in binaries(app):
        executable = core_executable if path.is_relative_to(resources / "pet-core") else hook_executable if path.is_relative_to(resources / "hook") else main_executable
        commands = run("/usr/bin/otool", "-l", str(path))
        search = rpaths(commands) + rpaths(run("/usr/bin/otool", "-l", str(executable)))
        roots = [expand_path(name, path, executable, app) for name in search]
        run("/usr/bin/lipo", str(path), "-verify_arch", "arm64")
        for dependency in dependencies(run("/usr/bin/otool", "-L", str(path)), install_name(commands)):
            check_dependency(dependency)
            if dependency.startswith("@rpath/"):
                candidates = [(root / dependency.removeprefix("@rpath/")).resolve() for root in roots]
                if not any(candidate.is_relative_to(app) and candidate.is_file() for candidate in candidates):
                    raise ValueError(f"rpath 动态库依赖未在包内解析：{path.relative_to(app)}")
            elif dependency.startswith("@"):
                resolved = expand_path(dependency, path, executable, app)
                if not resolved.is_relative_to(app) or not resolved.is_file():
                    raise ValueError(f"动态库依赖未在包内解析：{path.relative_to(app)}")
        run("/usr/bin/codesign", "--verify", "--strict", str(path))
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        records.append({"path": str(path.relative_to(app)), "bytes": path.stat().st_size, "sha256": digest})
    if not records:
        raise ValueError("未找到 Mach-O 二进制")
    bundles = []
    for bundle in [*nested_bundles(app), app]:
        run("/usr/bin/codesign", "--verify", "--strict", str(bundle))
        identifier = bundle_identifier(bundle)
        bundles.append({"path": str(bundle.relative_to(app)) if bundle != app else ".", "identifier": identifier})
    identifiers = {record["path"]: record["identifier"] for record in bundles}
    for path, expected in SPARKLE_IDENTIFIERS.items():
        if identifiers.get(path) != expected:
            raise ValueError(f"Sparkle 组件签名标识不符合预期：{path}")
    signature = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=2", str(app)], capture_output=True, text=True, check=True).stderr
    ad_hoc = "Signature=adhoc" in signature
    entitlements = main_app_entitlements(app)
    if ad_hoc and entitlements != ADHOC_ENTITLEMENTS:
        raise ValueError("ad hoc 签名必须且只能包含 disable-library-validation entitlement")
    if not ad_hoc and entitlements.get("com.apple.security.cs.disable-library-validation"):
        raise ValueError("Developer ID 签名不应保留 disable-library-validation entitlement")
    return {"version": info["CFBundleShortVersionString"], "architecture": "arm64", "binaryCount": len(records),
            "bytes": sum(path.stat().st_size for path in app.rglob("*") if path.is_file() and not path.is_symlink()),
            "adHoc": ad_hoc, "entitlements": entitlements, "bundles": bundles,
            "components": json.loads((resources / "notices/components.json").read_text()),
            "binaries": records, "acceptance": "真实 USB、宿主、登录、完整 UI、干净机器与发行合规仍需独立验收"}


def thin_arm64(app: Path) -> None:
    for path in binaries(app):
        architectures = run("/usr/bin/lipo", "-archs", str(path)).split()
        if "arm64" not in architectures:
            raise ValueError(f"二进制缺少 arm64 架构：{path.relative_to(app)}")
        if architectures == ["arm64"]:
            continue
        mode = path.stat().st_mode
        thinned = path.with_name(f".{path.name}.arm64")
        if thinned.exists():
            thinned.unlink()
        run("/usr/bin/lipo", "-thin", "arm64", str(path), "-output", str(thinned))
        thinned.chmod(mode)
        thinned.replace(path)


def sign(app: Path, identity: str) -> None:
    core = app / "Contents/Resources/pet-core/pet-core"
    if identity == "-" and plistlib.loads(ADHOC_ENTITLEMENTS_FILE.read_bytes()) != ADHOC_ENTITLEMENTS:
        raise ValueError("ad hoc 签名的 entitlement 文件不符合最小权限要求")
    # Sparkle 官方组件带 x86_64 slice；发行包只保留 arm64，再重签，避免夹带未审计架构。
    thin_arm64(app)
    # 临时签名没有共同 Team ID，核心的库验证会拒绝包内 Python。
    for path in binaries(app):
        options = "0" if identity == "-" and path == core else "runtime"
        arguments = ["/usr/bin/codesign", "--force", "--sign", identity, "--options", options]
        if identity != "-":
            arguments.append("--timestamp")
        run(*arguments, str(path))
    for path in nested_bundles(app):
        arguments = ["/usr/bin/codesign", "--force", "--sign", identity, "--options", "runtime"]
        if identity != "-":
            arguments.append("--timestamp")
        run(*arguments, str(path))
    arguments = ["/usr/bin/codesign", "--force", "--sign", identity, "--options", "runtime"]
    if identity == "-":
        arguments += ["--entitlements", str(ADHOC_ENTITLEMENTS_FILE)]
    else:
        arguments.append("--timestamp")
    run(*arguments, str(app))


def write_dmg_layout(mount: Path) -> None:
    """在已挂载的安装卷里写 Finder 视图设置；背景 alias 必须指向卷内文件。"""
    # 背景放在卷根，alias 无需记录嵌套目录的 64 位 CNID（mac_alias 只支持 32 位）。
    background = mount / ".background.tiff"
    if not background.is_file():
        raise ValueError("安装卷缺少 DMG 背景图")
    from ds_store import DSStore
    from mac_alias import Alias

    width, height = DMG_WINDOW_SIZE
    origin_x, origin_y = DMG_WINDOW_ORIGIN
    bwsp = {
        "ShowStatusBar": False,
        "WindowBounds": f"{{{{{origin_x}, {origin_y}}}, {{{width}, {height}}}}}",
        "ContainerShowSidebar": False,
        "PreviewPaneVisibility": False,
        "SidebarWidth": 160,
        "ShowTabView": False,
        "ShowToolbar": False,
        "ShowPathbar": False,
        "ShowSidebar": False,
    }
    icvp = {
        "viewOptionsVersion": 1,
        "backgroundType": 2,
        "backgroundColorRed": 1.0,
        "backgroundColorGreen": 1.0,
        "backgroundColorBlue": 1.0,
        "backgroundImageAlias": Alias.for_file(str(background)).to_bytes(),
        "gridOffsetX": 0.0,
        "gridOffsetY": 0.0,
        "gridSpacing": 100.0,
        "arrangeBy": "none",
        "showIconPreview": True,
        "showItemInfo": False,
        "labelOnBottom": True,
        "textSize": DMG_TEXT_SIZE,
        "iconSize": DMG_ICON_SIZE,
        "scrollPositionX": 0.0,
        "scrollPositionY": 0.0,
    }
    with DSStore.open(str(mount / ".DS_Store"), "w+") as store:
        store["."]["vSrn"] = ("long", 1)
        store["."]["bwsp"] = bwsp
        store["."]["icvp"] = icvp
        store["."]["icvl"] = (b"type", b"icnv")
        for name, location in DMG_ICON_POSITIONS:
            store[name]["Iloc"] = location


def package(app: Path, output: Path, identity: str, notary_profile: str | None) -> Path:
    if identity != "-" and not identity.startswith("Developer ID Application:"):
        raise ValueError("正式签名需要明确的 Developer ID Application 身份")
    if notary_profile and identity == "-":
        raise ValueError("临时签名不能公证")
    output.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix="turing-", dir=output))
    payload = destination / "payload"
    payload.mkdir()
    copied = payload / "Turing 桌宠.app"
    shutil.copytree(app, copied, symlinks=True)
    sign(copied, identity)
    report = audit(copied)
    subprocess.run([str(copied / "Contents/Resources/pet-core/pet-core"), "--help"],
                   cwd=copied / "Contents/Resources", capture_output=True, timeout=30, check=True)
    if notary_profile:
        archive = destination / "notarization.zip"
        run("/usr/bin/ditto", "-c", "-k", "--keepParent", str(copied), str(archive))
        result = json.loads(run("/usr/bin/xcrun", "notarytool", "submit", str(archive), "--keychain-profile", notary_profile, "--wait", "--output-format", "json"))
        if result.get("status") != "Accepted":
            raise ValueError("Apple 未接受公证；保留构建结果以供检查")
        run("/usr/bin/xcrun", "stapler", "staple", str(copied))
        run("/usr/bin/xcrun", "stapler", "validate", str(copied))
        run("/usr/sbin/spctl", "--assess", "--type", "execute", str(copied))
        report = audit(copied)
        report["notarized"] = True
    report["coreLaunchChecked"] = True
    (destination / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    (payload / "Applications").symlink_to("/Applications", target_is_directory=True)
    shutil.copyfile(DMG_BACKGROUND, payload / ".background.tiff")
    dmg = destination / f"TuringDeskPet-{report['version']}-arm64.dmg"
    writable = destination / "layout-rw.dmg"
    mount = destination / "mnt"
    mount.mkdir()
    run("/usr/bin/hdiutil", "create", "-volname", DMG_VOLUME_NAME, "-srcfolder", str(payload), "-format", "UDRW", "-ov", str(writable))
    attached = False
    try:
        run("/usr/bin/hdiutil", "attach", "-readwrite", "-noverify", "-noautoopen", "-nobrowse",
            "-mountpoint", str(mount), str(writable))
        attached = True
        write_dmg_layout(mount)
        run("/usr/bin/hdiutil", "detach", str(mount))
        attached = False
    finally:
        if attached:
            run("/usr/bin/hdiutil", "detach", "-force", str(mount))
    run("/usr/bin/hdiutil", "convert", str(writable), "-format", "UDZO", "-o", str(dmg))
    run("/usr/bin/hdiutil", "verify", str(dmg))
    writable.unlink(missing_ok=True)
    mount.rmdir()
    return dmg


def main() -> int:
    parser = argparse.ArgumentParser(description="审计 App；--package 仅制作 DMG，不安装、不登记登录项")
    parser.add_argument("app", type=Path)
    parser.add_argument("--package", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "build/release")
    parser.add_argument("--identity", default="-")
    parser.add_argument("--notary-profile", help="显式提供才将 App 上传 Apple 公证；不要在命令行提供账户密码")
    args = parser.parse_args()
    try:
        app = args.app.resolve(strict=True)
        if args.package:
            print(package(app, args.output, args.identity, args.notary_profile))
            print("DMG 已生成；未安装、未登记登录项。")
        else:
            if args.notary_profile or args.identity != "-":
                raise ValueError("签名 / 公证选项只能与 --package 一起显式使用")
            print(json.dumps(audit(app), ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"包检查 / 本地构建失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""构建自包含核心和本机开发 App，不安装系统服务或申请发布证书。"""

from __future__ import annotations

import argparse
import ast
import importlib.metadata
import json
import platform
import os
import plistlib
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DEFAULT_LIBUSB = Path("/opt/homebrew/opt/libusb/lib/libusb-1.0.dylib")


def run(*arguments: str, env: dict | None = None) -> None:
    subprocess.run(arguments, cwd=ROOT, env=env, check=True)


def check_dependencies() -> None:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise ValueError("发行构建仅支持 macOS / arm64。")
    for line in (ROOT / "packaging" / "requirements-build.txt").read_text().splitlines():
        name, expected = line.split("==")
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError as exc:
            raise ValueError(f"缺少构建依赖 {name}；请安装 requirements-build.txt。") from exc
        if actual != expected:
            raise ValueError(f"构建依赖 {name} 为 {actual}，锁定版本为 {expected}。")


def build_runtime_notices(destination: Path, components: dict) -> None:
    libraries = (
        ("OpenSSL", "LICENSE.txt", re.compile(r"lib(?:ssl|crypto)\.\d+\.dylib"), {"libssl", "libcrypto"}),
        ("zstd", "LICENSE", re.compile(r"libzstd\.\d+\.dylib"), {"libzstd"}),
        ("mpdecimal", "COPYRIGHT.txt", re.compile(r"libmpdec\.\d+\.dylib"), {"libmpdec"}),
    )
    analysis = ast.literal_eval((BUILD / "pyinstaller/pet-core/Analysis-00.toc").read_text())
    found: dict[str, set[str]] = {}
    sources = {}
    for section in analysis:
        if not isinstance(section, list):
            continue
        for entry in section:
            if not isinstance(entry, tuple) or len(entry) != 3 or entry[2] != "BINARY":
                continue
            for name, license_name, pattern, _ in libraries:
                if pattern.fullmatch(entry[0]):
                    break
            else:
                continue
            prefix = Path(entry[1]).resolve(strict=True).parent.parent
            if name in sources and sources[name] != (prefix, license_name):
                raise ValueError(f"{name} 动态库来自不同版本，无法确定对应许可。")
            sources[name] = (prefix, license_name)
            found.setdefault(name, set()).add(entry[0].split(".", 1)[0])
    if any(not required <= found.get(name, set()) for name, _, _, required in libraries):
        raise ValueError("核心构建记录缺少预期动态库，无法确定对应许可。")
    for name, (prefix, license_name) in sources.items():
        source = prefix / license_name
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError(f"缺少 {name} 对应版本的许可文本。")
        shutil.copy2(source, destination / f"{name}-LICENSE.txt")
        for extra in prefix.iterdir():
            if extra.is_file() and extra != source and any(word in extra.name.lower() for word in ("notice", "copyright")):
                target = destination / f"{name}-{extra.name}"
                if target.suffix.lower() == ".md":
                    target = target.with_suffix(".txt")
                shutil.copy2(extra, target)
        components[name] = prefix.name


def build_notices(libusb: Path, python_license: Path, libusb_license: Path) -> Path:
    destination = BUILD / "notices"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir()
    components = {"Python": platform.python_version(), "libusb": libusb.resolve().parent.parent.name}
    for name, source in (("Python", python_license), ("libusb", libusb_license)):
        if not source.is_file():
            raise ValueError(f"缺少 {name} 许可文件；请用对应 --*-license 参数指定。")
        shutil.copy2(source, destination / f"{name}-LICENSE.txt")
    for name in ("Pillow", "numpy", "pyusb", "pyinstaller"):
        distribution = importlib.metadata.distribution(name)
        components[name] = distribution.version
        count = 0
        for item in distribution.files or []:
            if item.is_absolute() or ".." in item.parts:
                continue
            if not any(word in item.name.lower() for word in ("license", "copying", "copyright", "notice")):
                continue
            source = Path(distribution.locate_file(item))
            if not source.is_file():
                continue
            target = destination / name / str(item)
            if target.suffix.lower() == ".md":
                target = target.with_suffix(".txt")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            count += 1
        if count == 0:
            raise ValueError(f"未找到 {name} 的许可文本。")
    build_runtime_notices(destination, components)
    (destination / "components.json").write_text(json.dumps(components, ensure_ascii=False, indent=2) + "\n")
    (destination / "发行说明.txt").write_text("这些文本记录随包依赖，不等于发行合规审核已经完成。libusb 使用 LGPL 2.1；公开发行前须提供对应源码及必要的替换 / 重链接权利，并核实签名限制。第三方 Petdex 素材不随包分发。\n")
    return destination


def build_core(libusb: Path) -> Path:
    if not libusb.is_file():
        raise ValueError("未找到 libusb，请用 --libusb 指定构建用动态库；运行时不依赖 Homebrew。")
    run("/usr/bin/lipo", str(libusb), "-verify_arch", "arm64")
    environment = dict(os.environ, TURING_LIBUSB_PATH=str(libusb.resolve()))
    run(sys.executable, "-m", "PyInstaller", "--noconfirm",
        "--distpath", str(BUILD / "core"), "--workpath", str(BUILD / "pyinstaller"),
        str(ROOT / "packaging" / "pet-core.spec"), env=environment)
    core = BUILD / "core" / "pet-core"
    for framework in sorted(core.rglob("*.framework"), key=lambda path: len(path.parts), reverse=True):
        run("/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime", str(framework))
        run("/usr/bin/codesign", "--verify", "--strict", str(framework))
    run("/usr/bin/codesign", "--verify", "--strict", str(core / "pet-core"))
    return core


def build_hook() -> Path:
    directory = BUILD / "hook"
    directory.mkdir(exist_ok=True)
    executable = directory / "pet-hook"
    run("/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-O", "-target", "arm64-apple-macosx26.0",
        str(ROOT / "macos" / "PetHook" / "main.swift"), "-o", str(executable))
    run("/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime", str(executable))
    run("/usr/bin/codesign", "--verify", "--strict", str(executable))
    return directory


def build_dsh_plugin() -> Path:
    destination = BUILD / "dsh-plugin"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir()
    source = ROOT / "dsh-plugin"
    for name in ("index.js", "package.json", "cordis.patch.yml", "icon.svg", "README.md"):
        shutil.copy2(source / name, destination / name)
    shutil.copytree(source / "locale", destination / "locale")
    return destination


def build_with_clt(core: Path, hook: Path, plugin: Path, notices: Path) -> Path:
    app = BUILD / "native-clt" / "Turing 桌宠.app"
    if app.exists():
        shutil.rmtree(app)
    contents = app / "Contents"
    executable_dir = contents / "MacOS"
    resources = contents / "Resources"
    executable_dir.mkdir(parents=True, exist_ok=True)
    resources.mkdir(parents=True, exist_ok=True)
    sources = sorted((ROOT / "macos" / "TuringDeskPet").glob("*.swift"))
    run("/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-target", "arm64-apple-macosx26.0",
        "-parse-as-library", *map(str, sources), "-o", str(executable_dir / "TuringDeskPet"))
    document = plistlib.loads((ROOT / "macos" / "TuringDeskPet" / "Info.plist").read_bytes())
    document["CFBundleExecutable"] = "TuringDeskPet"
    document["CFBundleIdentifier"] = "com.turing-desk-pet.app"
    (contents / "Info.plist").write_bytes(plistlib.dumps(document))
    shutil.copytree(core, resources / "pet-core", dirs_exist_ok=True, symlinks=True)
    shutil.copytree(hook, resources / "hook", dirs_exist_ok=True)
    shutil.copytree(plugin, resources / "dsh-plugin", dirs_exist_ok=True)
    shutil.copytree(notices, resources / "notices", dirs_exist_ok=True)
    shutil.copy2(ROOT / "macos" / "TuringDeskPet" / "AppIcon.icns", resources / "AppIcon.icns")
    run("/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime", str(app))
    run("/usr/bin/codesign", "--verify", "--strict", str(app))
    return app


def build_with_xcode(configuration: str = "Debug") -> Path:
    run("/usr/bin/xcodebuild", "-version")
    run("/usr/bin/xcodebuild", "-project", str(ROOT / "macos" / "TuringDeskPet.xcodeproj"),
        "-scheme", "TuringDeskPet", "-configuration", configuration,
        "-derivedDataPath", str(BUILD / "DerivedData"), "CODE_SIGN_IDENTITY=-", "build")
    return BUILD / "DerivedData" / "Build" / "Products" / configuration / "Turing 桌宠.app"


def main() -> int:
    parser = argparse.ArgumentParser(description="构建自包含原生桌宠 App，不安装或发布")
    parser.add_argument("--libusb", type=Path, default=DEFAULT_LIBUSB)
    parser.add_argument("--core-only", action="store_true")
    parser.add_argument("--configuration", choices=["Debug", "Release"], default="Debug")
    parser.add_argument("--python-license", type=Path, default=Path(sysconfig.get_path("stdlib")) / "LICENSE.txt")
    parser.add_argument("--libusb-license", type=Path)
    parser.add_argument("--command-line-tools", action="store_true",
                        help="用当前 Command Line Tools SDK 临时构建 App；不替代 Xcode 工程验收")
    args = parser.parse_args()
    try:
        BUILD.mkdir(exist_ok=True)
        check_dependencies()
        core = build_core(args.libusb)
        if args.core_only:
            print(f"核心：{core / 'pet-core'}")
            return 0
        hook = build_hook()
        plugin = build_dsh_plugin()
        notices = build_notices(args.libusb, args.python_license, args.libusb_license or args.libusb.resolve().parent.parent / "COPYING")
        app = build_with_clt(core, hook, plugin, notices) if args.command_line_tools else build_with_xcode(args.configuration)
        print(f"本机开发 App：{app}")
        print("尚未安装、未注册登录项、未修改 Agent 配置；正式分发需要另行签名公证。")
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

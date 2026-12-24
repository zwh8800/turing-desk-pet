"""校验版本与 Sparkle 清单，生成 appcast，并核对、发布 GitHub 草稿 Release。"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
INFO_PLIST = ROOT / "macos" / "TuringDeskPet" / "Info.plist"
SPARKLE_NAMESPACE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def check_version(tag: str, info_path: Path = INFO_PLIST) -> str:
    version = tag.removeprefix("v")
    if not tag.startswith("v") or VERSION_PATTERN.fullmatch(version) is None:
        raise ValueError(f"发布标签必须是 vX.Y.Z：{tag}")
    info = plistlib.loads(info_path.read_bytes())
    short = info.get("CFBundleShortVersionString")
    build = info.get("CFBundleVersion")
    if short != version or build != version:
        raise ValueError(f"标签 {tag} 与 Info.plist 的版本不一致：short={short!r}, build={build!r}")
    return version


# RFC 8032 Ed25519 的公开验证部分。Sparkle 只把 32 字节私钥种子交给发布工具。
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)


def _recover_x(y: int, sign: int) -> tuple[int, int] | None:
    if y >= P:
        return None
    x2 = ((y * y - 1) * pow(D * y * y + 1, P - 2, P)) % P
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P != 0:
        x = (x * SQRT_M1) % P
    if (x * x - x2) % P != 0 or (x == 0 and sign):
        return None
    if (x & 1) != sign:
        x = P - x
    return x, y


def _base_point() -> tuple[int, int]:
    y = (4 * pow(5, P - 2, P)) % P
    point = _recover_x(y, 0)
    if point is None:
        raise ValueError("Ed25519 基点无效")
    return point


BASE = _base_point()


def _decode_point(encoded: bytes) -> tuple[int, int] | None:
    if len(encoded) != 32:
        return None
    return _recover_x(int.from_bytes(encoded, "little") & ((1 << 255) - 1), encoded[31] >> 7)


def _add(first: tuple[int, int], second: tuple[int, int]) -> tuple[int, int]:
    x1, y1 = first
    x2, y2 = second
    product = D * x1 * x2 * y1 * y2
    x3 = (x1 * y2 + x2 * y1) * pow(1 + product, P - 2, P)
    y3 = (y1 * y2 + x1 * x2) * pow(1 - product, P - 2, P)
    return x3 % P, y3 % P


def _multiply(point: tuple[int, int], scalar: int) -> tuple[int, int]:
    result = (0, 1)
    while scalar:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _encode_point(point: tuple[int, int]) -> bytes:
    x, y = point
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def ed25519_public_key(seed: bytes) -> bytes:
    if len(seed) != 32:
        raise ValueError("Ed25519 私钥必须是 32 字节种子")
    digest = bytearray(hashlib.sha512(seed).digest())
    digest[0] &= 248
    digest[31] &= 127
    digest[31] |= 64
    return _encode_point(_multiply(BASE, int.from_bytes(digest[:32], "little")))


def ed25519_verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    if len(public_key) != 32 or len(signature) != 64:
        return False
    public_point = _decode_point(public_key)
    nonce_point = _decode_point(signature[:32])
    scalar = int.from_bytes(signature[32:], "little")
    if public_point is None or nonce_point is None or scalar >= L:
        return False
    digest = hashlib.sha512(signature[:32] + public_key + message).digest()
    challenge = int.from_bytes(digest, "little") % L
    return _multiply(BASE, scalar) == _add(nonce_point, _multiply(public_point, challenge))


def _encoded_key(value: str) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("SUPublicEDKey 不是有效 base64") from exc
    if len(raw) != 32:
        raise ValueError("SUPublicEDKey 必须是 32 字节 Ed25519 公钥")
    return raw


def app_configuration(info_path: Path, repo: str) -> tuple[str, str, bytes]:
    info = plistlib.loads(info_path.read_bytes())
    feed = f"https://github.com/{repo}/releases/latest/download/appcast.xml"
    if info.get("SUFeedURL") != feed:
        raise ValueError("Info.plist 的 SUFeedURL 不是本仓库的 Release 固定地址")
    value = info.get("SUPublicEDKey")
    if not isinstance(value, str) or value == "REPLACE_WITH_PRODUCTION_EDDSA_PUBLIC_KEY":
        raise ValueError("Info.plist 尚未配置生产 SUPublicEDKey")
    if info.get("SUEnableAutomaticChecks") is not True or info.get("SUAutomaticallyUpdate") is not False:
        raise ValueError("Info.plist 的自动检查与手动安装更新配置不正确")
    return value, feed, _encoded_key(value)


def download_url(repo: str, tag: str, filename: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}/{quote(filename)}"


def validate_appcast(content: bytes, *, dmg: Path, repo: str, tag: str, version: str,
                     public_key: bytes) -> None:
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise ValueError("appcast.xml 不是有效 XML") from exc
    if root.tag != "rss":
        raise ValueError("appcast.xml 根节点不是 rss")
    items = root.findall("./channel/item")
    if len(items) != 1:
        raise ValueError("appcast.xml 必须且只能列出当前正式版本")
    item = items[0]
    short = item.findtext(f"{{{SPARKLE_NAMESPACE}}}shortVersionString")
    build = item.findtext(f"{{{SPARKLE_NAMESPACE}}}version")
    if short != version or build != version:
        raise ValueError(f"appcast.xml 版本与标签不一致：short={short!r}, build={build!r}")
    enclosure = item.find("enclosure")
    if enclosure is None:
        raise ValueError("appcast.xml 缺少 DMG 下载项")
    if enclosure.get("url") != download_url(repo, tag, dmg.name):
        raise ValueError("appcast.xml 的 DMG 下载地址与本 tag 不一致")
    if enclosure.get("type") != "application/octet-stream":
        raise ValueError("appcast.xml 的下载项类型不是 DMG 二进制流")
    size = dmg.stat().st_size
    if enclosure.get("length") != str(size):
        raise ValueError("appcast.xml 的 DMG 大小与文件不一致")
    signature_value = enclosure.get(f"{{{SPARKLE_NAMESPACE}}}edSignature")
    if signature_value is None:
        raise ValueError("appcast.xml 缺少更新包签名")
    try:
        signature = base64.b64decode(signature_value, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("更新包签名不是有效 base64") from exc
    if len(signature) != 64 or not ed25519_verify(public_key, signature, dmg.read_bytes()):
        raise ValueError("更新包 Ed25519 签名验证失败")


def _private_key() -> bytes:
    text = sys.stdin.read().strip()
    try:
        raw = base64.b64decode(text, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("Sparkle 私钥不是有效 base64") from exc
    if len(raw) != 32:
        raise ValueError("Sparkle 私钥必须是 32 字节 Ed25519 种子")
    return raw


def make_appcast(*, dmg: Path, output: Path, tools: Path, repo: str, tag: str,
                 info_path: Path) -> str:
    version = check_version(tag, info_path)
    if dmg.name != f"TuringDeskPet-{version}-arm64.dmg":
        raise ValueError(f"DMG 文件名不符合版本规则：{dmg.name}")
    public_value, _, public_key = app_configuration(info_path, repo)
    seed = _private_key()
    if ed25519_public_key(seed) != public_key:
        raise ValueError("发布私钥与 Info.plist 的 SUPublicEDKey 不匹配")
    tool = tools / "generate_appcast"
    if not tool.is_file():
        raise ValueError("缺少官方 generate_appcast 工具")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="turing-appcast-", dir=output.parent) as temporary:
        work = Path(temporary)
        archive = work / dmg.name
        try:
            os.link(dmg, archive)
        except OSError:
            shutil.copy2(dmg, archive)
        prefix = f"https://github.com/{repo}/releases/download/{tag}/"
        result = subprocess.run(
            [str(tool), "--ed-key-file", "-", "--download-url-prefix", prefix,
             "--maximum-versions", "1", "--maximum-deltas", "0", str(work)],
            input=base64.b64encode(seed) + b"\n",
            capture_output=True,
            timeout=180,
        )
        if result.returncode != 0:
            raise RuntimeError(f"generate_appcast 失败：{result.stderr.decode(errors='replace').strip()}")
        appcast = work / "appcast.xml"
        if not appcast.is_file():
            raise ValueError("generate_appcast 未生成 appcast.xml")
        content = appcast.read_bytes()
        validate_appcast(content, dmg=dmg, repo=repo, tag=tag, version=version, public_key=public_key)
        temporary_output = output.with_name(f".{output.name}.tmp")
        temporary_output.write_bytes(content)
        temporary_output.replace(output)
    # 公钥已由私钥推导并核对，返回给 CLI 打印摘要时不含密钥。
    return version, public_value


def _gh(*arguments: str, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *arguments], text=True, capture_output=capture, check=False)


def _release_by_tag(repo: str, tag: str) -> dict | None:
    # `/releases/tags/{tag}` 不返回草稿；列 Release 才能在上传前发现并续发已有草稿。
    result = _gh("api", f"repos/{repo}/releases?per_page=100", "--paginate", "--slurp", capture=True)
    if result.returncode != 0:
        raise RuntimeError(f"读取 Release 失败：{result.stderr.strip()}")
    for page in json.loads(result.stdout):
        for release in page:
            if release.get("tag_name") == tag:
                return release
    return None


def _assets_by_name(release: dict) -> dict[str, dict]:
    return {asset["name"]: asset for asset in release.get("assets", [])}


def _download_asset(repo: str, asset_id: int, destination: Path) -> None:
    with destination.open("wb") as stream:
        result = subprocess.run(
            ["gh", "api", "-H", "Accept: application/octet-stream",
             f"repos/{repo}/releases/assets/{asset_id}"],
            stdout=stream, stderr=subprocess.PIPE, check=False,
        )
    if result.returncode != 0:
        raise RuntimeError(f"下载草稿资产失败：{result.stderr.decode(errors='replace').strip()}")


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def release(*, repo: str, tag: str, dmg: Path, appcast: Path, info_path: Path = INFO_PLIST) -> None:
    version = check_version(tag, info_path)
    if dmg.name != f"TuringDeskPet-{version}-arm64.dmg" or appcast.name != "appcast.xml":
        raise ValueError("待发布文件名不符合版本规则")
    _, _, public_key = app_configuration(info_path, repo)
    local_appcast = appcast.read_bytes()
    validate_appcast(local_appcast, dmg=dmg, repo=repo, tag=tag, version=version, public_key=public_key)

    existing = _release_by_tag(repo, tag)
    if existing is not None and not existing.get("draft", False):
        raise ValueError(f"tag {tag} 已有正式 Release；拒绝覆盖已发布资产")
    if existing is None:
        result = _gh("release", "create", tag, "--repo", repo, "--draft", "--verify-tag",
                     "--title", tag, "--generate-notes", capture=True)
        if result.returncode != 0:
            raise RuntimeError(f"创建草稿 Release 失败：{result.stderr.strip()}")
    release_url = f"repos/{repo}/releases/tags/{quote(tag, safe='')}"
    result = _gh("release", "upload", tag, str(dmg), str(appcast), "--repo", repo, "--clobber", capture=True)
    if result.returncode != 0:
        raise RuntimeError(f"上传草稿资产失败：{result.stderr.strip()}")

    draft = _release_by_tag(repo, tag)
    if draft is None or not draft.get("draft", False) or draft.get("tag_name") != tag:
        raise ValueError("上传后未找到同一 tag 的未发布草稿")
    assets = _assets_by_name(draft)
    if set(assets) != {dmg.name, "appcast.xml"}:
        raise ValueError(f"草稿资产不是预期的一组 DMG 与 appcast.xml：{sorted(assets)}")
    local_sizes = {dmg.name: dmg.stat().st_size, "appcast.xml": len(local_appcast)}
    if any(assets[name].get("size") != size for name, size in local_sizes.items()):
        raise ValueError("草稿资产大小与本地文件不一致")
    with tempfile.TemporaryDirectory(prefix="turing-release-verify-") as temporary:
        remote_dmg = Path(temporary) / dmg.name
        remote_appcast = Path(temporary) / "appcast.xml"
        _download_asset(repo, assets[dmg.name]["id"], remote_dmg)
        _download_asset(repo, assets["appcast.xml"]["id"], remote_appcast)
        if _sha256(remote_dmg) != _sha256(dmg) or _sha256(remote_appcast) != hashlib.sha256(local_appcast).hexdigest():
            raise ValueError("从草稿下载回的资产与本地文件不一致")
        validate_appcast(remote_appcast.read_bytes(), dmg=remote_dmg, repo=repo, tag=tag,
                         version=version, public_key=public_key)
    result = _gh("api", "-X", "PATCH", f"repos/{repo}/releases/{draft['id']}",
                 "-F", "draft=false", "-F", "make_latest=true", capture=True)
    if result.returncode != 0:
        raise RuntimeError(f"正式发布草稿失败：{result.stderr.strip()}")
    published = json.loads(result.stdout)
    if published.get("draft") or published.get("tag_name") != tag:
        raise ValueError("GitHub 未确认草稿已正式发布")
    print(f"已正式发布 {tag}：{dmg.name} 与 appcast.xml，并设为 latest。")


def main() -> int:
    parser = argparse.ArgumentParser(description="版本校验、Sparkle appcast 生成和 GitHub 发布校验")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check-version", help="校验 tag 与 Info.plist 版本")
    check.add_argument("--tag", required=True)
    check.add_argument("--info", type=Path, default=INFO_PLIST)
    generate = commands.add_parser("appcast", help="从 stdin 读私钥并生成核对 appcast.xml")
    generate.add_argument("--dmg", type=Path, required=True)
    generate.add_argument("--output", type=Path, required=True)
    generate.add_argument("--tools", type=Path, required=True)
    generate.add_argument("--repo", required=True)
    generate.add_argument("--tag", required=True)
    generate.add_argument("--info", type=Path, default=INFO_PLIST)
    publish = commands.add_parser("release", help="上传草稿、回读核对并正式发布")
    publish.add_argument("--dmg", type=Path, required=True)
    publish.add_argument("--appcast", type=Path, required=True)
    publish.add_argument("--repo", required=True)
    publish.add_argument("--tag", required=True)
    publish.add_argument("--info", type=Path, default=INFO_PLIST)
    arguments = parser.parse_args()
    try:
        if arguments.command == "check-version":
            print(check_version(arguments.tag, arguments.info))
        elif arguments.command == "appcast":
            version, _ = make_appcast(
                dmg=arguments.dmg, output=arguments.output, tools=arguments.tools,
                repo=arguments.repo, tag=arguments.tag, info_path=arguments.info,
            )
            print(f"已生成并核对 appcast.xml：{version}（{arguments.dmg.name}）")
        else:
            release(repo=arguments.repo, tag=arguments.tag, dmg=arguments.dmg,
                    appcast=arguments.appcast, info_path=arguments.info)
        return 0
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"发布检查失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

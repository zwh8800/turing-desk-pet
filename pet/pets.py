"""Petdex 兼容的本地精灵图集：读取 pet.json，按应用状态取帧或循环播放。"""

from __future__ import annotations

import json
import stat
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Mapping
from zipfile import BadZipFile, ZipFile

from PIL import Image, UnidentifiedImageError

from .model import SceneKind

PETDEX_COLUMNS = 8
PETDEX_FRAME_WIDTH = 192
PETDEX_FRAME_HEIGHT = 208
MAX_MANIFEST_BYTES = 256 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_FILES = 128
MAX_EXTRACTED_BYTES = 128 * 1024 * 1024
MAX_SPRITE_BYTES = 32 * 1024 * 1024
MAX_SPRITE_PIXELS = 16 * 1024 * 1024
MAX_STATE_FRAMES = 256
PETDEX_STATES = (
    "idle",
    "running-right",
    "running-left",
    "waving",
    "jumping",
    "failed",
    "waiting",
    "running",
    "review",
)
_LEGACY_STATE_SPECS: dict[str, tuple[int, int]] = {
    name: (row, frame_count)
    for row, (name, frame_count) in enumerate(
        zip(
            PETDEX_STATES,
            (6, 8, 8, 4, 5, 8, 6, 6, 6),
            strict=True,
        )
    )
}
# 每个应用状态对应一个动画；空闲时按需取有代表性的一帧作静态预览。
_SCENE_FRAMES: dict[SceneKind, tuple[str, int]] = {
    SceneKind.IDLE: ("idle", 0),
    SceneKind.WORKING: ("running", 1),
    SceneKind.WAITING: ("waiting", 0),
    SceneKind.DONE: ("jumping", 2),
    SceneKind.FAILED: ("failed", 0),
}


class PetSkinError(ValueError):
    """素材不可用；消息可直接展示给用户。"""


@dataclass(frozen=True, slots=True)
class PetDetails:
    """pet.json 中适合展示给用户的短文本；控制字符和超长字段已清洗。"""

    name: str
    description: str = ""
    author: str | None = None
    kind: str | None = None
    tags: tuple[str, ...] = ()
    vibes: tuple[str, ...] = ()

    def to_wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "author": self.author,
            "kind": self.kind,
            "tags": list(self.tags),
            "vibes": list(self.vibes),
        }


BUILTIN_PET_DETAILS = PetDetails(
    name="内置橘猫",
    description="应用内置的橘猫桌宠。",
)
MAX_DESCRIPTION_CHARS = 600
MAX_DETAILS_LIST_ITEMS = 8


def _clean_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in value)
    return " ".join(cleaned.split())[:limit].rstrip()


def _clean_list(value: Any, limit: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    seen: set[str] = set()
    items: list[str] = []
    for raw in value:
        item = _clean_text(raw, limit)
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            items.append(item)
        if len(items) >= MAX_DETAILS_LIST_ITEMS:
            break
    return tuple(items)


def _pet_details(manifest: dict[str, Any], name: str) -> PetDetails:
    author = _clean_text(manifest.get("author"), 80)
    kind = _clean_text(manifest.get("kind"), 40)
    return PetDetails(
        name=_clean_text(name, 120) or name,
        description=_clean_text(manifest.get("description"), MAX_DESCRIPTION_CHARS),
        author=author or None,
        kind=kind or None,
        tags=_clean_list(manifest.get("tags"), 32),
        vibes=_clean_list(manifest.get("vibes"), 32),
    )


@dataclass(frozen=True, slots=True)
class PetAtlas:
    """一个已校验的 Petdex 图集；返回的帧不依赖外部文件。"""

    display_name: str
    image: Image.Image
    frame_width: int
    frame_height: int
    columns: int
    rows: int
    states: Mapping[str, tuple[int, int]]
    source: Path
    details: PetDetails

    def _kind_spec(self, kind: SceneKind) -> tuple[int, int, int]:
        state, preferred = _SCENE_FRAMES[kind]
        spec = self.states.get(state)
        if spec is None:
            spec = self.states["idle"]
            preferred = 0
        row, frame_count = spec
        return row, frame_count, preferred

    def frame_count(self, kind: SceneKind) -> int:
        """该应用状态可循环播放的帧数；缺失状态按 idle 回退。"""

        return self._kind_spec(kind)[1]

    def frame_for(self, kind: SceneKind, frame_index: int | None = None) -> Image.Image:
        """取一帧；省略索引时返回该状态的代表帧，给定索引则按帧数循环。"""

        row, frame_count, preferred = self._kind_spec(kind)
        column = min(preferred, frame_count - 1) if frame_index is None else frame_index % frame_count
        left = column * self.frame_width
        top = row * self.frame_height
        return self.image.crop((left, top, left + self.frame_width, top + self.frame_height))

    def frames_for(self, kind: SceneKind) -> tuple[Image.Image, ...]:
        """按图集列顺序返回该应用状态的全部帧。"""

        return tuple(self.frame_for(kind, index) for index in range(self.frame_count(kind)))


def _is_int(value: Any) -> bool:
    return type(value) is int


def _positive_int(value: Any) -> bool:
    return _is_int(value) and value > 0


def _fail(message: str) -> PetSkinError:
    return PetSkinError(message)


def _read_manifest(root: Path) -> dict[str, Any]:
    manifest_path = root / "pet.json"
    if not manifest_path.is_file():
        raise _fail(f"桌宠目录缺少 pet.json：{root}")
    if manifest_path.is_symlink() or manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise _fail("pet.json 不能是符号链接或超过 256 KiB")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _fail(f"pet.json 无法读取或不是合法 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise _fail("pet.json 顶层必须是对象")
    return raw


def _sprite_file(root: Path, manifest: dict[str, Any]) -> Path:
    base = root.resolve()
    declared = manifest.get("spritesheetPath")
    candidates: list[Path] = []
    if declared is not None:
        if not isinstance(declared, str) or not declared.strip():
            raise _fail("pet.json 的 spritesheetPath 必须是非空字符串")
        if "://" in declared:
            raise _fail(
                "spritesheetPath 不能是网络地址：请把 Petdex 的 pet.json 和精灵图一起放到本地目录"
            )
        relative = Path(declared)
        if relative.is_absolute() or ".." in relative.parts:
            raise _fail(f"spritesheetPath 必须是桌宠目录内的相对路径：{declared}")
        for index in range(1, len(relative.parts) + 1):
            if (base / Path(*relative.parts[:index])).is_symlink():
                raise _fail("精灵图路径不能包含符号链接")
        candidate = (base / relative).resolve()
        if not candidate.is_relative_to(base):
            raise _fail(f"spritesheetPath 超出桌宠目录：{declared}")
        if not candidate.is_file():
            raise _fail(f"找不到 pet.json 指定的精灵图：{candidate}")
        candidates.append(candidate)

    for filename in ("spritesheet.webp", "spritesheet.png"):
        if (base / filename).is_symlink():
            raise _fail("精灵图不能是符号链接")
        candidate = (base / filename).resolve()
        if candidate.is_relative_to(base) and candidate.is_file():
            candidates.append(candidate)
    if not candidates:
        raise _fail(f"桌宠目录缺少 spritesheet.webp 或 spritesheet.png：{root}")
    return candidates[0]


def _open_rgba(path: Path) -> Image.Image:
    try:
        if path.stat().st_size > MAX_SPRITE_BYTES:
            raise _fail("精灵图文件超过 32 MiB")
        with Image.open(path) as opened:
            if opened.width * opened.height > MAX_SPRITE_PIXELS:
                raise _fail("精灵图超过 1600 万像素")
            opened.load()
            return opened.convert("RGBA")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise _fail(f"精灵图无法读取：{path}（{exc}）") from exc


def _legacy_layout(width: int, height: int, version: Any) -> tuple[int, int, int]:
    if version is None:
        version = 1
    if not _is_int(version) or version not in (1, 2):
        raise _fail("spriteVersionNumber 只能是 1 或 2（省略按 1 处理）")

    detected: int | None = None
    for rows in (9, 11):
        canonical_width = PETDEX_COLUMNS * PETDEX_FRAME_WIDTH
        canonical_height = rows * PETDEX_FRAME_HEIGHT
        if (
            width % PETDEX_COLUMNS == 0
            and height % rows == 0
            and width * canonical_height == height * canonical_width
        ):
            detected = rows
            break
    if detected is None:
        raise _fail(
            f"精灵图尺寸 {width}×{height} 不是 Petdex 支持的 8×9 或 8×11 网格（或其等比缩放）"
        )
    expected = 11 if version == 2 else 9
    if detected != expected:
        raise _fail(
            f"spriteVersionNumber={version} 与精灵图尺寸 {width}×{height} 不匹配"
            f"（v{version} 应为 8×{expected} 网格）"
        )
    return PETDEX_COLUMNS, detected, version


def _legacy_atlas(
    root: Path, manifest: dict[str, Any], image: Image.Image, name: str, sprite: Path
) -> PetAtlas:
    columns, rows, _version = _legacy_layout(image.width, image.height, manifest.get("spriteVersionNumber"))
    frame_width = image.width // columns
    frame_height = image.height // rows
    states = MappingProxyType(dict(_LEGACY_STATE_SPECS))
    return PetAtlas(
        display_name=name,
        image=image,
        frame_width=frame_width,
        frame_height=frame_height,
        columns=columns,
        rows=rows,
        states=states,
        source=sprite,
        details=_pet_details(manifest, name),
    )


def _v3_atlas(
    root: Path, manifest: dict[str, Any], image: Image.Image, name: str, sprite: Path
) -> PetAtlas:
    atlas = manifest.get("atlas")
    if not isinstance(atlas, dict):
        raise _fail("v3 pet.json 缺少 atlas 对象")
    dimensions: dict[str, int] = {}
    for field in ("width", "height", "frameWidth", "frameHeight"):
        value = atlas.get(field)
        if not _positive_int(value):
            raise _fail(f"atlas.{field} 必须是正整数")
        dimensions[field] = value
    width = dimensions["width"]
    height = dimensions["height"]
    frame_width = dimensions["frameWidth"]
    frame_height = dimensions["frameHeight"]
    if (image.width, image.height) != (width, height):
        raise _fail(
            f"精灵图实际尺寸 {image.width}×{image.height} 与 atlas 声明的 {width}×{height} 不一致"
        )
    if width % frame_width != 0 or height % frame_height != 0:
        raise _fail("atlas 的 width/height 必须能被 frameWidth/frameHeight 整除")
    columns = width // frame_width
    rows = height // frame_height

    raw_states = atlas.get("states")
    if not isinstance(raw_states, dict):
        raise _fail("atlas.states 必须是对象")
    states: dict[str, tuple[int, int]] = {}
    for state_name, spec in raw_states.items():
        if state_name not in PETDEX_STATES:
            raise _fail(f"atlas.states 含未知状态：{state_name}")
        if not isinstance(spec, dict):
            raise _fail(f"atlas.states.{state_name} 必须是对象")
        row = spec.get("row")
        frames = spec.get("frames")
        if not (_is_int(row) and row >= 0):
            raise _fail(f"atlas.states.{state_name}.row 必须是非负整数")
        if not _positive_int(frames):
            raise _fail(f"atlas.states.{state_name}.frames 必须是正整数")
        if "frameDurationMs" in spec and not _positive_int(spec["frameDurationMs"]):
            raise _fail(f"atlas.states.{state_name}.frameDurationMs 必须是正整数")
        if row >= rows:
            raise _fail(f"atlas.states.{state_name}.row={row} 超出图集行数 {rows}")
        if frames > columns:
            raise _fail(f"atlas.states.{state_name}.frames={frames} 超出图集列数 {columns}")
        if frames > MAX_STATE_FRAMES:
            raise _fail(f"atlas.states.{state_name}.frames 超过 256 帧")
        states[state_name] = (row, frames)
    if "idle" not in states:
        raise _fail("atlas.states 必须包含 idle 状态")

    return PetAtlas(
        display_name=name,
        image=image,
        frame_width=frame_width,
        frame_height=frame_height,
        columns=columns,
        rows=rows,
        states=MappingProxyType(states),
        source=sprite,
        details=_pet_details(manifest, name),
    )


def _load_petdex_dir(root: Path, fallback_name: str | None = None) -> PetAtlas:
    if not root.is_dir():
        raise _fail(f"桌宠素材目录不存在：{root}")
    manifest = _read_manifest(root)
    sprite = _sprite_file(root, manifest)
    image = _open_rgba(sprite)
    name = manifest.get("displayName")
    if not isinstance(name, str) or not name.strip():
        name = manifest.get("id")
    if not isinstance(name, str) or not name.strip():
        name = fallback_name or root.name

    schema_version = manifest.get("schemaVersion")
    if schema_version is not None and schema_version != 3:
        raise _fail(f"不支持的 Petdex schemaVersion：{schema_version!r}")
    if schema_version == 3:
        return _v3_atlas(root, manifest, image, name, sprite)
    return _legacy_atlas(root, manifest, image, name, sprite)


def _load_petdex_archive(archive: Path) -> PetAtlas:
    if not archive.is_file():
        raise _fail(f"桌宠压缩包不存在：{archive}")
    if archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise _fail("桌宠压缩包超过 64 MiB")
    try:
        with tempfile.TemporaryDirectory(prefix="turing-pet-") as temporary:
            root = Path(temporary)
            try:
                with ZipFile(archive) as bundle:
                    entries = bundle.infolist()
                    if len(entries) > MAX_ARCHIVE_FILES or sum(info.file_size for info in entries) > MAX_EXTRACTED_BYTES:
                        raise _fail("桌宠压缩包文件数或解压总量超限")
                    names: set[str] = set()
                    for info in entries:
                        member = PurePosixPath(info.filename)
                        if member.is_absolute() or ".." in member.parts or not member.parts or "\\" in info.filename or ":" in info.filename:
                            raise _fail(f"桌宠压缩包包含非法路径：{info.filename}")
                        name = member.as_posix().casefold()
                        if name in names:
                            raise _fail("桌宠压缩包含重名成员")
                        names.add(name)
                        kind = stat.S_IFMT(info.external_attr >> 16)
                        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                            raise _fail("桌宠压缩包不能包含符号链接或特殊文件")
                        if info.flag_bits & 1 or info.file_size > MAX_SPRITE_BYTES or info.file_size > max(1, info.compress_size) * 1000:
                            raise _fail("桌宠压缩包成员加密或解压量超限")
                    bundle.extractall(root)
            except PetSkinError:
                raise
            except (OSError, BadZipFile, RuntimeError, ValueError) as exc:
                raise _fail(f"桌宠压缩包无法读取：{archive}（{exc}）") from exc
            if not (root / "pet.json").is_file():
                # 也接受压缩包内只套了一层目录的常见打包方式。
                children = [entry for entry in root.iterdir() if entry.is_dir()]
                if len(children) == 1 and (children[0] / "pet.json").is_file():
                    root = children[0]
            try:
                atlas = _load_petdex_dir(root, fallback_name=archive.stem)
            except PetSkinError as exc:
                raise _fail(f"桌宠压缩包 {archive.name}：{exc}") from exc
            return replace(atlas, source=archive)
    except OSError as exc:
        raise _fail(f"无法解压桌宠压缩包：{archive}（{exc}）") from exc


def load_petdex(directory: str | Path) -> PetAtlas:
    """加载本地 Petdex 目录、pet.json、zip 压缩包；不访问网络。"""

    raw = Path(directory).expanduser()
    if raw.suffix.lower() == ".zip" and not raw.is_dir():
        return _load_petdex_archive(raw)
    root = raw.parent if raw.is_file() and raw.name == "pet.json" else raw
    return _load_petdex_dir(root)

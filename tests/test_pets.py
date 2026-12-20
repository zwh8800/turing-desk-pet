"""Petdex 素材加载：旧版 v1/v2 网格、v3 atlas、校验错误与渲染接入。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from pet.model import Scene, SceneKind
from pet.pets import PetAtlas, PetSkinError, load_petdex
from pet.render import render


def cell_color(row: int, column: int) -> tuple[int, int, int, int]:
    return (10 + row * 20, 30 + column * 25, 60 + row * 7 + column * 3, 255)


def make_sheet(path: Path, *, rows: int, scale: float = 1.0, fmt: str = "PNG") -> tuple[int, int]:
    cell_width = round(192 * scale)
    cell_height = round(208 * scale)
    image = Image.new("RGBA", (cell_width * 8, cell_height * rows), (0, 0, 0, 0))
    for row in range(rows):
        for column in range(8):
            box = (
                column * cell_width,
                row * cell_height,
                (column + 1) * cell_width,
                (row + 1) * cell_height,
            )
            image.paste(cell_color(row, column), box)
    if fmt == "WEBP":
        image.save(path, "WEBP", lossless=True)
    else:
        image.save(path, fmt)
    return cell_width, cell_height


def make_legacy_pack(
    root: Path,
    *,
    rows: int = 9,
    version: int | None = 1,
    scale: float = 1.0,
    sprite_name: str = "spritesheet.webp",
    manifest: dict | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    fmt = "WEBP" if sprite_name.endswith(".webp") else "PNG"
    make_sheet(root / sprite_name, rows=rows, scale=scale, fmt=fmt)
    raw = {
        "id": "test-pet",
        "displayName": "测试桌宠",
        "spritesheetPath": sprite_name,
    }
    if version is not None:
        raw["spriteVersionNumber"] = version
    if manifest:
        raw.update(manifest)
    (root / "pet.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return root


def make_v3_pack(root: Path, *, states: dict, width: int = 384, height: int = 624) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    frame_width, frame_height = 192, 208
    for row in range(height // frame_height):
        for column in range(width // frame_width):
            image.paste(
                cell_color(row, column),
                (
                    column * frame_width,
                    row * frame_height,
                    (column + 1) * frame_width,
                    (row + 1) * frame_height,
                ),
            )
    image.save(root / "spritesheet.png")
    raw = {
        "schemaVersion": 3,
        "slug": "test-pack",
        "displayName": "测试图集",
        "license": "cc0",
        "atlas": {
            "width": width,
            "height": height,
            "frameWidth": frame_width,
            "frameHeight": frame_height,
            "states": states,
        },
    }
    (root / "pet.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return root


def test_load_legacy_v1_and_map_scene_kinds_to_frames(tmp_path) -> None:
    root = make_legacy_pack(tmp_path / "v1", rows=9, version=None, sprite_name="spritesheet.png")

    atlas = load_petdex(root)

    assert isinstance(atlas, PetAtlas)
    assert atlas.display_name == "测试桌宠"
    assert (atlas.columns, atlas.rows) == (8, 9)
    assert (atlas.frame_width, atlas.frame_height) == (192, 208)
    assert atlas.states["idle"] == (0, 6)
    assert atlas.states["review"] == (8, 6)
    expected_cells = {
        SceneKind.IDLE: (0, 0),
        SceneKind.WORKING: (7, 1),
        SceneKind.WAITING: (6, 0),
        SceneKind.DONE: (4, 2),
        SceneKind.FAILED: (5, 0),
    }
    for kind, (row, column) in expected_cells.items():
        frame = atlas.frame_for(kind)
        assert frame.size == (192, 208)
        assert frame.mode == "RGBA"
        assert frame.getpixel((7, 9)) == cell_color(row, column), kind
    # 直接传 pet.json 路径同样可用。
    assert load_petdex(root / "pet.json").source == root / "spritesheet.png"


def test_load_legacy_v2_scaled_webp(tmp_path) -> None:
    root = make_legacy_pack(
        tmp_path / "v2", rows=11, version=2, scale=0.5, sprite_name="spritesheet.webp"
    )

    atlas = load_petdex(root)

    assert atlas.image.size == (768, 1144)
    assert (atlas.columns, atlas.rows) == (8, 11)
    assert (atlas.frame_width, atlas.frame_height) == (96, 104)
    assert atlas.states["review"] == (8, 6)
    frame = atlas.frame_for(SceneKind.DONE)
    assert frame.size == (96, 104)
    assert frame.getpixel((11, 13)) == cell_color(4, 2)
    assert atlas.frame_for(SceneKind.WORKING).getpixel((5, 5)) == cell_color(7, 1)


def test_v3_atlas_partial_states_fall_back_to_idle(tmp_path) -> None:
    states = {
        "idle": {"row": 0, "frames": 2, "frameDurationMs": 300},
        "running": {"row": 1, "frames": 2},
        "waiting": {"row": 2, "frames": 2},
    }
    root = make_v3_pack(tmp_path / "v3", states=states)

    atlas = load_petdex(root)

    assert atlas.display_name == "测试图集"
    assert atlas.states == {
        "idle": (0, 2),
        "running": (1, 2),
        "waiting": (2, 2),
    }
    assert atlas.frame_for(SceneKind.IDLE).getpixel((4, 4)) == cell_color(0, 0)
    assert atlas.frame_for(SceneKind.WORKING).getpixel((4, 4)) == cell_color(1, 1)
    assert atlas.frame_for(SceneKind.WAITING).getpixel((4, 4)) == cell_color(2, 0)
    # v3 只要求声明 idle；缺失状态回退到 idle 的第一帧。
    assert atlas.frame_for(SceneKind.DONE).tobytes() == atlas.frame_for(SceneKind.IDLE).tobytes()
    assert atlas.frame_for(SceneKind.FAILED).tobytes() == atlas.frame_for(SceneKind.IDLE).tobytes()


@pytest.mark.parametrize(
    ("states", "message"),
    [
        ({"running": {"row": 0, "frames": 2}}, "必须包含 idle"),
        ({"idle": {"row": 9, "frames": 1}}, "超出图集行数"),
        ({"idle": {"row": 0, "frames": 3}}, "超出图集列数"),
        ({"idle": {"row": -1, "frames": 1}}, "非负整数"),
        ({"idle": {"row": 0, "frames": 0}}, "正整数"),
        ({"idle": {"row": 0, "frames": 1, "frameDurationMs": 0}}, "frameDurationMs"),
        ({"idle": {"row": 0, "frames": 1}, "unknown": {"row": 0, "frames": 1}}, "未知状态"),
    ],
)
def test_v3_rejects_invalid_states(tmp_path, states, message) -> None:
    root = make_v3_pack(tmp_path / "bad-v3", states=states)
    with pytest.raises(PetSkinError, match=message):
        load_petdex(root)


def test_v3_rejects_image_or_manifest_dimension_mismatch(tmp_path) -> None:
    states = {"idle": {"row": 0, "frames": 2}}
    root = make_v3_pack(tmp_path / "declared", states=states, width=384, height=624)
    manifest_path = root / "pet.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["atlas"]["width"] = 576
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(PetSkinError, match="不一致"):
        load_petdex(root)

    manifest["atlas"]["width"] = 384
    manifest["atlas"]["height"] = 625
    manifest["atlas"]["frameHeight"] = 125
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(PetSkinError, match="不一致"):
        load_petdex(root)

    # 图与清单一致，但 width 不能被 frameWidth 整除。
    root2 = tmp_path / "not-divisible"
    root2.mkdir()
    Image.new("RGBA", (385, 208)).save(root2 / "spritesheet.png")
    manifest = {
        "schemaVersion": 3,
        "slug": "test-pack",
        "displayName": "测试图集",
        "license": "cc0",
        "atlas": {
            "width": 385,
            "height": 208,
            "frameWidth": 192,
            "frameHeight": 208,
            "states": states,
        },
    }
    (root2 / "pet.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(PetSkinError, match="整除"):
        load_petdex(root2)


def test_v3_requires_valid_dimension_fields(tmp_path) -> None:
    states = {"idle": {"row": 0, "frames": 1}}
    root = make_v3_pack(tmp_path / "bad-dims", states=states)
    manifest_path = root / "pet.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["atlas"]["frameWidth"] = True
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(PetSkinError, match="frameWidth 必须是正整数"):
        load_petdex(root)


@pytest.mark.parametrize(
    ("version", "rows", "message"),
    [
        (1, 11, "不匹配"),
        (2, 9, "不匹配"),
        (3, 9, "只能是 1 或 2"),
        ("2", 11, "只能是 1 或 2"),
    ],
)
def test_legacy_rejects_version_layout_mismatch(tmp_path, version, rows, message) -> None:
    root = make_legacy_pack(tmp_path / "mismatch", rows=rows, version=version)
    with pytest.raises(PetSkinError, match=message):
        load_petdex(root)


def test_legacy_rejects_bad_image_dimensions(tmp_path) -> None:
    root = tmp_path / "bad-size"
    root.mkdir()
    Image.new("RGBA", (1536, 1873)).save(root / "spritesheet.webp", "WEBP", lossless=True)
    (root / "pet.json").write_text(
        json.dumps({"id": "x", "spritesheetPath": "spritesheet.webp"}), encoding="utf-8"
    )
    with pytest.raises(PetSkinError, match="8×9 或 8×11"):
        load_petdex(root)


def test_manifest_and_file_errors_are_actionable(tmp_path) -> None:
    with pytest.raises(PetSkinError, match="目录不存在"):
        load_petdex(tmp_path / "absent")

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PetSkinError, match="缺少 pet.json"):
        load_petdex(empty)

    (empty / "pet.json").write_text("not json", encoding="utf-8")
    with pytest.raises(PetSkinError, match="合法 JSON"):
        load_petdex(empty)

    (empty / "pet.json").write_text("[]", encoding="utf-8")
    with pytest.raises(PetSkinError, match="顶层必须是对象"):
        load_petdex(empty)

    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "pet.json").write_text(
        json.dumps({"id": "x", "spritesheetPath": "https://example.test/pet.webp"}),
        encoding="utf-8",
    )
    with pytest.raises(PetSkinError, match="不能是网络地址"):
        load_petdex(remote)

    traversal = tmp_path / "traversal"
    traversal.mkdir()
    (traversal / "pet.json").write_text(
        json.dumps({"id": "x", "spritesheetPath": "../outside.webp"}), encoding="utf-8"
    )
    with pytest.raises(PetSkinError, match="桌宠目录内的相对路径"):
        load_petdex(traversal)

    missing = tmp_path / "missing-sprite"
    missing.mkdir()
    (missing / "pet.json").write_text(json.dumps({"id": "x"}), encoding="utf-8")
    with pytest.raises(PetSkinError, match="缺少 spritesheet"):
        load_petdex(missing)

    declared_missing = tmp_path / "declared-missing"
    declared_missing.mkdir()
    (declared_missing / "pet.json").write_text(
        json.dumps({"id": "x", "spritesheetPath": "artwork.webp"}), encoding="utf-8"
    )
    with pytest.raises(PetSkinError, match="找不到 pet.json 指定的精灵图"):
        load_petdex(declared_missing)

    unsupported = make_legacy_pack(tmp_path / "future", manifest={"schemaVersion": 2})
    with pytest.raises(PetSkinError, match="不支持的 Petdex schemaVersion"):
        load_petdex(unsupported)


def test_render_with_pet_atlas_replaces_builtin_cat_in_every_state(tmp_path) -> None:
    atlas = load_petdex(make_legacy_pack(tmp_path / "v2", rows=11, version=2))

    for kind in SceneKind:
        scene = Scene(kind=kind)
        default = render(scene)
        custom = render(scene, atlas)
        assert custom.size == (480, 320)
        assert custom.mode == "RGB"
        assert custom.tobytes() != default.tobytes(), kind


def test_rendered_pet_uses_full_left_panel_size(tmp_path) -> None:
    """防止图集帧按 1× 画进 3× 合成层后再整体缩小，导致宠物只有三分之一大。"""
    atlas = load_petdex(make_legacy_pack(tmp_path / "v1"))
    image = render(Scene(kind=SceneKind.IDLE), atlas)

    left_panel = image.crop((0, 50, 180, 300))
    counts = {color: count for count, color in left_panel.getcolors(maxcolors=100000)}
    # idle 的第一帧是合成图里的纯色 (10, 30, 60)；正确的 150×164 缩放后有两万多个像素。
    assert counts.get((10, 30, 60), 0) > 18000

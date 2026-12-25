"""渲染器：输出尺寸、五态差异与文本截断不溢出。"""

from __future__ import annotations

from PIL import Image

from pet.model import RecentTask, Scene, SceneKind
from pet.render import _Painter, _clip_columns, _columns, _font, fit_text, render, render_png

TITLE = "修复一个非常非常长的标题，确保它不会溢出卡片边界"
SUMMARY = "正在运行一个步骤很多的命令，并检查所有可能出现的错误分支"


def scenes() -> dict[SceneKind, Scene]:
    return {
        SceneKind.IDLE: Scene(kind=SceneKind.IDLE),
        SceneKind.WORKING: Scene(kind=SceneKind.WORKING, source="dsh", title=TITLE, summary=SUMMARY, working_count=1),
        SceneKind.WAITING: Scene(kind=SceneKind.WAITING, source="codex", title=TITLE, summary=SUMMARY, more_count=3),
        SceneKind.DONE: Scene(kind=SceneKind.DONE, source="dsh", title=TITLE, summary=SUMMARY, result="completed"),
        SceneKind.FAILED: Scene(kind=SceneKind.FAILED, source="codex", title=TITLE, summary=SUMMARY, error_code="rate_limit"),
    }


def test_five_states_render_to_distinct_480x320_rgb_images() -> None:
    rendered = {kind: render(scene) for kind, scene in scenes().items()}
    for kind, image in rendered.items():
        assert image.size == (480, 320), kind
        assert image.mode == "RGB", kind
    assert len({image.tobytes() for image in rendered.values()}) == 5


def test_hidpi_five_states_render_from_high_resolution_layer() -> None:
    rendered = {kind: render(scene, scale=2) for kind, scene in scenes().items()}
    for kind, image in rendered.items():
        assert image.size == (960, 640), kind
        assert image.mode == "RGB", kind
        standard = render(scenes()[kind])
        assert render(scenes()[kind], scale=1).tobytes() == standard.tobytes()
        assert image.tobytes() != standard.resize(image.size, Image.Resampling.LANCZOS).tobytes()
    assert len({image.tobytes() for image in rendered.values()}) == 5


def test_source_badges_change_output() -> None:
    dsh = render(Scene(kind=SceneKind.WORKING, source="dsh", title="任务", working_count=1))
    codex = render(Scene(kind=SceneKind.WORKING, source="codex", title="任务", working_count=1))
    mixed = render(Scene(kind=SceneKind.WORKING, source=None, title="2 个任务进行中", working_count=2))
    assert len({dsh.tobytes(), codex.tobytes(), mixed.tobytes()}) == 3


def test_two_or_three_working_titles_draw_each_row_instead_of_the_summary(monkeypatch) -> None:
    drawn: list[str] = []
    original = _Painter.text

    def record(self, x, y, value, **kwargs):
        drawn.append(value)
        return original(self, x, y, value, **kwargs)

    monkeypatch.setattr(_Painter, "text", record)
    two = Scene(
        kind=SceneKind.WORKING,
        title="2 个任务进行中",
        working_count=2,
        working_titles=("修复登录", "重构支付"),
    )
    assert render(two).size == (480, 320)
    assert "修复登录" in drawn and "重构支付" in drawn
    assert "2 个任务进行中" not in drawn

    drawn.clear()
    three = Scene(
        kind=SceneKind.WORKING,
        title="3 个任务进行中",
        working_count=3,
        working_titles=("修复登录", "重构支付", "非常长的任务标题" * 20),
    )
    assert render(three).size == (480, 320)
    assert {"修复登录", "重构支付"} <= set(drawn)
    assert any(label.endswith("…") for label in drawn)
    assert "3 个任务进行中" not in drawn

    drawn.clear()
    four = Scene(
        kind=SceneKind.WORKING,
        title="4 个任务进行中",
        working_count=4,
        working_titles=(),
    )
    assert render(four).size == (480, 320)
    assert "4 个任务进行中" in drawn


def test_render_handles_empty_and_long_text_without_blowing_up() -> None:
    for kind in SceneKind:
        empty = render(Scene(kind=kind))
        long = render(
            Scene(
                kind=kind,
                source="mixed",
                title="长" * 300 + "\n\t第二行",
                summary="摘要" * 500 + "\x00控制符",
                error_code="error_" + "x" * 300,
                result="blocked",
                more_count=99,
                working_count=99,
            )
        )
        assert empty.size == long.size == (480, 320)
        if kind is SceneKind.IDLE:
            # 空闲态刻意不展示会话元数据，长文本不应改变画面。
            assert empty.tobytes() == long.tobytes()
        else:
            assert empty.tobytes() != long.tobytes()


def test_render_png_writes_rgb_png_and_parent_dirs(tmp_path) -> None:
    target = tmp_path / "nested" / "snapshots" / "idle.png"
    render_png(Scene(kind=SceneKind.IDLE), target)
    with Image.open(target) as image:
        assert image.format == "PNG"
        assert image.size == (480, 320)
        assert image.mode == "RGB"
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_fit_text_keeps_short_text_and_normalizes_controls() -> None:
    font = _font(40, "bold")
    assert fit_text("  你好\n世界  ", font, 2_000, 36) == "你好 世界"
    assert fit_text("", font, 100, 36) == ""
    assert fit_text("   \n", font, 100, 36) == ""
    assert "…" not in fit_text("短标题", font, 2_000, 36)


def test_fit_text_clips_by_columns_and_pixel_width() -> None:
    bold = _font(54, "bold")
    text = "修复一个非常非常长的标题，确保它不会溢出卡片边界ABC123"
    clipped = fit_text(text, bold, 10_000, 36)
    assert clipped.endswith("…")
    assert _columns(clipped) <= 36
    assert bold.getlength(clipped) <= 10_000

    narrow = fit_text(text, bold, 300, 36)
    assert narrow.endswith("…")
    assert bold.getlength(narrow) <= 300
    assert len(narrow) < len(clipped)

    ascii_only = fit_text("A" * 80, bold, bold.getlength("A" * 12), 80)
    assert ascii_only.endswith("…")
    assert bold.getlength(ascii_only) <= bold.getlength("A" * 12)

    # 宽度连省略号都放不下时只返回空串，不溢出。
    assert fit_text("任何文字", bold, 1, 36) == ""


def test_clip_columns_handles_wide_and_narrow_characters() -> None:
    assert _columns("A中…") == 4
    assert _clip_columns("ABC", 5) == "ABC"
    clipped = _clip_columns("中文字符", 5)
    assert clipped == "中文…"
    assert _columns(clipped) == 5
    assert _clip_columns("中文", 1) == "…"


def test_idle_recent_checks_and_clipped_titles(monkeypatch) -> None:
    labels = []
    original = _Painter.text

    def capture(self, x, y, value, **kwargs):
        labels.append(value)
        original(self, x, y, value, **kwargs)

    monkeypatch.setattr(_Painter, "text", capture)
    tasks = (RecentTask(TITLE, "completed"), RecentTask("检查构建", "ended"))
    image = render(Scene(SceneKind.IDLE, recent_tasks=tasks))
    assert labels[-4:-2] == ["休息中", "最近结束"]
    assert labels[-2].endswith("…")
    assert labels[-1] == "检查构建"
    for y in (193, 225):
        colors = [image.getpixel((x, row)) for x in range(214, 230) for row in range(y - 8, y + 8)]
        assert any(g > 130 and r < 60 and b < 100 for r, g, b in colors)
        assert any(min(rgb) > 240 for rgb in colors)

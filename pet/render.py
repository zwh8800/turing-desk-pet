"""把纯数据场景渲染为屏幕画面或高分辨率桌面预览。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

from .config import SCREEN_HEIGHT, SCREEN_WIDTH
from .header import HeaderInfo
from .model import Scene, SceneKind
from .pets import PetAtlas
from .protocol import plain_text

SCALE = 3
_SIZE = (SCREEN_WIDTH * SCALE, SCREEN_HEIGHT * SCALE)
BUILTIN_ANIMATION_FRAMES = 4
# 桌宠动画的半开脏矩形 (left, top, right, bottom)；覆盖该素材所有状态、所有帧的位移。
# 值由 tests/ 的全帧差分检查约束；只包含桌宠，不含顶栏、卡片与渐变底。
_PET_REGION_BUILTIN = (33, 63, 210, 274)
# 图集帧缩放到约 150×164 后贴到 (92, 258)；阴影椭圆到 y=263，另留 2px
# 给整层 3× 缩小回 1× 时的 Lanczos 邻域扩散，避免边界像素残留旧帧。
_PET_REGION_PETDEX = (12, 90, 172, 264)


@dataclass(frozen=True, slots=True)
class _Palette:
    bg_top: str
    bg_bottom: str
    accent: str
    accent_dark: str
    card_fill: str
    card_border: str
    pill_fill: str
    pill_border: str


_PALETTES = {
    SceneKind.IDLE: _Palette(
        "#F9F7FF", "#E9E2FF", "#8B5CF6", "#5B21B6", "#FCFAFF", "#DDD6FE", "#EDE9FE", "#DDD6FE"
    ),
    SceneKind.WORKING: _Palette(
        "#F2F9FF", "#D7E8FF", "#0EA5E9", "#0369A1", "#FBFDFF", "#B7DCFA", "#E0F2FE", "#BAE6FD"
    ),
    SceneKind.WAITING: _Palette(
        "#FFF9EE", "#FFE1AF", "#F59E0B", "#B45309", "#FFFEFA", "#F3CE83", "#FFF1D6", "#FCDCA0"
    ),
    SceneKind.DONE: _Palette(
        "#F4FDF7", "#D3F8E1", "#22C55E", "#15803D", "#FBFFFC", "#B4EDCA", "#E2F9EB", "#BBF7D0"
    ),
    SceneKind.FAILED: _Palette(
        "#FFF5F6", "#FFD7DE", "#EF4444", "#B91C1C", "#FFFDFD", "#F5BDC7", "#FFE4E8", "#FECDD3"
    ),
}

_BADGES = {
    "dsh": ("DSH", "#0D9488", "#D1FAF1", "#99F6E4", "#0F766E"),
    "codex": ("Codex", "#2563EB", "#DBEAFE", "#BFDBFE", "#1D4ED8"),
    "mixed": ("多任务", "#0EA5E9", "#E0F2FE", "#BAE6FD", "#0369A1"),
    "idle": ("空闲", "#8B5CF6", "#EDE9FE", "#DDD6FE", "#6D28D9"),
}

_FONT_CANDIDATES = {
    "regular": [
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
        ("/System/Library/Fonts/STHeiti Light.ttc", 1),
        ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ],
    "bold": [
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),
        ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
        ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
    ],
}


@lru_cache(maxsize=64)
def _font(pixel_size: int, weight: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path, index in _FONT_CANDIDATES.get(weight, _FONT_CANDIDATES["regular"]):
        if not Path(path).exists():
            continue
        try:
            return ImageFont.truetype(path, pixel_size, index=index)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=pixel_size)
    except TypeError:
        return ImageFont.load_default()


def _font_at(size: float, weight: str = "regular"):
    return _font(max(1, round(size * SCALE)), weight)


def _columns(text: str) -> int:
    import unicodedata

    total = 0
    for char in text:
        total += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
    return total


def _clip_columns(text: str, max_columns: int) -> str:
    if _columns(text) <= max_columns:
        return text
    used = 0
    kept: list[str] = []
    for char in text:
        width = 2 if ord(char) > 0x2E7F else 1
        if used + width > max(1, max_columns - 1):
            break
        kept.append(char)
        used += width
    return "".join(kept).rstrip() + "…"


def fit_text(text: str, font, max_width: float, max_columns: int) -> str:
    """先按全角列数上限截断，再按像素宽度做省略，保证不溢出版面。"""

    clean = plain_text(text)
    if not clean:
        return ""
    clipped = _clip_columns(clean, max_columns)
    if font.getlength(clipped) <= max_width:
        return clipped
    ellipsis = "…"
    if font.getlength(ellipsis) > max_width:
        return ""
    low, high = 0, len(clipped)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = clipped[:middle].rstrip() + ellipsis
        if font.getlength(candidate) <= max_width:
            low = middle
        else:
            high = middle - 1
    return clipped[:low].rstrip() + ellipsis if low else ellipsis


def _rgb(color: str | tuple[int, ...]) -> tuple[int, int, int]:
    value = ImageColor.getrgb(color)
    return value[0], value[1], value[2]


def _mix(color_a: str, color_b: str, amount: float) -> tuple[int, int, int]:
    a, b = _rgb(color_a), _rgb(color_b)
    return tuple(round(a[i] * (1 - amount) + b[i] * amount) for i in range(3))


def _gradient(palette: _Palette, scale: int = 1) -> Image.Image:
    top = np.array(_rgb(palette.bg_top), dtype=np.float32)
    bottom = np.array(_rgb(palette.bg_bottom), dtype=np.float32)
    width, height = SCREEN_WIDTH * scale, SCREEN_HEIGHT * scale
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    t = (xs / width * 0.36 + ys / height * 0.64)[..., None]
    data = np.rint(top * (1 - t) + bottom * t).astype(np.uint8)
    return Image.fromarray(data, "RGB").convert("RGBA")


def _sample_cubic(p0, p1, p2, p3, steps: int = 18):
    points = []
    for index in range(steps + 1):
        t = index / steps
        u = 1 - t
        x = u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0]
        y = u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]
        points.append((x, y))
    return points


def _sample_quad(p0, p1, p2, steps: int = 12):
    points = []
    for index in range(steps + 1):
        t = index / steps
        u = 1 - t
        points.append(
            (
                u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1],
            )
        )
    return points


class _Painter:
    def __init__(self, palette: _Palette) -> None:
        self.palette = palette
        self.layer = Image.new("RGBA", _SIZE, (0, 0, 0, 0))
        self.draw = ImageDraw.Draw(self.layer)

    def point(self, x: float, y: float) -> tuple[int, int]:
        return round(x * SCALE), round(y * SCALE)

    def box(self, x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        return (
            round(x0 * SCALE),
            round(y0 * SCALE),
            round(x1 * SCALE),
            round(y1 * SCALE),
        )

    def rounded(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        *,
        fill: str | tuple[int, ...] | None = None,
        outline: str | tuple[int, ...] | None = None,
        width: float = 1,
    ) -> None:
        self.draw.rounded_rectangle(
            self.box(x0, y0, x1, y1),
            radius=round(radius * SCALE),
            fill=fill,
            outline=outline,
            width=max(1, round(width * SCALE)),
        )

    def ellipse(
        self,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        *,
        fill: str | tuple[int, ...] | None = None,
        outline: str | tuple[int, ...] | None = None,
        width: float = 1,
    ) -> None:
        self.draw.ellipse(
            self.box(cx - rx, cy - ry, cx + rx, cy + ry),
            fill=fill,
            outline=outline,
            width=max(1, round(width * SCALE)),
        )

    def polygon(
        self,
        points: list[tuple[float, float]],
        *,
        fill: str | tuple[int, ...],
        outline: str | tuple[int, ...] | None = None,
        width: float = 1,
    ) -> None:
        scaled = [self.point(x, y) for x, y in points]
        self.draw.polygon(scaled, fill=fill)
        if outline is not None:
            self.polyline(points + [points[0]], fill=outline, width=width)

    def line(
        self,
        points: list[tuple[float, float]],
        *,
        fill: str | tuple[int, ...],
        width: float = 1,
        round_caps: bool = True,
    ) -> None:
        scaled = [self.point(x, y) for x, y in points]
        pixel_width = max(1, round(width * SCALE))
        self.draw.line(scaled, fill=fill, width=pixel_width, joint="curve")
        if round_caps:
            radius = pixel_width / 2
            for x, y in (scaled[0], scaled[-1]):
                self.draw.ellipse(
                    (round(x - radius), round(y - radius), round(x + radius), round(y + radius)),
                    fill=fill,
                )

    def polyline(self, points, *, fill, width=1, round_caps=True) -> None:
        self.line(points, fill=fill, width=width, round_caps=round_caps)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float,
        weight: str = "regular",
        fill: str | tuple[int, ...],
        anchor: str = "lm",
    ) -> None:
        self.draw.text(
            self.point(x, y),
            value,
            font=_font_at(size, weight),
            fill=fill,
            anchor=anchor,
        )

    def shadow(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        *,
        dy: float = 6,
        blur: float = 5,
        alpha: int = 35,
    ) -> None:
        shadow = Image.new("RGBA", _SIZE, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        bx0, by0, bx1, by1 = self.box(x0, y0 + dy, x1, y1 + dy)
        shadow_draw.rounded_rectangle(
            (bx0, by0, bx1, by1), radius=round(radius * SCALE), fill=(15, 23, 42, alpha)
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(blur * SCALE))
        self.layer.alpha_composite(shadow)

    def soft_circle(self, cx: float, cy: float, radius: float, fill: str, alpha: int, blur: float) -> None:
        cloud = Image.new("RGBA", _SIZE, (0, 0, 0, 0))
        cloud_draw = ImageDraw.Draw(cloud)
        box = self.box(cx - radius, cy - radius, cx + radius, cy + radius)
        cloud_draw.ellipse(box, fill=(*_rgb(fill), alpha))
        cloud = cloud.filter(ImageFilter.GaussianBlur(blur * SCALE))
        self.layer.alpha_composite(cloud)


def _draw_badge(p: _Painter, scene: Scene) -> None:
    if scene.kind == SceneKind.IDLE:
        key = "idle"
    elif scene.kind == SceneKind.WORKING and scene.source is None:
        key = "mixed"
    else:
        key = scene.source or "mixed"
    label, dot, fill, border, text = _BADGES[key]
    width = 64 if key == "idle" else 78
    x0 = 456 - width
    y0, y1 = 13, 39
    p.rounded(x0, y0, x0 + width, y1, 13, fill=fill, outline=border, width=1)
    p.ellipse(x0 + 16, (y0 + y1) / 2, 3.2, 3.2, fill=dot)
    p.text(x0 + width / 2 + 8, (y0 + y1) / 2, label, size=12, weight="bold", fill=text, anchor="mm")


def _draw_weather_icon(p: _Painter, kind: str, x: float, y: float, size: float) -> None:
    """在顶栏 (x, y) 左上角画约 size×size 的天气图标；方案 A 的 17px 小图标。"""

    def oval(x0: float, y0: float, x1: float, y1: float, fill: str) -> None:
        p.draw.ellipse(p.box(x + x0 * size, y + y0 * size, x + x1 * size, y + y1 * size), fill=fill)

    def cloud(fill: str, *, lift: float = 0.0) -> None:
        oval(0.06, 0.48 - lift, 0.54, 0.85 - lift, fill)
        oval(0.25, 0.36 - lift, 0.66, 0.81 - lift, fill)
        oval(0.48, 0.28 - lift, 0.91, 0.74 - lift, fill)
        p.draw.rounded_rectangle(
            p.box(x + 0.06 * size, y + (0.56 - lift) * size, x + 0.92 * size, y + (0.86 - lift) * size),
            radius=round(0.14 * size * SCALE),
            fill=fill,
        )

    def sun(cx: float, cy: float, radius: float) -> None:
        p.draw.ellipse(
            p.box(x + (cx - radius) * size, y + (cy - radius) * size, x + (cx + radius) * size, y + (cy + radius) * size),
            fill="#FACC15",
        )

    def rays(cx: float, cy: float) -> None:
        for angle in range(0, 360, 45):
            radians = math.radians(angle)
            dx, dy = math.cos(radians), math.sin(radians)
            p.line(
                [
                    (x + (cx + dx * 0.34) * size, y + (cy + dy * 0.34) * size),
                    (x + (cx + dx * 0.45) * size, y + (cy + dy * 0.45) * size),
                ],
                fill="#F59E0B",
                width=0.075 * size,
            )

    if kind == "clear":
        sun(0.50, 0.50, 0.23)
        rays(0.50, 0.50)
    elif kind == "partly":
        sun(0.69, 0.30, 0.22)
        rays(0.69, 0.30)
        cloud("#60A5FA")
    elif kind == "rain":
        cloud("#60A5FA", lift=0.05)
        for offset in (0.30, 0.50, 0.70):
            p.line(
                [
                    (x + offset * size, y + 0.90 * size),
                    (x + (offset - 0.04) * size, y + 1.04 * size),
                ],
                fill="#38BDF8",
                width=0.08 * size,
            )
    elif kind == "snow":
        cloud("#93C5FD", lift=0.05)
        for offset, drop_y in ((0.30, 0.98), (0.50, 1.04), (0.70, 0.98)):
            p.draw.ellipse(
                p.box(
                    x + (offset - 0.055) * size,
                    y + (drop_y - 0.055) * size,
                    x + (offset + 0.055) * size,
                    y + (drop_y + 0.055) * size,
                ),
                fill="#60A5FA",
            )
    elif kind == "fog":
        for start_x, end_x, row_y in ((0.16, 0.84, 0.34), (0.08, 0.92, 0.58), (0.22, 0.78, 0.82)):
            p.line(
                [(x + start_x * size, y + row_y * size), (x + end_x * size, y + row_y * size)],
                fill="#94A3B8",
                width=0.09 * size,
            )
    elif kind == "thunder":
        cloud("#64748B", lift=0.08)
        p.draw.polygon(
            [
                p.point(x + 0.55 * size, y + 0.80 * size),
                p.point(x + 0.41 * size, y + 0.99 * size),
                p.point(x + 0.53 * size, y + 0.97 * size),
                p.point(x + 0.47 * size, y + 1.15 * size),
                p.point(x + 0.64 * size, y + 0.92 * size),
                p.point(x + 0.52 * size, y + 0.94 * size),
            ],
            fill="#F59E0B",
        )
    else:  # cloudy / unknown：灰蓝云，不靠颜色误导成晴天。
        cloud("#94A3B8", lift=0.04)


def _draw_header_info(p: _Painter, scene: Scene, header: HeaderInfo) -> None:
    """方案 A：日期、时间、分隔、天气图标与天气文案在顶栏中间居中。"""

    center_x = 242.0
    baseline_y = 24.0
    gap_date_time = 6.0
    gap_divider = 11.0
    divider_width = 0.8
    divider_height = 18.0
    icon_size = 17.0
    gap_icon = 4.0
    brand_width = _font_at(13, "bold").getlength("Turing 桌宠") / SCALE
    window_left = 38.0 + brand_width + 10.0
    badge_left = 456.0 - (64.0 if scene.kind == SceneKind.IDLE else 78.0)
    max_width = 2.0 * min(center_x - window_left, badge_left - 10.0 - center_x)

    date_size, time_size, weather_size = 12.5, 13.0, 12.5
    for _ in range(8):
        date_font = _font_at(date_size, "regular")
        time_font = _font_at(time_size, "bold")
        weather_font = _font_at(weather_size, "regular")
        date_width = date_font.getlength(header.date_text) / SCALE
        time_width = time_font.getlength(header.time_text) / SCALE
        weather_width = weather_font.getlength(header.weather_text) / SCALE
        total_width = (
            date_width
            + gap_date_time
            + time_width
            + (gap_divider + divider_width + gap_divider + icon_size + gap_icon + weather_width
               if header.weather_text else 0)
        )
        if total_width <= max_width:
            break
        factor = max(0.86, max_width / total_width * 0.99)
        date_size *= factor
        time_size *= factor
        weather_size *= factor

    start_x = center_x - total_width / 2.0
    p.text(start_x, baseline_y, header.date_text, size=date_size, fill="#64748B")
    x = start_x + date_width + gap_date_time
    p.text(x, baseline_y - 0.3, header.time_text, size=time_size, weight="bold", fill=p.palette.accent_dark)
    if not header.weather_text:
        return
    x += time_width + gap_divider
    p.draw.rectangle(
        p.box(x, baseline_y - divider_height / 2.0, x + divider_width, baseline_y + divider_height / 2.0),
        fill="#CBD5E1",
    )
    x += divider_width + gap_divider
    _draw_weather_icon(p, header.weather_kind, x, baseline_y - icon_size / 2.0, icon_size)
    x += icon_size + gap_icon
    p.text(x, baseline_y, header.weather_text, size=weather_size, fill="#475569")


def _draw_top_bar(p: _Painter, scene: Scene, header: HeaderInfo | None = None) -> None:
    accent = p.palette.accent_dark
    # 品牌小星点
    p.ellipse(24, 24, 4.2, 4.2, fill="#F59E0B")
    p.ellipse(18, 20.5, 1.5, 1.5, fill="#FBBF24")
    p.ellipse(30, 20.5, 1.5, 1.5, fill="#FBBF24")
    p.ellipse(24, 15.5, 1.2, 1.2, fill="#FCD34D")
    p.text(38, 24, "Turing 桌宠", size=13, weight="bold", fill="#475569")
    if header is not None:
        _draw_header_info(p, scene, header)
    divider = _mix(p.palette.bg_top, accent, 0.14)
    p.line([(0, 48), (SCREEN_WIDTH, 48)], fill=divider, width=1, round_caps=False)
    _draw_badge(p, scene)


def _draw_petdex(p: _Painter, scene: Scene, pet: PetAtlas, tick: int | None) -> None:
    """把 Petdex 图集里的对应状态帧放到左栏，按 tick 在该状态的帧间循环。"""
    cx, bottom = 92, 258
    frame = pet.frame_for(scene.kind, tick)
    scale = min(150 * SCALE / frame.width, 164 * SCALE / frame.height)
    width = max(1, round(frame.width * scale))
    height = max(1, round(frame.height * scale))
    frame = frame.resize((width, height), Image.Resampling.LANCZOS)
    shadow = _mix(p.palette.bg_bottom, "#1E293B", 0.18)
    p.ellipse(cx, bottom - 1, 45, 6, fill=shadow)
    p.layer.alpha_composite(
        frame,
        (round(cx * SCALE - width / 2), round(bottom * SCALE - height)),
    )


def _draw_pet(p: _Painter, scene: Scene, pet: PetAtlas | None = None, tick: int | None = 0) -> None:
    if pet is not None:
        _draw_petdex(p, scene, pet, tick)
        return

    cx, cy = 102, 192
    kind = scene.kind
    phase = (tick or 0) % BUILTIN_ANIMATION_FRAMES
    if kind == SceneKind.IDLE:
        cy += (0, -1, 0, 1)[phase]
    elif kind == SceneKind.WORKING:
        cy += (0, 1, 0, 1)[phase]
    elif kind == SceneKind.WAITING:
        cx += (0, 1, 0, -1)[phase]
    elif kind == SceneKind.DONE:
        cy += (0, -4, -1, 0)[phase]
    else:  # FAILED
        cx += (0, -1, 0, 1)[phase]
    palette = p.palette
    orange = "#F4A261"
    orange_dark = "#C97B2E"
    brown = "#3B2314"
    cream = "#FFF3E0"
    shadow = _mix(palette.bg_bottom, "#7C2D12", 0.18)
    blush = _mix(cream, "#FB9A9A", 0.55)
    whisker = _mix(orange, orange_dark, 0.6)

    p.ellipse(cx, cy + 68, 46, 7, fill=shadow)

    # 尾巴：先画深色外轮廓，再画内层
    tail = _sample_cubic((42, 26), (68, 16), (70, -14), (44, -26)) + _sample_cubic(
        (44, -26), (30, -33), (20, -30), (14, -22)
    )[1:]
    tail_points = [(cx + x, cy + y) for x, y in tail]
    p.line(tail_points, fill=orange_dark, width=16)
    p.line(tail_points, fill=orange, width=11)

    # 耳朵
    left_ear = [(cx - 32, cy - 50), (cx - 40, cy - 90), (cx - 6, cy - 66)]
    right_ear = [(cx + 32, cy - 52), (cx + 58, cy - 86), (cx + 54, cy - 42)]
    p.polygon(left_ear, fill=orange, outline=orange_dark, width=2.4)
    p.polygon(right_ear, fill=orange, outline=orange_dark, width=2.4)
    p.polygon(
        [(cx - 28, cy - 61), (cx - 33, cy - 81), (cx - 15, cy - 66)],
        fill="#FFD9B3",
    )
    p.polygon([(cx + 38, cy - 62), (cx + 51, cy - 79), (cx + 49, cy - 53)], fill="#FFD9B3")

    # 身体和肚皮
    p.ellipse(cx, cy - 3, 50, 60, fill=orange, outline=orange_dark, width=2.4)
    p.ellipse(cx, cy + 27, 31, 32, fill=cream)
    p.ellipse(cx - 25, cy + 16, 7.5, 4.5, fill=blush)
    p.ellipse(cx + 25, cy + 16, 7.5, 4.5, fill=blush)
    p.line([(cx - 44, cy - 4), (cx - 62, cy - 9)], fill=whisker, width=1.5)
    p.line([(cx - 44, cy + 4), (cx - 62, cy + 7)], fill=whisker, width=1.5)
    p.line([(cx + 44, cy - 4), (cx + 62, cy - 9)], fill=whisker, width=1.5)
    p.line([(cx + 44, cy + 4), (cx + 62, cy + 7)], fill=whisker, width=1.5)

    if kind == SceneKind.IDLE:
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((-25, -10), (-18, -15), (-11, -10))],
            fill=brown,
            width=2.3,
        )
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((11, -10), (18, -15), (25, -10))],
            fill=brown,
            width=2.3,
        )
        p.ellipse(cx, cy + 7, 2.4, 3, fill=brown)
        p.text(cx + 46, cy - 60, "z", size=17, weight="bold", fill="#8B5CF6")
        p.text(cx + 61, cy - 83, "z", size=22, weight="bold", fill="#7C5CE0")
        p.text(cx + 83, cy - 110, "Z", size=29, weight="bold", fill="#6D4FD0")
        return

    if kind == SceneKind.WAITING:
        _wide_eyes(p, cx, cy)
        p.ellipse(cx, cy + 8, 3, 4, fill="#7C2D12")
        drop = [
            (cx + 40, cy - 44),
            (cx + 44, cy - 36),
            (cx + 45, cy - 31),
            (cx + 42, cy - 28),
            (cx + 38, cy - 29),
            (cx + 35, cy - 34),
            (cx + 36, cy - 39),
        ]
        p.polygon(drop, fill="#7DD3FC", outline="#38BDF8", width=1.4)
        return

    if kind == SceneKind.WORKING:
        for offset in (-18, 18):
            p.ellipse(cx + offset, cy - 10, 4.6, 5.8, fill=brown)
            p.ellipse(cx + offset + 1.4, cy - 12, 1.4, 1.4, fill="#FFFFFF")
        p.ellipse(cx - 18, cy - 10, 10.2, 10.2, outline="#334155", width=2)
        p.ellipse(cx + 18, cy - 10, 10.2, 10.2, outline="#334155", width=2)
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((-7.8, -10), (0, -14), (7.8, -10))],
            fill="#334155",
            width=2,
        )
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((-4, 8), (0, 11), (4, 8))],
            fill="#7C2D12",
            width=2,
        )
        # 笔记本电脑
        p.rounded(cx - 40, cy + 12, cx + 40, cy + 56, 5, fill="#334155")
        p.rounded(cx - 33, cy + 18, cx + 33, cy + 50, 3, fill="#BAE6FD")
        typing = (0, 6, 12, 6)[phase]
        p.line([(cx - 24, cy + 28), (cx - 4 + typing, cy + 28)], fill="#0369A1", width=2)
        p.line([(cx - 24, cy + 35), (cx + 6 + typing, cy + 35)], fill="#0369A1", width=2)
        p.line([(cx - 24, cy + 42), (cx - 10 + typing // 2, cy + 42)], fill="#0369A1", width=2)
        p.rounded(cx - 48, cy + 54, cx + 48, cy + 64, 4, fill="#94A3B8")
        return

    if kind == SceneKind.DONE:
        for x0, x1, y0, y1 in [(-48, -42, -66, -74), (-30, -27, -84, -93), (56, 62, -80, -86)]:
            p.line([(cx + x0, cy + y0), (cx + x1, cy + y1)], fill="#F59E0B", width=2.2)
        p.ellipse(cx - 56, cy - 42, 3, 3, fill="#FB7185")
        p.ellipse(cx + 64, cy - 44, 2.5, 2.5, fill="#38BDF8")
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((-25, -10), (-18, -17), (-11, -10))],
            fill=brown,
            width=2.5,
        )
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((11, -10), (18, -17), (25, -10))],
            fill=brown,
            width=2.5,
        )
        p.line(
            [(cx + x, cy + y) for x, y in _sample_quad((-6, 5), (0, 12), (6, 5))],
            fill="#7C2D12",
            width=2.2,
        )
        p.ellipse(cx + 46, cy - 44, 18, 18, fill="#FFFFFF")
        p.ellipse(cx + 46, cy - 44, 15.5, 15.5, fill="#22C55E")
        p.line(
            [(cx + 39, cy - 44), (cx + 44, cy - 39), (cx + 54, cy - 50)],
            fill="#FFFFFF",
            width=3.2,
        )
        return

    # FAILED
    for sign in (-1, 1):
        ex = cx + sign * 18
        p.line([(ex - 5.5, cy - 15), (ex + 5.5, cy - 5)], fill=brown, width=2.5)
        p.line([(ex - 5.5, cy - 5), (ex + 5.5, cy - 15)], fill=brown, width=2.5)
    p.line(
        [(cx + x, cy + y) for x, y in _sample_quad((-6, 10), (0, 4), (6, 10))],
        fill="#7C2D12",
        width=2.2,
    )
    p.ellipse(cx + 46, cy - 44, 17, 17, fill="#FFFFFF")
    p.ellipse(cx + 46, cy - 44, 14.5, 14.5, fill="#EF4444")
    p.text(cx + 46, cy - 44, "!", size=17, weight="bold", fill="#FFFFFF", anchor="mm")


def _wide_eyes(p: _Painter, cx: int, cy: int) -> None:
    brown = "#3B2314"
    for offset in (-18, 18):
        p.ellipse(cx + offset, cy - 10, 6.5, 8.5, fill=brown)
        p.ellipse(cx + offset + 2.5, cy - 13, 2.2, 2.2, fill="#FFFFFF")
    p.line(
        [(cx + x, cy + y) for x, y in _sample_quad((-27, -24), (-18, -28), (-11, -24))],
        fill=brown,
        width=1.8,
    )
    p.line(
        [(cx + x, cy + y) for x, y in _sample_quad((11, -24), (18, -28), (26, -24))],
        fill=brown,
        width=1.8,
    )


def _draw_card(p: _Painter, scene: Scene) -> None:
    palette = p.palette
    kind = scene.kind
    working_titles = (
        scene.working_titles
        if kind == SceneKind.WORKING and 2 <= len(scene.working_titles) <= 3
        else ()
    )
    if kind == SceneKind.IDLE:
        if scene.recent_tasks:
            top = 136 - 16 * (len(scene.recent_tasks) - 1)
            p.text(214, top, "休息中", size=28, weight="bold", fill="#4C1D95")
            label = "最近结束" if any(task.result == "ended" for task in scene.recent_tasks) else "最近完成"
            p.text(214, top + 42, label, size=13, weight="bold", fill="#725B9A")
            font = _font_at(16, "bold")
            for index, task in enumerate(scene.recent_tasks):
                y = top + 73 + 32 * index
                p.rounded(214, y - 8, 230, y + 8, 4, fill="#16A34A")
                p.polyline([(218, y), (221, y + 3), (226, y - 3)], fill="#FFFFFF", width=2)
                title = fit_text(task.title, font, 218 * SCALE, 28)
                p.text(239, y, title, size=16, weight="bold", fill="#332B47")
            return
        p.text(196, 164, "休息中", size=28, weight="bold", fill="#4C1D95")
        for index, radius in enumerate((3.2, 2.4, 1.8)):
            p.ellipse(200 + index * 15, 207, radius, radius, fill=_mix("#E9E2FF", "#8B5CF6", 0.55 - index * 0.13))
        return

    if kind == SceneKind.WORKING:
        card_bottom = 236 if len(working_titles) == 2 else 252 if len(working_titles) == 3 else 222
        x0, y0, x1, y1 = 184, 84, 460, card_bottom
    elif kind == SceneKind.DONE:
        x0, y0, x1, y1 = 184, 72, 460, 246
    elif kind == SceneKind.WAITING:
        x0, y0, x1, y1 = 184, 68, 460, 254
    else:
        x0, y0, x1, y1 = 184, 68, 460, 254

    p.shadow(x0, y0, x1, y1, 20, dy=6, blur=6, alpha=30)
    p.rounded(x0, y0, x1, y1, 20, fill=palette.card_fill, outline=palette.card_border, width=1.5)

    left = x0 + 20
    right = x1 - 20
    header_y = y0 + 28
    p.ellipse(left + 4, header_y, 4.5, 4.5, fill=palette.accent)

    if kind == SceneKind.WORKING:
        p.text(left + 15, header_y, "工作中", size=13, weight="bold", fill=palette.accent_dark)
        for index, strength in enumerate((1.0, 0.55, 0.25)):
            dot = _mix(palette.card_fill, palette.accent, strength)
            p.ellipse(right - 27 + index * 12, header_y, 3, 3, fill=dot)
        if working_titles:
            size = 17 if len(working_titles) == 2 else 16
            step = 31 if len(working_titles) == 2 else 26
            row_font = _font_at(size, "bold")
            for index, value in enumerate(working_titles):
                row_y = y0 + 69 + index * step
                dot = _mix(palette.card_fill, palette.accent, (0.95, 0.65, 0.45)[index])
                p.ellipse(left + 4, row_y, 3.2, 3.2, fill=dot)
                title = fit_text(value, row_font, (right - left - 16) * SCALE, 28)
                p.text(left + 16, row_y, title, size=size, weight="bold", fill="#1F2937")
            bar_y = y1 - 22
            bar_color = _mix(palette.card_fill, palette.accent, 0.28)
            p.rounded(left, bar_y, left + 62, bar_y + 4, 2, fill=bar_color)
            p.rounded(left + 68, bar_y, left + 100, bar_y + 4, 2, fill=_mix(palette.card_fill, palette.accent, 0.16))
            return
        title_font = _font_at(20, "bold")
        title = fit_text(scene.title or "工作中", title_font, (right - left) * SCALE, 36)
        p.text(left, y0 + 80, title, size=20, weight="bold", fill="#1F2937")
        bar_color = _mix(palette.card_fill, palette.accent, 0.28)
        p.rounded(left, y0 + 109, left + 62, y0 + 113, 2, fill=bar_color)
        p.rounded(left + 68, y0 + 109, left + 100, y0 + 113, 2, fill=_mix(palette.card_fill, palette.accent, 0.16))
        return

    if kind == SceneKind.WAITING:
        p.text(left + 15, header_y, "审批待确认" if scene.approval_unconfirmed else "等你处理", size=13, weight="bold", fill=palette.accent_dark)
        p.ellipse(right - 25, header_y, 13, 13, fill="#FBBF24")
        p.text(right - 25, header_y, "!", size=15, weight="bold", fill="#78350F", anchor="mm")
        title = fit_text(scene.title, _font_at(20, "bold"), (right - left) * SCALE, 36)
        p.text(left, y0 + 78, title, size=20, weight="bold", fill="#1F2937")
        summary = fit_text(
            scene.summary or "需要你处理", _font_at(13.5, "regular"), (right - left) * SCALE, 44
        )
        p.text(left, y0 + 108, summary, size=13.5, fill="#475569")
        if scene.more_count > 0:
            label = f"还有 {scene.more_count} 个等待"
            pill_font = _font_at(12, "bold")
            pill_width = min(right - left, max(94, pill_font.getlength(label) / SCALE + 28))
            py = y0 + 128
            p.rounded(left, py, left + pill_width, py + 28, 14, fill=palette.pill_fill, outline=palette.pill_border, width=1)
            p.text(left + pill_width / 2, py + 14, label, size=12, weight="bold", fill=palette.accent_dark, anchor="mm")
        return

    if kind == SceneKind.DONE:
        completed = scene.result == "completed"
        header = "已完成" if completed else "已结束"
        p.text(left + 15, header_y, header, size=13, weight="bold", fill=palette.accent_dark)
        p.ellipse(right - 14, header_y, 9.5, 9.5, fill="#DCFCE7")
        p.line(
            [(right - 19, header_y), (right - 15.5, header_y + 3.5), (right - 8.5, header_y - 4)],
            fill=palette.accent_dark,
            width=2,
        )
        title = fit_text(scene.title, _font_at(20, "bold"), (right - left) * SCALE, 36)
        p.text(left, y0 + 78, title, size=20, weight="bold", fill="#1F2937")
        if scene.result in {"blocked", "max_tokens"}:
            note = "已阻塞" if scene.result == "blocked" else "达到长度上限"
            note_font = _font_at(12, "bold")
            pill_width = min(right - left, max(78, note_font.getlength(note) / SCALE + 28))
            py = y0 + 110
            p.rounded(left, py, left + pill_width, py + 26, 13, fill=palette.pill_fill, outline=palette.pill_border, width=1)
            p.text(left + pill_width / 2, py + 13, note, size=12, weight="bold", fill=palette.accent_dark, anchor="mm")
        return

    # FAILED
    p.text(left + 15, header_y, "出错了", size=13, weight="bold", fill=palette.accent_dark)
    wx = right - 24
    p.polygon(
        [(wx, header_y - 11), (wx + 15, header_y + 12), (wx - 15, header_y + 12)],
        fill="#FCA5A5",
    )
    p.text(wx, header_y + 4, "!", size=12, weight="bold", fill="#7F1D1D", anchor="mm")
    title = fit_text(scene.title, _font_at(20, "bold"), (right - left) * SCALE, 36)
    p.text(left, y0 + 80, title, size=20, weight="bold", fill="#1F2937")
    if scene.error_code and scene.summary and scene.error_code != scene.summary:
        detail = f"{scene.error_code} · {scene.summary}"
    else:
        detail = scene.error_code or scene.summary or "未知错误"
    detail = fit_text(detail, _font_at(13, "regular"), (right - left) * SCALE, 44)
    p.text(left, y0 + 111, detail, size=13, fill="#9F1239")


def animation_frame_count(scene: Scene, pet: PetAtlas | None = None) -> int:
    """当前场景每秒轮播的帧数；没有多帧素材时仍是完整的一帧。"""

    return pet.frame_count(scene.kind) if pet is not None else BUILTIN_ANIMATION_FRAMES


def pet_region(pet: PetAtlas | None = None) -> tuple[int, int, int, int]:
    """同场景动画时只需写入桌宠所在半开矩形 (left, top, right, bottom)。"""

    return _PET_REGION_PETDEX if pet is not None else _PET_REGION_BUILTIN


def render(
    scene: Scene,
    pet: PetAtlas | None = None,
    tick: int | None = 0,
    *,
    header: HeaderInfo | None = None,
    scale: int = 1,
) -> Image.Image:
    palette = _PALETTES[scene.kind]
    painter = _Painter(palette)
    accent = _rgb(palette.accent)
    painter.soft_circle(442, 62, 104, palette.accent, 22, 18)
    painter.soft_circle(20, 312, 84, palette.accent, 18, 18)
    _draw_top_bar(painter, scene, header)
    _draw_pet(painter, scene, pet, tick)
    _draw_card(painter, scene)
    background = _gradient(palette, scale)
    foreground = painter.layer.resize((SCREEN_WIDTH * scale, SCREEN_HEIGHT * scale), Image.Resampling.LANCZOS)
    background.alpha_composite(foreground)
    return background.convert("RGB")


def render_png(
    scene: Scene,
    path: str | Path,
    *,
    pet: PetAtlas | None = None,
    tick: int | None = 0,
    header: HeaderInfo | None = None,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    render(scene, pet, tick, header=header).save(path, "PNG")

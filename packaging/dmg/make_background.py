"""重新生成 DMG 安装窗口的暖色版画风底图（Pillow + numpy + macOS 字体与 tiffutil）。"""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 660, 440
S = 4  # 先放大绘制，再缩小，得到平滑边缘
SEED = 20261225

PAPER_LIGHT = (255, 246, 226)
PAPER_WARM = (244, 222, 190)
PAPER_DEEP = (242, 213, 176)
ESPRESSO = (57, 30, 17)
COCOA = (113, 63, 40)
RUST = (154, 61, 25)
ORANGE = (234, 127, 33)
SUN = (247, 190, 105)
SUNLIGHT = (249, 205, 135)
MINT_LIGHT = (216, 233, 225)
MINT = (188, 218, 208)
TEAL = (57, 117, 109)

SONGTI = "/System/Library/Fonts/Supplemental/Songti.ttc"
HIRAGINO = "/System/Library/Fonts/Hiragino Sans GB.ttc"
AVENIR = "/System/Library/Fonts/Avenir Next.ttc"


def sc(value: float) -> int:
    return int(round(value * S))


def blended(color: tuple[int, int, int], other: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(int(round(a + (b - a) * amount)) for a, b in zip(color, other))


def font(path: str, size: float, index: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, sc(size), index=index)


def star(draw: ImageDraw.ImageDraw, x: float, y: float, radius: float, color, waist: float = 0.28):
    """四角星，边缘是内凹的弧线。"""
    points = []
    for i in range(8):
        angle = -math.pi / 2 + i * math.pi / 4
        r = radius if i % 2 == 0 else radius * waist
        points.append((sc(x + r * math.cos(angle)), sc(y + r * math.sin(angle))))
    draw.polygon(points, fill=color)


def paw(canvas: Image.Image, cx: float, cy: float, size: float, color, rotate: float = -12):
    layer = Image.new("RGBA", (sc(size * 3), sc(size * 3)), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    m = size * 1.5
    # 掌垫
    d.ellipse((sc(m - size * .47), sc(m - size * .05), sc(m + size * .47), sc(m + size * .58)), fill=color)
    # 四个趾垫
    for dx, dy, rx, ry in [(-.55, -.34, .19, .25), (-.2, -.6, .2, .26), (.2, -.6, .2, .26), (.55, -.34, .19, .25)]:
        d.ellipse((sc(m + (dx - rx) * size), sc(m + (dy - ry) * size),
                   sc(m + (dx + rx) * size), sc(m + (dy + ry) * size)), fill=color)
    layer = layer.rotate(rotate, resample=Image.Resampling.BICUBIC, expand=False)
    canvas.alpha_composite(layer, (sc(cx - m), sc(cy - m)))


def tracked(draw: ImageDraw.ImageDraw, text: str, center_x: float, top: float, font_obj, fill, tracking: float,
            anchor_top: bool = True) -> float:
    """逐字绘制带字距的单行文字，返回总宽度（1x 像素）。"""
    widths = [font_obj.getlength(ch) for ch in text]
    total = sum(widths) + sc(tracking) * (len(text) - 1)
    x = sc(center_x) - total / 2
    # 统一按基线绘制：避免中英文、标点各自的墨迹顶边不同而上下跳动
    ascent_ink = -font_obj.getbbox(text, anchor="ls")[1] / S
    baseline = top + ascent_ink
    for ch, width in zip(text, widths):
        draw.text((x, sc(baseline)), ch, font=font_obj, fill=fill, anchor="ls")
        x += width + sc(tracking)
    return total / S


def build() -> Image.Image:
    # ---- 暖纸底色：顶部中央透亮，四周略深 ----
    yy, xx = np.mgrid[0:sc(H), 0:sc(W)].astype(np.float32)
    u = xx / sc(W)
    v = yy / sc(H)
    dist = np.sqrt(((u - .5) * 1.12) ** 2 + (v * .92 - .04) ** 2)
    t = np.clip(dist / .86, 0, 1) ** 1.25
    base = np.empty((sc(H), sc(W), 3), dtype=np.float32)
    for c in range(3):
        base[..., c] = PAPER_LIGHT[c] + (PAPER_DEEP[c] - PAPER_LIGHT[c]) * t
    # 中下部暖光，让太阳徽章像落在纸上的金晖
    glow = np.exp(-(((u - .30) / .38) ** 2 + ((v - .49) / .34) ** 2))
    for c, target in enumerate((255, 224, 174)):
        base[..., c] += (target - base[..., c]) * (glow * .20)
    image = Image.fromarray(np.uint8(np.clip(base, 0, 255)), "RGB").convert("RGBA")

    # ---- 背景的手工装饰：四角淡彩、散落的星点 ----
    deco = Image.new("RGBA", image.size, (0, 0, 0, 0))
    dd = ImageDraw.Draw(deco)
    # 左上角一轮被裁切的淡橘太阳
    for r, alpha in [(106, 26), (92, 22), (78, 20)]:
        dd.ellipse((sc(4 - r), sc(26 - r), sc(4 + r), sc(26 + r)), fill=(242, 174, 95, alpha))
    # 右下角淡薄荷圆，呼应右侧徽章
    for r, alpha in [(128, 22), (109, 22), (90, 24)]:
        dd.ellipse((sc(650 - r), sc(414 - r), sc(650 + r), sc(414 + r)), fill=(135, 188, 177, alpha))
    # 顶部淡色印刷弧线，围出一个松弛的“拱窗”
    for rr, a in [(236, 30), (222, 21)]:
        dd.arc((sc(W / 2 - rr), sc(50 - rr), sc(W / 2 + rr), sc(50 + rr)), 200, 340,
               fill=(219, 131, 70, a), width=sc(1.1))
    image.alpha_composite(deco)

    draw = ImageDraw.Draw(image)
    # 几颗小星点，像印刷时撒落的金箔
    for x, y, r, c in [(86, 102, 7.5, (223, 126, 49, 150)), (572, 102, 6.0, (77, 139, 129, 150)),
                       (120, 132, 2.2, (204, 108, 42, 130)), (559, 127, 1.8, (204, 108, 42, 130)),
                       (67, 322, 2.4, (223, 126, 49, 110)), (589, 335, 2.0, (77, 139, 129, 120))]:
        star(draw, x, y, r, c)

    # ---- 主图左侧：日出光芒 + 暖橘圆章 ----
    badge_y = 214
    left_x, right_x = 180, 480
    rays = Image.new("RGBA", image.size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(rays)
    for i in range(15):
        ang_deg = 198 + i * (144 / 14)
        ang = math.radians(ang_deg)
        tmid = math.sin((ang_deg - 198) / 144 * math.pi)
        inner = 78
        outer = 87 + 7 * tmid + (1.5 if i % 2 else 0)
        half = 2.4 if i % 2 else 2.0
        dx, dy = -math.sin(ang), math.cos(ang)  # 角度方向上的垂直向量
        p1 = (sc(left_x + inner * math.cos(ang) + half * dx), sc(badge_y + inner * math.sin(ang) + half * dy))
        p2 = (sc(left_x + inner * math.cos(ang) - half * dx), sc(badge_y + inner * math.sin(ang) - half * dy))
        tip = (sc(left_x + outer * math.cos(ang)), sc(badge_y + outer * math.sin(ang)))
        col = (233, 140, 57, 220) if i % 2 else (243, 170, 89, 230)
        rd.polygon([p1, tip, p2], fill=col)
        rd.ellipse((tip[0] - sc(1.7), tip[1] - sc(1.7), tip[0] + sc(1.7), tip[1] + sc(1.7)), fill=col)
    # 轻微动态模糊感：叠加一层淡色偏移，如套色印刷
    rays = rays.filter(ImageFilter.GaussianBlur(sc(.22)))
    image.alpha_composite(rays)
    draw = ImageDraw.Draw(image)

    # ---- 圆章柔影；分别绘制两个，避免共用阴影显得模板化 ----
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.ellipse((sc(left_x - 73), sc(badge_y - 70), sc(left_x + 73), sc(badge_y + 76)), fill=(120, 55, 20, 52))
    sd.ellipse((sc(right_x - 73), sc(badge_y - 70), sc(right_x + 73), sc(badge_y + 76)), fill=(50, 79, 75, 42))
    shadow = shadow.filter(ImageFilter.GaussianBlur(sc(8.5)))
    image.alpha_composite(shadow)
    draw = ImageDraw.Draw(image)

    # 左章：带渐变的暖杏色圆盘
    disc_r = 73
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).ellipse((sc(left_x - disc_r), sc(badge_y - disc_r), sc(left_x + disc_r), sc(badge_y + disc_r)), fill=255)
    grad = Image.new("RGB", image.size)
    gp = grad.load()
    # 用 numpy 生成斜向渐变
    yy2, xx2 = np.mgrid[0:sc(H), 0:sc(W)].astype(np.float32)
    gu = np.clip(((xx2 / sc(W)) * W - (left_x - 73)) / 146, 0, 1)
    gv = np.clip(((yy2 / sc(H)) * H - (badge_y - 73)) / 146, 0, 1)
    gt = np.clip(.55 * gv + .25 * gu, 0, 1)
    top_col, bot_col = (252, 213, 155), (243, 176, 96)
    arr = np.empty((sc(H), sc(W), 3), dtype=np.uint8)
    for c in range(3):
        arr[..., c] = np.uint8(top_col[c] + (bot_col[c] - top_col[c]) * gt)
    disc_img = Image.fromarray(arr, "RGB").convert("RGBA")
    disc_img.putalpha(mask)
    image.alpha_composite(disc_img)
    draw = ImageDraw.Draw(image)
    # 细套色环
    for pad, alpha, width in [(4.2, 90, 1.0), (-1.0, 110, 1.6)]:
        rr = disc_r - pad
        draw.ellipse((sc(left_x - rr), sc(badge_y - rr), sc(left_x + rr), sc(badge_y + rr)),
                     outline=(255, 242, 218, alpha), width=max(1, sc(width)))
    # 金色小星
    star(draw, left_x - 60, badge_y - 47, 5.0, (255, 239, 202, 230))
    star(draw, left_x + 63, badge_y + 43, 3.2, (255, 239, 202, 210))

    # 右章：扇贝/云边薄荷圆章
    rv = Image.new("RGBA", image.size, (0, 0, 0, 0))
    vd = ImageDraw.Draw(rv)
    lobes = 24
    for i in range(lobes):
        a = 2 * math.pi * i / lobes + .12
        cx, cy = right_x + 67.5 * math.cos(a), badge_y + 67.5 * math.sin(a)
        lr = 15.0 if i % 2 == 0 else 13.0
        vd.ellipse((sc(cx - lr), sc(cy - lr), sc(cx + lr), sc(cy + lr)), fill=MINT_LIGHT)
    vd.ellipse((sc(right_x - 76), sc(badge_y - 76), sc(right_x + 76), sc(badge_y + 76)), fill=MINT_LIGHT)
    image.alpha_composite(rv)
    draw = ImageDraw.Draw(image)
    # 主盘略深，形成柔软的纸雕层次
    draw.ellipse((sc(right_x - 68), sc(badge_y - 68), sc(right_x + 68), sc(badge_y + 68)), fill=(196, 223, 214, 235))
    draw.ellipse((sc(right_x - 65), sc(badge_y - 65), sc(right_x + 65), sc(badge_y + 65)),
                 outline=(235, 245, 239, 170), width=max(1, sc(1.1)))
    # 盘面手绘的弧线，像小窝的屋顶
    for rr, a0, a1, alpha in [(56, 202, 258, 75), (56, 282, 338, 75)]:
        draw.arc((sc(right_x - rr), sc(badge_y - rr), sc(right_x + rr), sc(badge_y + rr)), a0, a1,
                 fill=(255, 252, 241, alpha), width=sc(1.6))
    star(draw, right_x + 57, badge_y - 52, 5.2, (230, 131, 53, 230))
    star(draw, right_x - 62, badge_y + 48, 3.0, (84, 149, 139, 190))

    # ---- 中间：手绘感的套色箭头 ----
    arrow_layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ad = ImageDraw.Draw(arrow_layer)
    # 三次贝塞尔路径
    p0, p1, p2, p3 = (277, 223), (306, 202), (349, 223), (388, 211)
    pts = []
    for i in range(121):
        t = i / 120
        mt = 1 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    arrow_color = (190, 76, 30, 245)
    for i, (x, y) in enumerate(pts):
        t = i / 120
        width = 4.6 + 1.5 * math.sin(t * math.pi)
        r = width / 2
        ad.ellipse((sc(x - r), sc(y - r), sc(x + r), sc(y + r)), fill=arrow_color)
    # 箭头两翼，圆头
    tip = pts[-1]
    ang_main = math.atan2(pts[-1][1] - pts[-9][1], pts[-1][0] - pts[-9][0])
    for delta in (math.radians(151), math.radians(-151)):
        ang = ang_main + delta
        length = 13.5
        ex, ey = tip[0] + length * math.cos(ang), tip[1] + length * math.sin(ang)
        for j in range(31):
            tt = j / 30
            x, y = tip[0] + (ex - tip[0]) * tt, tip[1] + (ey - tip[1]) * tt
            r = 2.8 - .6 * tt
            ad.ellipse((sc(x - r), sc(y - r), sc(x + r), sc(y + r)), fill=arrow_color)
    # 箭头上方的小星与点，像拖动时的轻快轨迹
    for x, y, r, c in [(318, 190, 2.2, (213, 113, 43, 180)), (340, 184, 3.2, (224, 129, 50, 210)),
                       (362, 189, 1.7, (213, 113, 43, 160))]:
        ad.ellipse((sc(x - r), sc(y - r), sc(x + r), sc(y + r)), fill=c)
    image.alpha_composite(arrow_layer)
    draw = ImageDraw.Draw(image)

    # ---- 标题区 ----
    overline_font = font(AVENIR, 10.5, 5)
    text_w = tracked(draw, "TURING DESK PET  ·  MACOS INSTALLER", W / 2, 60, overline_font, RUST, 2.35)
    # 字前字后的细线和菱形
    for sign in (-1, 1):
        x0 = W / 2 + sign * (text_w / 2 + 15)
        x1 = W / 2 + sign * (text_w / 2 + 50)
        draw.line([(sc(x0), sc(66.2)), (sc(x1), sc(66.2))], fill=(190, 120, 77, 150), width=max(1, sc(1.0)))
        star(draw, x1 + sign * 7, 66.2, 2.3, (204, 108, 42, 200))

    title_font = font(SONGTI, 44, 0)
    title_w = tracked(draw, "把橘猫带回家", W / 2, 78, title_font, ESPRESSO, 2.2)

    # 标题下的手绘套色橘线（只在「橘猫」下面，像给重点画的小记号）
    char_w = 44 + 2.2
    total_w = char_w * 6 - 2.2
    start_x = W / 2 - total_w / 2
    ux0 = start_x + 2 * char_w - 2.5
    ux1 = ux0 + 2 * char_w - 6.8
    line_layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(line_layer)
    n = 90
    for i in range(n + 1):
        tt = i / n
        x = ux0 + (ux1 - ux0) * tt
        y = 127.4 + 1.15 * math.sin(tt * math.pi * 2.1) * (0.25 + 0.75 * math.sin(tt * math.pi)) - 1.0 * tt
        r = 0.7 + 1.7 * math.sin(tt * math.pi) ** .55
        col = (229, 126, 43, 228)
        ld.ellipse((sc(x - r), sc(y - r * .9), sc(x + r), sc(y + r * .9)), fill=col)
    image.alpha_composite(line_layer)

    # ---- 底部：掌印 + 一句安装提示 ----
    draw = ImageDraw.Draw(image)
    # 一条柔和的点线，把画面收住
    for x in range(104, 557, 7):
        if 314 <= x <= 346:  # 给掌印留个位置
            continue
        dot_r = 1.1 if x % 14 < 7 else .75
        draw.ellipse((sc(x - dot_r), sc(355 - dot_r), sc(x + dot_r), sc(355 + dot_r)), fill=(189, 114, 67, 108))
    paw(image, W / 2, 354, 10.5, (226, 123, 40, 235), rotate=-8)
    draw = ImageDraw.Draw(image)
    tag_font = font(HIRAGINO, 15.5, 2)
    tracked(draw, "拖进 Applications，就装好啦。", W / 2, 368, tag_font, ESPRESSO, .5)
    micro_font = font(AVENIR, 9.0, 5)
    tracked(draw, "TURING DESK PET  ·  A LITTLE HOME FOR YOUR MAC", W / 2, 399, micro_font, (143, 86, 57, 215), 1.8)

    # ---- 细腻的纸纹：低频的晕染 + 高频的印刷颗粒 ----
    rng = np.random.default_rng(SEED)
    # 先缩到 2x（1320×880）
    im2 = image.convert("RGB").resize((W * 2, H * 2), Image.Resampling.LANCZOS)
    a = np.asarray(im2, dtype=np.float32).copy()
    h2, w2 = H * 2, W * 2
    # 低频云斑纸纹
    coarse = rng.normal(0, 1, (h2 // 12 + 2, w2 // 12 + 2)).astype(np.float32)
    coarse_img = Image.fromarray(np.uint8(np.clip(coarse * 36 + 128, 0, 255))).resize((w2, h2), Image.Resampling.BICUBIC)
    coarse_arr = (np.asarray(coarse_img, dtype=np.float32) - 128) / 36
    a += coarse_arr[..., None] * 0.65
    # 高频细颗粒（微暖）
    fine = rng.normal(0, 1, (h2, w2)).astype(np.float32)
    a[..., 0] += fine * 2.25
    a[..., 1] += fine * 2.05
    a[..., 2] += fine * 1.75
    # 偶尔的纸纤维/墨点，很轻
    speck = rng.random((h2, w2))
    mask = speck > 0.9978
    a[mask, 0] -= 8
    a[mask, 1] -= 7
    a[mask, 2] -= 6
    out2 = Image.fromarray(np.uint8(np.clip(a, 0, 255)), "RGB")
    out1 = out2.resize((W, H), Image.Resampling.LANCZOS)
    return out1, out2


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
    out.mkdir(parents=True, exist_ok=True)
    one, two = build()
    background = out / "background.png"
    one.save(background, optimize=True)
    # Finder 从多页 TIFF 中按屏幕倍率选取 1x / 2x 底图；安装包只携带 TIFF。
    with tempfile.TemporaryDirectory(prefix="dmg-background-") as temporary:
        retina = Path(temporary) / "background@2x.png"
        two.save(retina, optimize=True)
        output = out / "background.tiff"
        output.unlink(missing_ok=True)
        subprocess.run(
            ["/usr/bin/tiffutil", "-cathidpicheck", str(background), str(retina), "-out", str(output)],
            check=True,
        )
    print("wrote", background, one.size, "and", out / "background.tiff", two.size)

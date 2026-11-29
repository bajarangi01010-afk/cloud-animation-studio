"""
cloud-animation-studio :: pipelines/artgen.py
=============================================
Deterministic PIL artwork generators. No SVG stick figures, no pasted
un-keyed character rectangles, no watermark badges: every layer is either a
full-bleed painted background or a soft-alpha glow element composited in
ffmpeg, so nothing can ever show a white box edge.
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def vertical_gradient(size: tuple[int, int], stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    """Multi-stop vertical gradient (stops are 0..1 positions, must be sorted)."""
    w, h = size
    base = Image.new("RGB", (1, h))
    px = base.load()
    for y in range(h):
        t = y / max(1, h - 1)
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            if p0 <= t <= p1:
                k = (t - p0) / max(1e-6, p1 - p0)
                px[0, y] = tuple(int(_lerp(c0[j], c1[j], k)) for j in range(3))
                break
        else:
            px[0, y] = stops[-1][1]
    return base.resize((w, h), Image.BILINEAR)


def radial_glow(size: int, color: tuple[int, int, int], power: float = 2.0) -> Image.Image:
    """Soft circular alpha glow (RGBA) for orbs / lights / bokeh."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = cy = size / 2
    steps = 96
    for i in range(steps, 0, -1):
        r = (i / steps) * (size / 2)
        a = int(255 * ((1 - i / steps) ** power))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*color, min(255, a)))
    return img.filter(ImageFilter.GaussianBlur(size / 40))


def add_vignette(img: Image.Image, strength: float = 0.55) -> Image.Image:
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([-w * 0.25, -h * 0.25, w * 1.25, h * 1.25], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) / 6))
    dark = Image.new("RGB", (w, h), (0, 0, 0))
    return Image.composite(img, Image.blend(img, dark, strength), mask)


def grain(img: Image.Image, amount: float = 6.0, seed: int = 7) -> Image.Image:
    rng = random.Random(seed)
    w, h = img.size
    noise = Image.new("L", (w // 2, h // 2))
    noise.putdata([128 + int(rng.gauss(0, amount)) for _ in range((w // 2) * (h // 2))])
    noise = noise.resize((w, h), Image.BILINEAR)
    return Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.05)


# --------------------------------------------------------------------------- #
# BREATHBODY : calming vertical orb room
# --------------------------------------------------------------------------- #
def breathbody_background(dst: str | Path, w: int = 1080, h: int = 1920, mood: str = "calm") -> Path:
    palettes = {
        "calm": [(0.0, (10, 26, 42)), (0.45, (16, 52, 74)), (0.75, (28, 86, 104)), (1.0, (8, 20, 34))],
        "dawn": [(0.0, (24, 18, 44)), (0.4, (66, 42, 78)), (0.75, (128, 86, 96)), (1.0, (18, 16, 34))],
        "forest": [(0.0, (8, 30, 26)), (0.5, (18, 64, 52)), (0.8, (46, 104, 76)), (1.0, (6, 22, 20))],
    }
    img = vertical_gradient((w, h), palettes.get(mood, palettes["calm"]))
    # distant soft light pool behind the orb
    glow = radial_glow(int(w * 1.4), (150, 220, 235), power=2.4)
    img.paste(glow, (int(w / 2 - glow.width / 2), int(h * 0.30 - glow.height / 2)), glow)

    # bokeh dust
    rng = random.Random(11)
    dust = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dust)
    for _ in range(120):
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.uniform(1.2, 5.5)
        a = int(rng.uniform(18, 72))
        dd.ellipse([x - r, y - r, x + r, y + r], fill=(226, 244, 255, a))
    dust = dust.filter(ImageFilter.GaussianBlur(1.2))
    img = Image.alpha_composite(img.convert("RGBA"), dust)

    # horizon haze
    haze = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    hd = ImageDraw.Draw(haze)
    hd.rectangle([0, int(h * 0.78), w, h], fill=(140, 200, 210, 26))
    img = Image.alpha_composite(img, haze.filter(ImageFilter.GaussianBlur(80)))

    img = add_vignette(img.convert("RGB"), 0.62)
    img = grain(img, 4.0)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, quality=95)
    return dst


def orb_sprite(dst: str | Path, size: int = 900, tint: tuple[int, int, int] = (168, 232, 255)) -> Path:
    """The breathing orb itself, on transparent RGBA (keyed by alpha, never a box)."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    r = size * 0.36
    c = size / 2
    d = ImageDraw.Draw(img)
    # outer halo
    for i in range(40, 0, -1):
        rr = r * (1 + i / 30)
        a = int(4 + 10 * (1 - i / 40))
        d.ellipse([c - rr, c - rr, c + rr, c + rr], fill=(*tint, a))
    img = img.filter(ImageFilter.GaussianBlur(size / 60))
    # body
    body = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    bd.ellipse([c - r, c - r, c + r, c + r], fill=(*tint, 205))
    body = body.filter(ImageFilter.GaussianBlur(size / 90))
    img = Image.alpha_composite(img, body)
    # inner core highlight
    core = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cd = ImageDraw.Draw(core)
    cr = r * 0.62
    cd.ellipse([c - cr, c - cr * 1.15, c + cr, c + cr * 0.55], fill=(255, 255, 255, 120))
    core = core.filter(ImageFilter.GaussianBlur(size / 45))
    img = Image.alpha_composite(img, core)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
    return dst


def ring_sprite(dst: str | Path, size: int = 1100, color: tuple[int, int, int] = (190, 240, 255)) -> Path:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2
    for width, alpha in ((size * 0.012, 120), (size * 0.03, 40)):
        rr = size * 0.40
        d.ellipse([c - rr, c - rr, c + rr, c + rr], outline=(*color, alpha), width=int(width))
    img = img.filter(ImageFilter.GaussianBlur(size / 90))
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
    return dst


# --------------------------------------------------------------------------- #
# GTA6 : Vice City neon vertical backdrop
# --------------------------------------------------------------------------- #
def _palm(draw: ImageDraw.ImageDraw, x: float, y: float, scale: float, color: tuple[int, int, int, int]) -> None:
    trunk_w = max(2, scale * 0.035)
    bend = scale * 0.10
    pts = [(x, y)]
    for i in range(1, 9):
        t = i / 8
        pts.append((x + math.sin(t * 1.2) * bend, y - scale * t))
    draw.line(pts, fill=color, width=int(trunk_w), joint="curve")
    top = pts[-1]
    for k in range(7):
        ang = math.radians(-90 + (k - 3) * 34)
        length = scale * (0.42 + 0.08 * math.sin(k))
        ex = top[0] + math.cos(ang) * length
        ey = top[1] + math.sin(ang) * length * 0.85
        mx = top[0] + math.cos(ang) * length * 0.55
        my = top[1] + math.sin(ang) * length * 0.45 - scale * 0.06
        draw.line([top, (mx, my), (ex, ey)], fill=color, width=max(2, int(scale * 0.022)), joint="curve")


def vice_city_background(dst: str | Path, w: int = 1080, h: int = 1920, variant: int = 0) -> Path:
    skies = [
        [(0.0, (10, 6, 34)), (0.30, (58, 22, 78)), (0.52, (128, 40, 96)), (0.66, (232, 96, 96)), (0.74, (250, 152, 96))],
        [(0.0, (6, 8, 30)), (0.34, (18, 30, 74)), (0.58, (60, 34, 108)), (0.70, (176, 64, 122)), (0.76, (240, 120, 110))],
        [(0.0, (8, 16, 34)), (0.36, (14, 54, 78)), (0.60, (36, 104, 118)), (0.72, (120, 180, 170)), (0.78, (236, 196, 150))],
    ]
    horizon = int(h * 0.62)
    sky = vertical_gradient((w, horizon), skies[variant % len(skies)])
    img = Image.new("RGB", (w, h), (6, 4, 20))
    img.paste(sky, (0, 0))

    draw = ImageDraw.Draw(img, "RGBA")

    # striped sun
    sun_r = w * 0.20
    sx, sy = w * 0.52, horizon - sun_r * 0.35
    sun = Image.new("RGBA", (int(sun_r * 2.4), int(sun_r * 2.4)), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sun)
    sc = sun.size[0] / 2
    for i in range(70, 0, -1):
        rr = sun_r * (i / 70)
        t = i / 70
        col = (int(_lerp(255, 255, t)), int(_lerp(214, 96, t)), int(_lerp(120, 150, t)), 255)
        sd.ellipse([sc - rr, sc - rr, sc + rr, sc + rr], fill=col)
    # horizontal scan slits across the lower half (classic synthwave sun)
    for i in range(9):
        y = sc + sun_r * (0.12 + i * 0.10)
        sd.rectangle([0, y, sun.size[0], y + max(2, sun_r * 0.035)], fill=(0, 0, 0, 0))
    sun = sun.filter(ImageFilter.GaussianBlur(1.2))
    img.paste(sun, (int(sx - sun.size[0] / 2), int(sy - sun.size[1] / 2)), sun)

    # far skyline
    rng = random.Random(31 + variant)
    x = -20
    while x < w + 20:
        bw = rng.randint(int(w * 0.03), int(w * 0.085))
        bh = rng.randint(int(h * 0.03), int(h * 0.11))
        top = horizon - bh
        draw.rectangle([x, top, x + bw, horizon], fill=(18, 8, 40, 255))
        for wy in range(top + 6, horizon - 4, 12):
            for wx in range(x + 4, x + bw - 4, 10):
                if rng.random() < 0.22:
                    draw.rectangle([wx, wy, wx + 3, wy + 5], fill=(255, 196, 120, 120))
        x += bw + rng.randint(2, 8)

    # palms foreground silhouette
    _palm(draw, w * 0.10, horizon + h * 0.02, h * 0.30, (10, 4, 22, 255))
    _palm(draw, w * 0.90, horizon + h * 0.03, h * 0.36, (10, 4, 22, 255))
    _palm(draw, w * 0.74, horizon + h * 0.015, h * 0.22, (14, 6, 28, 220))

    # ground: dark water + neon grid horizon glow
    ground = vertical_gradient((w, h - horizon), [(0.0, (30, 8, 44)), (0.25, (12, 4, 26)), (1.0, (4, 2, 12))])
    img.paste(ground, (0, horizon))
    draw = ImageDraw.Draw(img, "RGBA")
    for gy in range(horizon, h, 40):
        alpha = int(140 * (1 - (gy - horizon) / (h - horizon)) + 25)
        draw.line([(0, gy), (w, gy)], fill=(255, 60, 200, alpha), width=2)
    for gx in range(-w, w * 2, 90):
        draw.line([(w / 2, horizon), (gx, h)], fill=(80, 220, 255, 55), width=2)
    draw.line([(0, horizon), (w, horizon)], fill=(255, 90, 210, 210), width=4)

    img = add_vignette(img, 0.45)
    img = grain(img, 5.0, seed=3 + variant)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, quality=95)
    return dst


def neon_grid_overlay(dst: str | Path, w: int = 1080, h: int = 700, color: tuple[int, int, int] = (255, 62, 210)) -> Path:
    """Scrolling perspective grid layer (transparent) for HUD motion."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(h):
        alpha = int(120 * (y / h) ** 1.6)
        d.line([(0, y), (w, y)], fill=(*color, alpha), width=1)
    for x in range(-w, w * 2, 70):
        d.line([(w / 2, 0), (x, h)], fill=(*color, 90), width=2)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
    return dst


# --------------------------------------------------------------------------- #
# HINDI KAHANI : full-bleed painted 2D village scenes
# --------------------------------------------------------------------------- #
_SCENE_MOODS = {
    "dawn": [(0.0, (38, 30, 68)), (0.32, (108, 72, 96)), (0.55, (214, 140, 108)), (0.72, (246, 196, 138))],
    "day": [(0.0, (56, 118, 176)), (0.40, (116, 176, 206)), (0.68, (198, 220, 208)), (0.80, (232, 226, 186))],
    "dusk": [(0.0, (28, 24, 60)), (0.34, (92, 52, 86)), (0.58, (196, 98, 84)), (0.74, (238, 156, 106))],
    "storm": [(0.0, (16, 20, 38)), (0.36, (38, 44, 72)), (0.62, (62, 70, 96)), (0.78, (96, 104, 118))],
    "night": [(0.0, (6, 8, 24)), (0.40, (14, 20, 48)), (0.70, (26, 34, 66)), (0.85, (40, 44, 70))],
    "warm": [(0.0, (46, 26, 44)), (0.38, (128, 66, 62)), (0.62, (206, 130, 84)), (0.80, (240, 190, 130))],
}


def hindi_scene(
    dst: str | Path,
    mood: str = "day",
    w: int = 1920,
    h: int = 1080,
    variant: int = 0,
    rain: bool = False,
    lamps: bool = False,
) -> Path:
    """Layered Indian village / street scene, painted in one image so no cut-out edges exist."""
    stops = _SCENE_MOODS.get(mood, _SCENE_MOODS["day"])
    horizon = int(h * 0.62)
    img = vertical_gradient((w, h), stops)
    draw = ImageDraw.Draw(img, "RGBA")
    rng = random.Random(101 + variant)

    # sun / moon glow
    if mood in ("night", "storm"):
        gx, gy, gr = w * 0.78, h * 0.20, w * 0.07
        glow = radial_glow(int(gr * 3), (210, 225, 255), 2.2)
        img.paste(glow, (int(gx - glow.width / 2), int(gy - glow.height / 2)), glow)
        draw.ellipse([gx - gr, gy - gr, gx + gr, gy + gr], fill=(236, 240, 255, 235))
    else:
        gx, gy, gr = w * 0.72, h * 0.24, w * 0.055
        glow = radial_glow(int(gr * 4), (255, 236, 196), 2.0)
        img.paste(glow, (int(gx - glow.width / 2), int(gy - glow.height / 2)), glow)
        draw.ellipse([gx - gr, gy - gr, gx + gr, gy + gr], fill=(255, 250, 226, 245))

    # clouds / monsoon thunderheads
    cloud_col = (240, 244, 250, 60) if mood not in ("storm", "night") else (70, 76, 96, 150)
    for _ in range(7):
        cx = rng.uniform(0, w)
        cy = rng.uniform(h * 0.06, h * 0.36)
        cw = rng.uniform(w * 0.14, w * 0.32)
        for k in range(6):
            ox = cx + rng.uniform(-cw * 0.4, cw * 0.4)
            oy = cy + rng.uniform(-cw * 0.06, cw * 0.10)
            rr = cw * rng.uniform(0.16, 0.30)
            draw.ellipse([ox - rr, oy - rr, ox + rr * 1.25, oy + rr], fill=cloud_col)

    # far hills
    hill_col = (58, 92, 84, 255) if mood in ("day", "dawn") else (34, 46, 54, 255)
    for layer, (amp, freq, col) in enumerate(
        [(h * 0.10, 1.6, hill_col), (h * 0.06, 2.7, tuple(min(255, c + 18) for c in hill_col[:3]) + (255,))]
    ):
        pts = [(0, horizon)]
        for x in range(0, w + 40, 40):
            y = horizon - amp * (0.55 + 0.45 * math.sin(x / w * math.pi * freq + layer * 2.1))
            pts.append((x, y))
        pts += [(w, horizon), (0, horizon)]
        draw.polygon(pts, fill=col)

    # ground
    ground = vertical_gradient((w, h - horizon), [(0.0, (96, 82, 56)), (0.5, (72, 62, 44)), (1.0, (38, 32, 24))])
    if mood in ("night", "storm"):
        ground = vertical_gradient((w, h - horizon), [(0.0, (34, 36, 48)), (0.6, (24, 26, 34)), (1.0, (12, 13, 18))])
    img.paste(ground, (0, horizon))
    draw = ImageDraw.Draw(img, "RGBA")

    # path / street
    px0, px1 = w * (0.38 + 0.05 * variant), w * (0.56 + 0.04 * variant)
    draw.polygon([(px0, horizon), (px1, horizon), (w * 1.06, h), (-w * 0.06, h)],
                 fill=(126, 108, 78, 235) if mood not in ("night", "storm") else (56, 54, 58, 235))

    # huts: mud walls, thatch, warm window light
    def hut(x: float, y: float, scale: float) -> None:
        bw, bh = scale * 1.0, scale * 0.62
        wall = (150, 118, 82, 255) if mood not in ("night", "storm") else (74, 62, 52, 255)
        draw.rectangle([x, y - bh, x + bw, y], fill=wall)
        draw.polygon([(x - bw * 0.12, y - bh), (x + bw / 2, y - bh - scale * 0.52), (x + bw * 1.12, y - bh)],
                     fill=(104, 76, 54, 255) if mood not in ("night", "storm") else (48, 40, 36, 255))
        door_w = bw * 0.26
        draw.rectangle([x + bw * 0.5 - door_w / 2, y - bh * 0.72, x + bw * 0.5 + door_w / 2, y], fill=(46, 32, 22, 235))
        if lamps or mood in ("night", "dusk", "storm", "warm"):
            wg = radial_glow(int(bw * 0.55), (255, 186, 96), 1.8)
            img.paste(wg, (int(x + bw * 0.12 - wg.width / 2), int(y - bh * 0.62 - wg.height / 2)), wg)
            draw.rectangle([x + bw * 0.12, y - bh * 0.66, x + bw * 0.30, y - bh * 0.40], fill=(255, 206, 128, 240))

    for i in range(4):
        hx = w * (0.02 + i * 0.24) + rng.uniform(-30, 30)
        hut(hx, horizon + h * 0.020, w * (0.105 + 0.02 * ((i + variant) % 3)))

    # trees / neem canopy
    for _ in range(5):
        tx = rng.uniform(w * 0.02, w * 0.98)
        ty = horizon + rng.uniform(0, h * 0.03)
        th = rng.uniform(h * 0.16, h * 0.26)
        draw.line([(tx, ty), (tx + rng.uniform(-14, 14), ty - th)], fill=(52, 38, 26, 255), width=10)
        for k in range(7):
            ox = tx + rng.uniform(-th * 0.42, th * 0.42)
            oy = ty - th + rng.uniform(-th * 0.22, th * 0.16)
            rr = th * rng.uniform(0.16, 0.26)
            draw.ellipse([ox - rr, oy - rr, ox + rr, oy + rr],
                         fill=(28, 66, 44, 250) if mood not in ("night", "storm") else (22, 40, 34, 250))

    # rain streaks baked into the plate (still looks natural, moves via pan)
    if rain:
        for _ in range(1400):
            rx, ry = rng.uniform(0, w), rng.uniform(0, h)
            ln = rng.uniform(18, 46)
            draw.line([(rx, ry), (rx - ln * 0.22, ry + ln)], fill=(200, 216, 232, rng.randint(35, 95)), width=2)

    # warm light bloom on wet ground
    if rain or lamps:
        bloom = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bloom)
        for i in range(3):
            bx = w * (0.30 + 0.22 * i)
            ell_w, ell_h = w * 0.16, h * 0.05
            bd.ellipse([bx - ell_w, horizon + h * 0.02 - ell_h, bx + ell_w, horizon + h * 0.02 + ell_h],
                       fill=(255, 180, 90, 42))
        img = Image.alpha_composite(img.convert("RGBA"), bloom.filter(ImageFilter.GaussianBlur(40)))

    img = add_vignette(img.convert("RGB"), 0.42)
    img = grain(img, 7.0, seed=17 + variant)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, quality=94)
    return dst


def character_silhouette(dst: str | Path, h: int = 700, pose: str = "stand", tint: tuple[int, int, int] = (26, 22, 20)) -> Path:
    """
    Soft alpha character figure used as a mid-ground layer. Deliberately painted
    with blurred edges and no rectangle backdrop, so it composites invisibly.
    """
    w = int(h * 0.55)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = w / 2
    head_r = h * 0.075
    d.ellipse([cx - head_r, h * 0.10, cx + head_r, h * 0.10 + head_r * 2], fill=(*tint, 255))
    # torso
    d.polygon([(cx - h * 0.085, h * 0.30), (cx + h * 0.085, h * 0.30),
               (cx + h * 0.075, h * 0.62), (cx - h * 0.075, h * 0.62)], fill=(*tint, 255))
    if pose == "arms_out":
        d.line([(cx - h * 0.075, h * 0.36), (cx - h * 0.20, h * 0.30)], fill=(*tint, 255), width=int(h * 0.030))
        d.line([(cx + h * 0.075, h * 0.36), (cx + h * 0.20, h * 0.30)], fill=(*tint, 255), width=int(h * 0.030))
    else:
        d.line([(cx - h * 0.070, h * 0.36), (cx - h * 0.085, h * 0.60)], fill=(*tint, 255), width=int(h * 0.030))
        d.line([(cx + h * 0.070, h * 0.36), (cx + h * 0.085, h * 0.60)], fill=(*tint, 255), width=int(h * 0.030))
    # dhoti / legs
    d.polygon([(cx - h * 0.080, h * 0.62), (cx + h * 0.080, h * 0.62),
               (cx + h * 0.055, h * 0.98), (cx - h * 0.055, h * 0.98)], fill=(*tint, 255))
    img = img.filter(ImageFilter.GaussianBlur(h * 0.006))
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
    return dst

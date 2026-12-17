"""App Store posters: real app screenshots framed as bold sports posters (stadium lights, turf, huge italic type).

    python posters.py RAW_DIR OUT_DIR FONT_DIR

RAW_DIR holds the Maestro captures (raw-home.png, raw-my-team.png, raw-league.png, raw-gm.png).
OUT_DIR gets 01-dynasty.png and 02-front-office.png at 1320 x 2868 (iPhone 6.9").
FONT_DIR holds Oswald.ttf and Inter.ttf (variable fonts from Google Fonts).
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1320, 2868

THEMES = {
    "green": {"top": (16, 62, 40), "bottom": (3, 14, 9), "glow": (246, 231, 182), "accent": (233, 196, 106)},
    "gold": {"top": (96, 72, 22), "bottom": (16, 11, 2), "glow": (255, 241, 194), "accent": (245, 214, 140)},
}


def font(path: Path, size: int, weight: str) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(path), size)
    try:
        f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


def background(theme: dict) -> Image.Image:
    img = Image.new("RGB", (W, H))
    px = ImageDraw.Draw(img)
    for y in range(H):  # vertical gradient
        t = min(1, y / (H * 0.78))
        px.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(theme["top"], theme["bottom"])))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    for cx in (-80, W + 80):  # stadium light banks in the top corners
        g.ellipse([cx - 700, -560, cx + 700, 520], fill=theme["glow"] + (120,))
    # light beams sweeping down from each bank
    g.polygon([(0, 0), (260, 0), (W * 0.75, H * 0.62), (W * 0.45, H * 0.62)], fill=theme["glow"] + (26,))
    g.polygon([(W, 0), (W - 260, 0), (W * 0.25, H * 0.62), (W * 0.55, H * 0.62)], fill=theme["glow"] + (18,))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    img.paste(glow, (0, 0), glow)
    # turf: yard lines receding toward the horizon
    turf = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    t = ImageDraw.Draw(turf)
    horizon = int(H * 0.66)
    for i in range(1, 16):
        y = horizon + int((H - horizon) * (i / 15) ** 1.8)
        t.line([(0, y), (W, y)], fill=(255, 255, 255, 18 + i * 2), width=3 + i // 4)
    for i in range(-6, 7):  # sidelines converging
        t.line([(W / 2 + i * 40, horizon), (W / 2 + i * 420, H)], fill=(255, 255, 255, 10), width=2)
    img.paste(turf, (0, 0), turf)
    # speed streaks behind the type
    s = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(s)
    for k, a in ((0, 200), (34, 120), (68, 60)):
        sd.line([(-100, 1180 + k), (W * 0.85, 760 + k)], fill=theme["accent"] + (a,), width=8)
    s = s.filter(ImageFilter.GaussianBlur(1.5))
    img.paste(s, (0, 0), s)
    return img


def italic_text(lines: list[tuple[str, tuple]], fnt: ImageFont.FreeTypeFont, x: int, y: int, base: Image.Image, gap: int = -10) -> int:
    """Draws stacked headline lines slanted like a sports poster; returns the y under the last line."""
    asc, desc = fnt.getmetrics()
    lh = asc + desc + gap
    layer = Image.new("RGBA", (W + 400, lh * len(lines) + 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i, (text, color) in enumerate(lines):
        d.text((14, i * lh + 12), text, font=fnt, fill=(0, 0, 0, 140))  # drop shadow
        d.text((0, i * lh), text, font=fnt, fill=color + (255,))
    shear = 0.2
    layer = layer.transform(layer.size, Image.AFFINE, (1, shear, -shear * layer.size[1], 0, 1, 0), Image.BICUBIC)
    base.paste(layer, (x, y), layer)
    return y + lh * len(lines)


def phone(shot: Image.Image, width: int, accent: tuple) -> Image.Image:
    """The screenshot with rounded corners inside a thin dark bezel and a soft accent glow."""
    shot = shot.convert("RGB").resize((width, int(width * shot.height / shot.width)), Image.LANCZOS)
    r = int(width * 0.12)
    bez = int(width * 0.028)
    w, h = shot.width + bez * 2, shot.height + bez * 2
    pad = 140
    out = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    glow = Image.new("RGBA", out.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).rounded_rectangle([pad, pad, pad + w, pad + h], r + bez, fill=accent + (90,))
    out.alpha_composite(glow.filter(ImageFilter.GaussianBlur(50)))
    shadow = Image.new("RGBA", out.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([pad, pad + 40, pad + w, pad + h + 40], r + bez, fill=(0, 0, 0, 200))
    out.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(40)))
    ImageDraw.Draw(out).rounded_rectangle([pad, pad, pad + w, pad + h], r + bez, fill=(20, 26, 23, 255), outline=(255, 255, 255, 40), width=3)
    mask = Image.new("L", shot.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, shot.width, shot.height], r, fill=255)
    out.paste(shot, (pad + bez, pad + bez), mask)
    return out


def place(base: Image.Image, ph: Image.Image, angle: float, cx: int, top: int) -> None:
    ph = ph.rotate(angle, resample=Image.BICUBIC, expand=True)
    base.paste(ph, (cx - ph.width // 2, top), ph)


def poster(theme_name: str, kicker: str, white: str, accent_word: str, fonts: Path) -> tuple[Image.Image, dict]:
    theme = THEMES[theme_name]
    img = background(theme).convert("RGBA")
    d = ImageDraw.Draw(img)
    kick = font(fonts / "Inter.ttf", 44, "SemiBold")
    d.text((104, 200), "  ".join(kicker.upper()), font=kick, fill=theme["accent"])
    size = 260
    while True:  # shrink until the longest line fits, leaving room for the slant
        head = font(fonts / "Oswald.ttf", size, "Bold")
        widest = max(d.textlength(t.upper(), font=head) for t in (white, accent_word))
        if widest <= W - 260 or size <= 120:
            break
        size -= 8
    italic_text([(white.upper(), (255, 255, 255)), (accent_word.upper(), theme["accent"])], head, 70, 270, img, gap=-int(size * 0.32))
    return img, theme


def main() -> int:
    raw, out, fonts = (Path(a) for a in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    shots = {p.stem: Image.open(p) for p in raw.glob("raw-*.png")}

    # 1: brand opener, three real screens fanned out
    img, theme = poster("green", "Legacy Dynasty", "Build a", "dynasty", fonts)
    side = 600
    place(img, phone(shots["raw-my-team"], side, theme["accent"]), 10, 300, 1000)
    place(img, phone(shots["raw-league"], side, theme["accent"]), -10, W - 300, 1000)
    place(img, phone(shots["raw-home"], 700, theme["accent"]), 0, W // 2, 820)
    img.convert("RGB").save(out / "01-dynasty.png")

    # 2: the GM answering a real question
    img, theme = poster("gold", "Front office AI", "Run the", "front office", fonts)
    place(img, phone(shots["raw-gm"], 820, theme["accent"]), -6, W // 2 + 120, 860)
    img.convert("RGB").save(out / "02-front-office.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

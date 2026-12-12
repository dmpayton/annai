"""RGBA overlay sprites (cursor, highlight ring, click ripple) for compositing."""

from functools import cache

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter

RING_PAD = 6
RING_RADIUS = 10
RING_BORDER = 4
RING_HALO = 4
RING_GLOW = 12
RING_MARGIN = RING_PAD + RING_HALO + RING_GLOW
RIPPLE_FRAMES = 4

_SS = 4  # supersampling factor for the cursor


def parse_color(value: str | None, default: str = "#2563eb") -> tuple[int, int, int]:
    try:
        r, g, b = ImageColor.getrgb(value)[:3]  # type: ignore[arg-type]
        return (r, g, b)
    except Exception:
        r, g, b = ImageColor.getrgb(default)[:3]
        return (r, g, b)


_CURSOR_POINTS = [(0, 0), (0, 22), (5, 17), (9, 26), (13, 24), (9, 16), (16, 16)]
_CURSOR_PAD = 3
CURSOR_HOTSPOT: tuple[int, int] = (_CURSOR_PAD, _CURSOR_PAD)


@cache
def cursor_sprite() -> np.ndarray:
    w, h = 22, 32
    pts = [((x + _CURSOR_PAD) * _SS, (y + _CURSOR_PAD) * _SS) for x, y in _CURSOR_POINTS]
    size = (w * _SS, h * _SS)
    shadow = Image.new("L", size, 0)
    ImageDraw.Draw(shadow).polygon([(x + _SS, y + _SS) for x, y in pts], fill=110)
    shadow = shadow.filter(ImageFilter.GaussianBlur(_SS))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.paste((0, 0, 0, 255), mask=shadow)
    outline = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(outline).polygon(pts, fill=(17, 24, 39, 255), outline=(17, 24, 39, 255), width=2 * _SS)
    img = Image.alpha_composite(img, outline)
    inner = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(inner).polygon(pts, fill=(255, 255, 255, 255))
    inner_mask = Image.new("L", size, 0)
    ImageDraw.Draw(inner_mask).polygon(pts, fill=255)
    inner_mask = inner_mask.filter(ImageFilter.MinFilter(2 * _SS + 1))
    img.paste(inner, mask=inner_mask)
    img = img.resize((w, h), Image.LANCZOS)
    return np.asarray(img, dtype=np.uint8).copy()


def _rrect_layer(size, box, radius, width, rgba):
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, outline=rgba, width=width)
    return layer


@cache
def ring_sprite(w: int, h: int, accent: tuple[int, int, int]) -> np.ndarray:
    size = (w + 2 * RING_MARGIN, h + 2 * RING_MARGIN)
    x0 = y0 = RING_MARGIN - RING_PAD
    x1, y1 = x0 + w + 2 * RING_PAD - 1, y0 + h + 2 * RING_PAD - 1
    r = RING_RADIUS
    # Outer edge of the accent border is at x0..x1; halo sits outside it.
    glow = _rrect_layer(
        size, (x0 - RING_HALO, y0 - RING_HALO, x1 + RING_HALO, y1 + RING_HALO),
        r + RING_HALO, RING_BORDER + RING_HALO, (*accent, 140),
    ).filter(ImageFilter.GaussianBlur(RING_GLOW / 2.5))
    halo = _rrect_layer(
        size, (x0 - RING_HALO, y0 - RING_HALO, x1 + RING_HALO, y1 + RING_HALO),
        r + RING_HALO, RING_HALO, (255, 255, 255, int(255 * 0.55)),
    )
    border = _rrect_layer(size, (x0, y0, x1, y1), r, RING_BORDER, (*accent, 255))
    img = Image.alpha_composite(Image.alpha_composite(glow, halo), border)
    arr = np.asarray(img, dtype=np.uint8).copy()
    # Keep the interior fully transparent (glow bleeds inward otherwise).
    arr[y0 + RING_BORDER : y1 - RING_BORDER + 1, x0 + RING_BORDER : x1 - RING_BORDER + 1, 3] = 0
    return arr


@cache
def ripple_sprites(accent: tuple[int, int, int]) -> list[np.ndarray]:
    r_max = 28
    side = 2 * (r_max + 4) + 1
    c = side // 2
    frames = []
    for i in range(RIPPLE_FRAMES):
        t = i / (RIPPLE_FRAMES - 1)
        radius = 8 + (28 - 8) * t
        alpha = 0.9 + (0.2 - 0.9) * t
        img = Image.new("RGBA", (side * _SS, side * _SS), (0, 0, 0, 0))
        rr = radius * _SS
        ImageDraw.Draw(img).ellipse(
            (c * _SS - rr, c * _SS - rr, c * _SS + rr, c * _SS + rr),
            outline=(*accent, int(255 * alpha)), width=3 * _SS,
        )
        img = img.resize((side, side), Image.LANCZOS)
        frames.append(np.asarray(img, dtype=np.uint8).copy())
    return frames

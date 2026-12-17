"""RGBA overlay sprites (cursor, highlight ring, click ripple) for compositing."""

import math
import re
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter

RING_PAD = 6
RING_RADIUS = 10
RING_BORDER = 4
RING_HALO = 4
RING_GLOW = 12


def ring_margin(pad: int = RING_PAD, scale: float = 1.0) -> int:
    """The ring sprite's margin around the element: padding, halo and glow, times ``scale``."""
    return round(pad * scale) + round(RING_HALO * scale) + round(RING_GLOW * scale)


RING_MARGIN = ring_margin()
RIPPLE_FRAMES = 4
RIPPLE_R0, RIPPLE_R1 = 8, 28
RIPPLE_A0, RIPPLE_A1 = 0.9, 0.2
RIPPLE_WIDTH = 3
TAP_RADIUS = 16  # the touch marker's disc, px at size 1 and scale 1
_TAP_RADIUS_K = (1.0, 0.85, 0.85, 0.85)  # pressed on frame 2
_TAP_ALPHA = (0.85, 0.85, 0.55, 0.25)  # then faded

_SS = 4  # supersampling factor for the cursor
DEFAULT_ACCENT = "#2563eb"  # also annai.render's default (it imports it from here)


def parse_color(value: str | None, default: str = DEFAULT_ACCENT) -> tuple[int, int, int]:
    try:
        r, g, b = ImageColor.getrgb(value)[:3]  # type: ignore[arg-type]
        return (r, g, b)
    except Exception:
        r, g, b = ImageColor.getrgb(default)[:3]
        return (r, g, b)


_CURSOR_POINTS = [(0, 0), (0, 22), (5, 17), (9, 26), (13, 24), (9, 16), (16, 16)]
_CURSOR_PAD = 3
CURSOR_HOTSPOT: tuple[int, int] = (_CURSOR_PAD, _CURSOR_PAD)
_INK = (17, 24, 39, 255)
_ARROW_SIZE = (22, 32)
_DOT_SIZE = 24  # side of the dot's canvas at size 1: a radius-10 disc plus its outline margin
_DOT_RADIUS = 10
_DOT_FILL = (17, 24, 39, 140)
# The pointing hand: the outline of Hackneyed's ``pointer`` cursor (MIT; see
# annai/assets/cursors/LICENSE), drawn like the arrow. _HAND_UNIT is px per SVG unit at size 1:
# it makes the hand about as tall as the arrow.
_HAND_SVG = Path(__file__).parent / "assets" / "cursors" / "pointer.svg"
_HAND_PATH_ID = "rect1151"  # the white, outlined shape (its twin, "path1", is the flat shadow)
_HAND_UNIT = 1.6
_HAND_PAD = _CURSOR_PAD


def _svg_path_points(d: str, steps: int = 12) -> list[tuple[float, float]]:
    """The points of a single closed SVG path made of M/L/H/V/C/Z commands (absolute or
    relative), its cubic curves flattened into ``steps`` segments each."""
    tokens = re.findall(r"[MmLlHhVvCcZz]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    pts: list[tuple[float, float]] = []
    x = y = 0.0
    cmd = ""
    i = 0

    def num() -> float:
        nonlocal i
        i += 1
        return float(tokens[i - 1])

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                break
            continue
        rel = cmd.islower()
        c = cmd.upper()
        if c in "ML":
            dx, dy = num(), num()
            x, y = (x + dx, y + dy) if rel else (dx, dy)
            pts.append((x, y))
            if cmd in "Mm":
                cmd = "l" if rel else "L"  # coordinates after a moveto are linetos
        elif c == "H":
            v = num()
            x = x + v if rel else v
            pts.append((x, y))
        elif c == "V":
            v = num()
            y = y + v if rel else v
            pts.append((x, y))
        elif c == "C":
            vals = [num() for _ in range(6)]
            if rel:
                vals = [v + (x if j % 2 == 0 else y) for j, v in enumerate(vals)]
            (x1, y1, x2, y2, x3, y3) = vals
            for n in range(1, steps + 1):
                t = n / steps
                u = 1 - t
                pts.append((u**3 * x + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t**3 * x3,
                            u**3 * y + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t**3 * y3))
            x, y = x3, y3
        else:
            raise ValueError(f"unsupported SVG path command {cmd!r}")
    return pts


@cache
def _hand_outline() -> tuple[tuple[float, float], ...]:
    """The hand's outline in SVG units, shifted so its bounding box starts at (0, 0)."""
    ns = {"svg": "http://www.w3.org/2000/svg"}
    el = ET.parse(_HAND_SVG).getroot().find(f".//svg:path[@id='{_HAND_PATH_ID}']", ns)
    if el is None:
        raise RuntimeError(f"{_HAND_SVG} has no path {_HAND_PATH_ID!r}")
    pts = _svg_path_points(el.attrib["d"])
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    return tuple((px - x0, py - y0) for px, py in pts)


_HAND_TIP: tuple[float, float] = min(_hand_outline(), key=lambda p: p[1])  # the index fingertip
_HAND_SIZE = (
    math.ceil(max(p[0] for p in _hand_outline()) * _HAND_UNIT) + 2 * _HAND_PAD,
    math.ceil(max(p[1] for p in _hand_outline()) * _HAND_UNIT) + 2 * _HAND_PAD,
)


def _factor(size: float, scale: float) -> float:
    return size * scale


def _dims(base: tuple[int, int], k: float) -> tuple[int, int]:
    return (max(1, round(base[0] * k)), max(1, round(base[1] * k)))


def cursor_hotspot(style: str = "arrow", size: float = 1.0, scale: float = 1.0) -> tuple[int, int]:
    """Where in the sprite the pointer's position sits (its pixel offset from the sprite's corner)."""
    k = _factor(size, scale)
    if style == "hand":
        # the pixel the fingertip's top-centre falls in (halves round down the sprite, onto the
        # finger, rather than to even)
        tx, ty = (_HAND_TIP[0] * _HAND_UNIT + _HAND_PAD) * k, _HAND_PAD * k
        return (math.floor(tx + 0.5), math.floor(ty + 0.5))
    if style == "dot":
        side = _dims((_DOT_SIZE, _DOT_SIZE), k)[0]
        return (side // 2, side // 2)
    return (round(_CURSOR_PAD * k), round(_CURSOR_PAD * k))


@cache
def cursor_sprite(style: str = "arrow", size: float = 1.0, scale: float = 1.0) -> np.ndarray:
    """The cursor as RGBA: ``arrow``, ``hand`` or ``dot``, drawn at ``size * scale`` times its base
    size. ``cursor_sprite()`` is the original arrow, byte for byte."""
    k = _factor(size, scale)
    if style == "hand":
        return _hand(k)
    if style == "dot":
        return _dot(k)
    return _arrow(k)


def _shadowed(shape: Image.Image, k: float, out: tuple[int, int]) -> np.ndarray:
    """``shape`` (an RGBA drawing at supersampled size) with the arrow's soft drop shadow
    under it, reduced to ``out``."""
    shadow = Image.new("L", shape.size, 0)
    shadow.paste(shape.getchannel("A").point(lambda a: 110 if a else 0))
    off = round(_SS * k)
    shadow = shadow.transform(shape.size, Image.AFFINE, (1, 0, -off, 0, 1, -off))
    shadow = shadow.filter(ImageFilter.GaussianBlur(_SS * k))
    img = Image.new("RGBA", shape.size, (0, 0, 0, 0))
    img.paste((0, 0, 0, 255), mask=shadow)
    img = Image.alpha_composite(img, shape)
    return _ro(np.asarray(img.resize(out, Image.LANCZOS), dtype=np.uint8).copy())


def _arrow(k: float) -> np.ndarray:
    w, h = _dims(_ARROW_SIZE, k)
    ss = _SS * k
    pts = [((x + _CURSOR_PAD) * ss, (y + _CURSOR_PAD) * ss) for x, y in _CURSOR_POINTS]
    size = (round(w * _SS), round(h * _SS)) if k != 1 else (w * _SS, h * _SS)
    shadow = Image.new("L", size, 0)
    off = round(ss)
    ImageDraw.Draw(shadow).polygon([(x + off, y + off) for x, y in pts], fill=110)
    shadow = shadow.filter(ImageFilter.GaussianBlur(ss))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.paste((0, 0, 0, 255), mask=shadow)
    outline = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(outline).polygon(pts, fill=_INK, outline=_INK, width=max(1, round(2 * ss)))
    img = Image.alpha_composite(img, outline)
    inner = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(inner).polygon(pts, fill=(255, 255, 255, 255))
    inner_mask = Image.new("L", size, 0)
    ImageDraw.Draw(inner_mask).polygon(pts, fill=255)
    inner_mask = inner_mask.filter(ImageFilter.MinFilter(2 * round(ss) + 1))
    img.paste(inner, mask=inner_mask)
    img = img.resize((w, h), Image.LANCZOS)
    return _ro(np.asarray(img, dtype=np.uint8).copy())


def _hand(k: float) -> np.ndarray:
    """The pointing hand, drawn like the arrow: a white fill inside an ink outline over the
    same soft drop shadow."""
    w, h = _dims(_HAND_SIZE, k)
    ss = _SS * k
    pts = [((x * _HAND_UNIT + _HAND_PAD) * ss, (y * _HAND_UNIT + _HAND_PAD) * ss)
           for x, y in _hand_outline()]
    size = (round(w * _SS), round(h * _SS))
    shadow = Image.new("L", size, 0)
    off = round(ss)
    ImageDraw.Draw(shadow).polygon([(x + off, y + off) for x, y in pts], fill=110)
    shadow = shadow.filter(ImageFilter.GaussianBlur(ss))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.paste((0, 0, 0, 255), mask=shadow)
    outline = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(outline).polygon(pts, fill=_INK, outline=_INK, width=max(1, round(2 * ss)))
    img = Image.alpha_composite(img, outline)
    inner = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(inner).polygon(pts, fill=(255, 255, 255, 255))
    inner_mask = Image.new("L", size, 0)
    ImageDraw.Draw(inner_mask).polygon(pts, fill=255)
    inner_mask = inner_mask.filter(ImageFilter.MinFilter(2 * round(ss) + 1))
    img.paste(inner, mask=inner_mask)
    img = img.resize((w, h), Image.LANCZOS)
    return _ro(np.asarray(img, dtype=np.uint8).copy())


def _dot(k: float) -> np.ndarray:
    w, h = _dims((_DOT_SIZE, _DOT_SIZE), k)
    ss = _SS * k
    img = Image.new("RGBA", (round(w * _SS), round(h * _SS)), (0, 0, 0, 0))
    c, r = w * _SS / 2, _DOT_RADIUS * ss
    ImageDraw.Draw(img).ellipse((c - r, c - r, c + r, c + r), fill=_DOT_FILL,
                                outline=(255, 255, 255, 255), width=max(1, round(2 * ss)))
    return _ro(np.asarray(img.resize((w, h), Image.LANCZOS), dtype=np.uint8).copy())


def _ro(arr: np.ndarray) -> np.ndarray:
    arr.flags.writeable = False
    return arr


def _rrect_layer(size, box, radius, width, rgba):
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, outline=rgba, width=width)
    return layer


def ring_radius(element_radius: float | None, pad_px: int, scale: float = 1.0) -> int:
    """The ring's corner radius in px: the element's own radius plus the padding (``pad_px``,
    already scaled), so the ring follows the element's corners like a CSS focus outline; the
    fixed ``RING_RADIUS`` times ``scale`` when the element's radius was not recorded."""
    if element_radius is None:
        return round(RING_RADIUS * scale)
    return round(element_radius) + pad_px


@cache
def ring_sprite(w: int, h: int, accent: tuple[int, int, int], pad: int = RING_PAD,
                scale: float = 1.0, element_radius: float | None = None) -> np.ndarray:
    """The ring around a ``w``x``h`` element, ``pad`` px out from it; every length (padding,
    radius, border, halo, glow) is multiplied by ``scale``. The element's top-left sits at
    (``ring_margin(pad, scale)``, same) in the sprite."""
    k = _SS
    margin = ring_margin(pad, scale)
    p = round(pad * scale)
    r = ring_radius(element_radius, p, scale)
    hl = round(RING_HALO * scale)
    border_w = max(1, round(RING_BORDER * scale))
    size = (w + 2 * margin, h + 2 * margin)
    big = (size[0] * k, size[1] * k)
    x0 = y0 = margin - p
    x1, y1 = x0 + w + 2 * p, y0 + h + 2 * p  # exclusive edges

    def box(grow):
        return ((x0 - grow) * k, (y0 - grow) * k, (x1 + grow) * k - 1, (y1 + grow) * k - 1)

    glow = _rrect_layer(
        big, box(hl), (r + hl) * k, (border_w + hl) * k, (*accent, 140)
    ).filter(ImageFilter.GaussianBlur(RING_GLOW * scale / 2.5 * k))
    halo = _rrect_layer(big, box(hl), (r + hl) * k, hl * k, (255, 255, 255, int(255 * 0.55)))
    border = _rrect_layer(big, box(0), r * k, border_w * k, (*accent, 255))
    img = Image.alpha_composite(Image.alpha_composite(glow, halo), border)
    arr = np.asarray(img.resize(size, Image.LANCZOS), dtype=np.uint8).copy()
    # Keep the interior fully transparent (glow bleeds inward otherwise): clear a rounded
    # rectangle that follows the border's inner edge, so the border keeps its width round the
    # corners. Its antialiased mask multiplies the alpha.
    iw, ih = x1 - x0 - 2 * border_w, y1 - y0 - 2 * border_w
    if iw > 0 and ih > 0:
        ri = max(0, r - border_w)
        keep = Image.new("L", (iw * k, ih * k), 255)
        ImageDraw.Draw(keep).rounded_rectangle((0, 0, iw * k - 1, ih * k - 1), radius=ri * k, fill=0)
        keep = np.asarray(keep.resize((iw, ih), Image.BOX), dtype=np.float32) / 255
        ya, xa = y0 + border_w, x0 + border_w
        region = arr[ya:ya + ih, xa:xa + iw, 3]
        arr[ya:ya + ih, xa:xa + iw, 3] = np.rint(region * keep).astype(np.uint8)
    return _ro(arr)


@cache
def ripple_sprites(accent: tuple[int, int, int], scale: float = 1.0) -> tuple[np.ndarray, ...]:
    """The click ripple's frames; radius and ring width are multiplied by ``scale``."""
    r_max = RIPPLE_R1 * scale
    side = 2 * (math.ceil(r_max) + 4) + 1
    c = side // 2
    width = max(1, round(RIPPLE_WIDTH * scale * _SS))
    frames = []
    for i in range(RIPPLE_FRAMES):
        t = i / (RIPPLE_FRAMES - 1)
        radius = (RIPPLE_R0 + (RIPPLE_R1 - RIPPLE_R0) * t) * scale
        alpha = RIPPLE_A0 + (RIPPLE_A1 - RIPPLE_A0) * t
        img = Image.new("RGBA", (side * _SS, side * _SS), (0, 0, 0, 0))
        rr = radius * _SS
        cc = (c + 0.5) * _SS
        ImageDraw.Draw(img).ellipse(
            (cc - rr, cc - rr, cc + rr, cc + rr),
            outline=(*accent, int(255 * alpha)), width=width,
        )
        img = img.resize((side, side), Image.LANCZOS)
        frames.append(_ro(np.asarray(img, dtype=np.uint8).copy()))
    return tuple(frames)


@cache
def tap_sprites(size: float = 1.0, scale: float = 1.0) -> tuple[np.ndarray, ...]:
    """The touch marker's frames: a white disc with an ink outline that presses (frame 2) and
    fades (frames 3 and 4). Every frame has the same odd side, the disc centred in it."""
    r_max = TAP_RADIUS * size * scale
    side = 2 * math.ceil(r_max) + 1
    c = side // 2
    width = max(1, round(2 * scale * _SS))
    frames = []
    for k, a in zip(_TAP_RADIUS_K, _TAP_ALPHA):
        img = Image.new("RGBA", (side * _SS, side * _SS), (0, 0, 0, 0))
        rr, cc = r_max * k * _SS, (c + 0.5) * _SS
        alpha = int(255 * a)
        ImageDraw.Draw(img).ellipse((cc - rr, cc - rr, cc + rr, cc + rr),
                                    fill=(255, 255, 255, alpha), outline=(*_INK[:3], alpha),
                                    width=width)
        img = img.resize((side, side), Image.BOX)
        frames.append(_ro(np.asarray(img, dtype=np.uint8).copy()))
    return tuple(frames)

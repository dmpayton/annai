"""Spotlight: dim the page outside the highlighted element's padded, rounded box.

Per frame this is one Pillow ``point`` pass (a brightness LUT) over the whole frame, then the
inside box pasted back from the source through a cached rounded-rect mask, then the pixels
exported in one piece and copied into the output buffer. No numpy arithmetic on the full
frame. The fade is quantised to ``FADE_LEVELS`` steps, so there are at most that many LUTs per
``dim`` value.

The frame is handed to Pillow as an ``L`` image three times as wide (one byte per channel)
rather than as ``RGB``: that wraps the numpy buffer without a copy (Pillow stores ``RGB`` as 4
bytes a pixel, so ``fromarray`` would unpack it), and the same 256-entry curve applies to every
channel. The mask is tripled horizontally to match."""

import bisect
from functools import cache
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw

from annai.compose import RingRun, cursor_at
from annai.sprites import RING_HALO, RING_GLOW, ring_radius

SPOT_FADE = 0.25  # s, at the start and end of a highlight
SPOT_RADIUS = 10  # px, the corner radius when the element's own was not recorded (the ring's fallback)
FADE_LEVELS = 16
_SS = 4  # mask supersampling
# Pillow's private encoder factory, for ``_raw_bytes``; None falls back to ``tobytes``.
_getencoder = getattr(Image, "_getencoder", None)


@cache
def _curve(dim: float, level: int) -> tuple[int, ...]:
    b = 1 - dim * level / FADE_LEVELS
    return tuple(round(i * b) for i in range(256))


@cache
def dim_lut(dim: float, level: int) -> list[int]:
    """A 768-entry RGB LUT for ``Image.point``: brightness ``1 - dim * level / FADE_LEVELS``."""
    return list(_curve(dim, level)) * 3


@cache
def box_mask(w: int, h: int, radius: int) -> Image.Image:
    """An ``L`` mask of a ``w``x``h`` rounded rectangle (255 inside), 4x supersampled."""
    radius = max(0, min(radius, w // 2, h // 2))
    big = Image.new("L", (w * _SS, h * _SS), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * _SS - 1, h * _SS - 1), radius=radius * _SS,
                                          fill=255)
    return big.resize((w, h), Image.BOX)


@cache
def _wide_mask(w: int, h: int, radius: int) -> Image.Image:
    """``box_mask`` with every pixel repeated three times across (one per channel)."""
    return box_mask(w, h, radius).resize((3 * w, h), Image.NEAREST)


def apply_spotlight(frame: np.ndarray, box: tuple[int, int, int, int], dim: float, level: int,
                    radius: int, out_buf: np.ndarray | None = None) -> np.ndarray:
    """``frame`` (H x W x 3 uint8) dimmed outside ``box`` = (x, y, w, h) with rounded corners.

    Returns a writable array: ``out_buf`` when given (filled), else a new one. The box is
    clipped to the frame; ``frame`` is not modified."""
    fh, fw = frame.shape[:2]
    src = np.ascontiguousarray(frame[..., :3])
    img = Image.frombuffer("L", (3 * fw, fh), src, "raw", "L", 0, 1)
    out = img.point(list(_curve(dim, level)))
    x, y, w, h = box
    cx0, cy0, cx1, cy1 = max(x, 0), max(y, 0), min(x + w, fw), min(y + h, fh)
    if level and w > 0 and h > 0 and cx1 > cx0 and cy1 > cy0:
        mask = _wide_mask(w, h, radius)
        if (cx0, cy0, cx1, cy1) != (x, y, x + w, y + h):
            mask = mask.crop((3 * (cx0 - x), cy0 - y, 3 * (cx1 - x), cy1 - y))
        out.paste(img.crop((3 * cx0, cy0, 3 * cx1, cy1)), (3 * cx0, cy0), mask)
    pixels = np.frombuffer(_raw_bytes(out), np.uint8).reshape(fh, fw, 3)  # read-only
    if out_buf is None:
        return pixels.copy()
    np.copyto(out_buf, pixels)
    return out_buf


def _raw_bytes(img: Image.Image) -> bytes:
    """``img.tobytes()`` in one piece. ``tobytes`` (and so ``np.asarray``) encodes in 64 KiB
    chunks and joins them, which costs 3.5 ms at 2560x1440 against 0.5 ms for one chunk."""
    size = img.width * img.height * len(img.getbands())
    if _getencoder is None:  # a Pillow without the private helper
        return img.tobytes()
    encoder = _getencoder(img.mode, "raw", (img.mode, 0, 1))
    encoder.setimage(img.im)
    _, status, data = encoder.encode(size)
    return data if status > 0 and len(data) == size else img.tobytes()


def _level(t: float, start: float, end: float) -> int:
    f = min(1.0, (t - start) / SPOT_FADE, (end - t) / SPOT_FADE)
    return max(0, min(FADE_LEVELS, round(f * FADE_LEVELS)))


def spotlight_at(runs: list[RingRun], pad: int, t: float,
                 length: float) -> tuple[tuple[int, int, int, int], int] | None:
    """The padded box (x, y, w, h) and the fade level at ``t``, or None outside every run.

    ``runs`` are sorted by start. The box follows the sampled points like the ring. The fade
    (``SPOT_FADE``) happens at each highlight's start and end: runs that ``ring_runs`` split
    from one highlight because the element changed size share a ``chain`` and do not fade
    between them, while two highlights that abut fade out and in again. ``length`` clips the
    fade out at the end of the clip."""
    if not runs:
        return None
    i = bisect.bisect_right(runs, t, key=lambda r: r.start) - 1
    if i < 0 or not runs[i].start <= t < runs[i].end:
        return None
    run = runs[i]
    start, end = run.chain or (run.start, run.end)
    level = _level(t, start, min(end, length))
    p = cursor_at(run.points, t) or (run.points[0][1], run.points[0][2])
    # The same rounding as the ring's placement (``round(x - margin) + margin - pad``), so the
    # box lines up with its inner edge. Only the margin's parity matters to Python's rounding;
    # at whole-number scales the ring's margin is ``pad`` plus a multiple of 16, as here.
    margin = pad + RING_HALO + RING_GLOW
    x, y = int(round(p[0] - margin)) + margin - pad, int(round(p[1] - margin)) + margin - pad
    return (x, y, run.w + 2 * pad, run.h + 2 * pad), level


def spot_radius_at(runs: list[RingRun], pad: int, t: float, default: int) -> int:
    """The corner radius of the spotlight box at ``t``: the ring's (the element's radius plus
    ``pad``), or ``default`` for a run with no recorded radius (timelines from before it was
    logged)."""
    i = bisect.bisect_right(runs, t, key=lambda r: r.start) - 1
    if i < 0 or runs[i].radius is None:
        return default
    return ring_radius(runs[i].radius, pad)


def spotlight_transform(runs: list[RingRun], pad: int, dim: float, radius: int,
                        length: float) -> Callable[[Callable[[float], np.ndarray], float], np.ndarray]:
    """A ``clip.transform`` function: the source frame dimmed while a run is open, the source
    frame itself otherwise. Dimmed frames are written into one buffer per transform."""
    buf: list[np.ndarray] = []

    def apply(gf: Callable[[float], np.ndarray], t: float) -> np.ndarray:
        frame = gf(t)
        spot = spotlight_at(runs, pad, t, length)
        if spot is None or spot[1] == 0:
            return frame
        if not buf or buf[0].shape != frame.shape[:2] + (3,):
            buf[:] = [np.empty(frame.shape[:2] + (3,), np.uint8)]
        return apply_spotlight(frame, spot[0], dim, spot[1], spot_radius_at(runs, pad, t, radius),
                               out_buf=buf[0])

    return apply

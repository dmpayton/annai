"""Composite the overlay (ring, captions, ripples, cursor, fades) onto clips with MoviePy 2.x."""

import bisect
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from moviepy import (
    CompositeVideoClip,
    ImageClip,
    VideoClip,
    VideoFileClip,
    concatenate_videoclips,
    vfx,
)
from PIL import Image, ImageOps

from annai.models import Scene, Style
from annai.render import caption_position, safe_accent
from annai.sprites import (
    CURSOR_HOTSPOT,
    RING_MARGIN,
    RIPPLE_FRAMES,
    cursor_sprite,
    parse_color,
    ring_sprite,
    ripple_sprites,
)
from annai.timeline import Highlight, Timeline

FPS = 25
TICK = 0.04  # one frame; pointer samples are this far apart during a glide
FADE = 0.4
CAPTION_FADE = 0.15
RIPPLE = 0.35
DEFAULT_HOLD = 3.0  # a still with no `hold`
CARD_HOLD = 3.0

Sample = tuple[float, float, float]  # (t, x, y)
Span = tuple[float, float, Path]  # (start, end, caption PNG)


# --- timing ------------------------------------------------------------------

def caption_spans(tl: Timeline, scene: Scene | None) -> list[tuple[float, float, str]]:
    """Caption text spans, relative to ``tl.start`` and clipped to the cut."""
    length = tl.end - tl.start
    events: list[tuple[float, str | None]] = []
    if scene is not None:
        if scene.caption is not None:
            events.append((tl.start, scene.caption))
        for index, t in tl.steps:
            if not 1 <= index <= len(scene.steps):
                continue
            step = scene.steps[index - 1]
            if step.verb == "caption":
                events.append((t, step.arg))
            elif step.caption is not None:
                events.append((t, step.caption))
    events.extend(tl.captions)
    rel = sorted(
        ((min(max(t - tl.start, 0.0), length), text) for t, text in events if t - tl.start <= length),
        key=lambda e: e[0],
    )
    spans = []
    for i, (t, text) in enumerate(rel):
        end = rel[i + 1][0] if i + 1 < len(rel) else length
        if text and end > t:
            spans.append((round(t, 3), round(end, 3), text))
    return spans


def cursor_at(samples: list[Sample], t: float,
              hold_gap: float | None = None) -> tuple[float, float] | None:
    """Position at ``t``: None before the first sample, linear between, held after the last.

    With ``hold_gap``, two samples further apart than it are not joined: the position
    holds at the earlier one until the later one (the cursor rests between glides).
    """
    if not samples or t < samples[0][0]:
        return None
    i = bisect.bisect_right(samples, t, key=lambda s: s[0])
    if i >= len(samples):
        return samples[-1][1], samples[-1][2]
    (t0, x0, y0), (t1, x1, y1) = samples[i - 1], samples[i]
    if hold_gap is not None and t1 - t0 > hold_gap + 1e-9:
        return x0, y0
    f = (t - t0) / (t1 - t0)  # t0 <= t < t1, so t1 > t0
    return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f


@dataclass
class RingRun:
    start: float
    end: float
    w: int
    h: int
    points: list[Sample] = field(default_factory=list)


def ring_runs(h: Highlight, offset: float, length: float) -> list[RingRun]:
    """Split a ring into runs of one sprite size; times relative to ``offset``, clipped to ``[0, length]``."""
    runs: list[RingRun] = []
    for t, x, y, w, hh in h.boxes:
        size = (max(0, round(w)), max(0, round(hh)))
        point = (round(t - offset, 3), x, y)
        if runs and (runs[-1].w, runs[-1].h) == size:
            runs[-1].points.append(point)
        else:
            runs.append(RingRun(start=point[0], end=point[0], w=size[0], h=size[1], points=[point]))
    until = round(h.until - offset, 3)
    for run, nxt in zip(runs, runs[1:] + [None]):
        run.end = nxt.start if nxt is not None else until
    clipped = []
    for run in runs:
        if run.w == 0 or run.h == 0:
            continue  # hidden element: no ring until it has a size again
        start, end = max(run.start, 0.0), min(run.end, length)
        if end > start:
            run.start, run.end = start, end
            clipped.append(run)
    return clipped


# --- clips -------------------------------------------------------------------

def _int_xy(x: float, y: float) -> tuple[int, int]:
    return int(round(x)), int(round(y))


def _moving(sprite: np.ndarray, points: list[Sample], start: float, end: float,
            dx: float, dy: float, hold_gap: float | None = None) -> ImageClip:
    """``sprite`` shown over ``[start, end)``, its top-left at the interpolated point minus (dx, dy)."""

    def pos(local_t: float) -> tuple[int, int]:
        p = cursor_at(points, start + local_t, hold_gap) or (points[0][1], points[0][2])
        return _int_xy(p[0] - dx, p[1] - dy)

    return ImageClip(sprite).with_start(start).with_duration(end - start).with_position(pos)


def _caption_layers(captions: list[Span], viewport: tuple[int, int], length: float) -> list[VideoClip]:
    layers = []
    for start, end, png in captions:
        start, end = max(start, 0.0), min(end, length)
        if end <= start:
            continue
        clip = ImageClip(str(png))
        fade = min(CAPTION_FADE, (end - start) / 2)
        layers.append(
            clip.with_start(start).with_duration(end - start)
            .with_position(caption_position(clip.size, viewport))
            .with_effects([vfx.CrossFadeIn(fade), vfx.CrossFadeOut(fade)])
        )
    return layers


def _relative_cursor(tl: Timeline) -> list[Sample]:
    pre = [s for s in tl.cursor if s[0] < tl.start]
    points = [(0.0, pre[-1][1], pre[-1][2])] if pre else []
    points += [(round(t - tl.start, 3), x, y) for t, x, y in tl.cursor if t >= tl.start]
    return points


def _faded(layers: list[VideoClip], size: tuple[int, int], duration: float) -> CompositeVideoClip:
    # An opaque background colour: the composite gets no mask to compute per frame.
    comp = CompositeVideoClip(layers, size=size, bg_color=(0, 0, 0)).with_duration(duration)
    return comp.with_effects([vfx.FadeIn(FADE), vfx.FadeOut(FADE)])


def scene_clip(video: Path, tl: Timeline, captions: list[Span], style: Style) -> CompositeVideoClip:
    """The recording cut to ``[tl.start, tl.end]`` with ring, captions, ripples, cursor and fades.

    ``captions`` holds caption PNG spans relative to ``tl.start`` (see ``caption_spans``).
    """
    source = VideoFileClip(str(video), audio=False)
    try:
        return _scene_clip(source, video, tl, captions, style)
    except BaseException:
        source.close()
        raise


def _scene_clip(source: VideoFileClip, video: Path, tl: Timeline, captions: list[Span],
                style: Style) -> CompositeVideoClip:
    end = min(tl.end, source.duration)
    if end <= tl.start:
        raise ValueError(f"{video}: timeline start {tl.start} is past the clip end {end}")
    base = source.subclipped(tl.start, end)
    length = base.duration
    accent = parse_color(safe_accent(style))
    layers: list[VideoClip] = [base]

    for h in tl.highlights:
        for run in ring_runs(h, tl.start, length):
            layers.append(_moving(ring_sprite(run.w, run.h, accent), run.points,
                                  run.start, run.end, RING_MARGIN, RING_MARGIN))

    layers += _caption_layers(captions, tl.viewport, length)

    frames = ripple_sprites(accent)
    step = RIPPLE / RIPPLE_FRAMES
    for t, x, y in tl.clicks:
        t -= tl.start
        if t < 0:
            continue  # clicks during setup are not filmed
        for i, sprite in enumerate(frames):
            s, e = t + i * step, min(t + (i + 1) * step, length)
            if e <= s:
                break
            c = sprite.shape[0] // 2
            layers.append(ImageClip(sprite).with_start(s).with_duration(e - s)
                          .with_position(_int_xy(x - c, y - c)))

    points = _relative_cursor(tl)
    if points and points[0][0] < length:
        hx, hy = CURSOR_HOTSPOT
        layers.append(_moving(cursor_sprite(), points, points[0][0], length, hx, hy,
                              hold_gap=2 * TICK))

    return _faded(layers, base.size, length)


def fit_image(path: Path, viewport: tuple[int, int]) -> np.ndarray:
    """The image scaled to fit ``viewport`` (aspect kept), centred on black, as RGB."""
    with Image.open(path) as img:
        img = img.convert("RGBA")
    img = ImageOps.contain(img, viewport, Image.LANCZOS)
    canvas = Image.new("RGB", viewport, (0, 0, 0))
    canvas.paste(img, ((viewport[0] - img.width) // 2, (viewport[1] - img.height) // 2), img)
    return np.asarray(canvas, dtype=np.uint8).copy()


def image_clip(image: Path | np.ndarray, duration: float, captions: list[Span],
               viewport: tuple[int, int]) -> CompositeVideoClip:
    """A still (card render or image) shown for ``duration`` with its captions and fades."""
    if not isinstance(image, np.ndarray):
        arr = fit_image(Path(image), viewport)
    elif image.ndim == 2:
        arr = np.repeat(image[:, :, None], 3, axis=2)
    else:
        arr = image[:, :, :3]
    base = ImageClip(arr).with_duration(duration)
    return _faded([base, *_caption_layers(captions, viewport, duration)], viewport, duration)


# --- output ------------------------------------------------------------------

def close_clip(clip: VideoClip) -> None:
    """Close a clip and the clips it is built from (CompositeVideoClip leaves them open)."""
    for child in [getattr(clip, "bg", None), *getattr(clip, "clips", ())]:
        if child is not None and child is not clip:
            close_clip(child)
    clip.close()


def write_video(clips: list[VideoClip], out: Path, *, bitrate: int | None) -> None:
    """Concatenate and encode to ``out`` (H.264 yuv420p, 25 fps, no audio) via a temp file."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / f".{out.stem}.part.mp4"
    final = None
    try:
        sizes = list(dict.fromkeys(tuple(c.size) for c in clips))
        if len(sizes) > 1:  # "chain" would feed them to one raw writer: a garbled mp4
            raise ValueError("frame sizes differ: " + " and ".join(f"{w}x{h}" for w, h in sizes))
        final = concatenate_videoclips(clips, method="chain")
        final.write_videofile(
            str(tmp), fps=FPS, codec="libx264", audio=False, preset="medium",
            bitrate=f"{bitrate}" if bitrate else None,
            ffmpeg_params=[*(["-crf", "23"] if not bitrate else []),
                           "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            logger=None,
        )
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        if final is not None:
            final.close()
        for clip in clips:
            close_clip(clip)

"""Composite the overlay (ring, captions, ripples, cursor, fades) onto clips with MoviePy 2.x."""

import bisect
import os
import subprocess
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

import imageio_ffmpeg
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

from annai.audio import AUDIO_BITRATE, AUDIO_FPS, Freeze, extra, freeze_map
from annai.models import Scene, Style
from annai.render import caption_position, safe_accent
from annai.settings import DEFAULT_SETTINGS, CaptionLook, Settings
from annai.sprites import (
    RIPPLE_FRAMES,
    cursor_hotspot,
    cursor_sprite,
    parse_color,
    ring_margin,
    ring_sprite,
    ripple_sprites,
)
from annai.timeline import FPS, TICK, Highlight, Timeline  # noqa: F401  (FPS, TICK re-exported)

if TYPE_CHECKING:  # stage and overlay import this module
    from moviepy import AudioClip

    from annai.overlay import OverlayPlan
    from annai.stage import Geometry, Stage

# The defaults of the ``timing`` block (annai/settings.py); clips read theirs from ``look``.
FADE = DEFAULT_SETTINGS.timing.fade
CAPTION_FADE = DEFAULT_SETTINGS.timing.caption_fade
RIPPLE = DEFAULT_SETTINGS.timing.ripple
DEFAULT_HOLD = DEFAULT_SETTINGS.timing.still_hold  # a still with no `hold`
CARD_HOLD = DEFAULT_SETTINGS.timing.card_hold

Sample = tuple[float, float, float]  # (t, x, y)
Span = tuple[float, float, Path]  # (start, end, caption PNG)


@dataclass(frozen=True)
class StageInputs:
    """What only the builder knows about a clip's stage. ``None`` in place of a StageInputs
    means the pass-through path (the recording at its own size, as before customization).

    - ``geo``: the canvas geometry, video-wide.
    - ``backgrounds``: window chrome images, ``(start time, RGB array)`` per URL segment.
    - ``force_staged``: the build decided every clip goes through the stage.
    - ``plan``, ``rects``: the scene's overlay plan and camera rects, computed by the builder
      (``stage.scene_plan``, which needs the ``Scene``). Camera rects stage the clip even on
      a pass-through geometry.

    Without ``plan``, ``scene_clip`` plans the overlay itself, with no camera."""
    geo: "Geometry | None" = None
    backgrounds: "tuple[tuple[float, np.ndarray], ...]" = ()
    force_staged: bool = False
    plan: "OverlayPlan | None" = None
    rects: "np.ndarray | None" = None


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
    # The element's corner radius (px of the timeline it came from); None: the fixed ring radius.
    radius: float | None = None
    # (start, end) of the stretch of runs of the same highlight that abut this one (the
    # element changed size, not the target): the spotlight fades only at its ends.
    chain: tuple[float, float] | None = field(default=None, compare=False)


def ring_runs(h: Highlight, offset: float, length: float) -> list[RingRun]:
    """Split a ring into runs of one sprite size; times relative to ``offset``, clipped to ``[0, length]``."""
    runs: list[RingRun] = []
    for t, x, y, w, hh in h.boxes:
        size = (max(0, round(w)), max(0, round(hh)))
        point = (round(t - offset, 3), x, y)
        if runs and (runs[-1].w, runs[-1].h) == size:
            runs[-1].points.append(point)
        else:
            runs.append(RingRun(start=point[0], end=point[0], w=size[0], h=size[1], points=[point],
                                radius=h.radius))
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
    first = 0
    for i, run in enumerate(clipped):
        if i + 1 == len(clipped) or clipped[i + 1].start != run.end:
            for member in clipped[first:i + 1]:
                member.chain = (clipped[first].start, run.end)
            first = i + 1
    return clipped


# --- clips -------------------------------------------------------------------

def scaled(tl: Timeline) -> Timeline:
    """``tl`` in frame pixels: cursor, clicks, highlight and focus boxes and ``viewport`` times
    ``tl.scale`` (the recorder logs CSS px). Times and ``scale`` are kept. At scale 1 it returns
    ``tl``."""
    k = tl.scale
    if k == 1:
        return tl
    return tl.model_copy(update={
        "viewport": (tl.viewport[0] * k, tl.viewport[1] * k),
        "cursor": [(t, x * k, y * k) for t, x, y in tl.cursor],
        "clicks": [(t, x * k, y * k) for t, x, y in tl.clicks],
        "highlights": [
            Highlight(boxes=[(t, x * k, y * k, w * k, h * k) for t, x, y, w, h in hl.boxes],
                      until=hl.until, radius=None if hl.radius is None else hl.radius * k)
            for hl in tl.highlights
        ],
        "focus": [(t, x * k, y * k, w * k, h * k) for t, x, y, w, h in tl.focus],
    })


def _int_xy(x: float, y: float) -> tuple[int, int]:
    return int(round(x)), int(round(y))


def _moving(sprite: np.ndarray, points: list[Sample], start: float, end: float,
            dx: float, dy: float, hold_gap: float | None = None) -> ImageClip:
    """``sprite`` shown over ``[start, end)``, its top-left at the interpolated point minus (dx, dy)."""

    def pos(local_t: float) -> tuple[int, int]:
        p = cursor_at(points, start + local_t, hold_gap) or (points[0][1], points[0][2])
        return _int_xy(p[0] - dx, p[1] - dy)

    return ImageClip(sprite).with_start(start).with_duration(end - start).with_position(pos)


def _caption_layers(captions: list[Span], viewport: tuple[int, int], length: float,
                    caption_fade: float, look: CaptionLook = DEFAULT_SETTINGS.caption,
                    u: float = 1.0) -> list[VideoClip]:
    layers = []
    for start, end, png in captions:
        start, end = max(start, 0.0), min(end, length)
        if end <= start:
            continue
        clip = ImageClip(str(png))
        clip = (clip.with_start(start).with_duration(end - start)
                .with_position(caption_position(clip.size, viewport, position=look.position,
                                                margin=look.margin, u=u)))
        seconds = min(caption_fade, (end - start) / 2)
        if seconds > 0:
            clip = clip.with_effects([vfx.CrossFadeIn(seconds), vfx.CrossFadeOut(seconds)])
        layers.append(clip)
    return layers


def _relative_cursor(tl: Timeline) -> list[Sample]:
    pre = [s for s in tl.cursor if s[0] < tl.start]
    points = [(0.0, pre[-1][1], pre[-1][2])] if pre else []
    points += [(round(t - tl.start, 3), x, y) for t, x, y in tl.cursor if t >= tl.start]
    return points


def frozen(clip: VideoClip, freezes: list[Freeze]) -> VideoClip:
    """``clip`` with the voice freezes (spec 9.3): each freeze's frame held for its extra
    seconds, everything after it later by as much. Applied to the composed clip, before the
    fades, so the overlay freezes with the page. No freezes: ``clip`` itself."""
    if not freezes:
        return clip
    return clip.time_transform(freeze_map(freezes)).with_duration(clip.duration + extra(freezes))


def fade(clip: VideoClip, seconds: float) -> VideoClip:
    """``clip`` faded in from and out to black over ``seconds`` (0: hard cuts)."""
    if seconds <= 0:
        return clip
    return clip.with_effects([vfx.FadeIn(seconds), vfx.FadeOut(seconds)])


def _faded(layers: list[VideoClip], size: tuple[int, int], duration: float,
           seconds: float, freezes: list[Freeze] = []) -> VideoClip:
    """Composite ``layers`` over black, frozen (``frozen``), then faded in and out over
    ``seconds`` (0: hard cuts)."""
    # An opaque background colour: the composite gets no mask to compute per frame.
    comp = CompositeVideoClip(layers, size=size, bg_color=(0, 0, 0)).with_duration(duration)
    return fade(frozen(comp, freezes), seconds)


class FrameSizeError(ValueError):
    """The recording's frames are not the page size the stage expects."""

    def __init__(self, size: tuple[int, int], expected: tuple[int, int]):
        super().__init__(f"clip frames are {size[0]}x{size[1]}, expected {expected[0]}x{expected[1]}")
        self.size, self.expected = size, expected


def _passthrough(stage: StageInputs | None) -> bool:
    """The old compositing graph: no stage, or a pass-through geometry not forced through it
    and without a camera."""
    return stage is None or stage.geo is None or (
        stage.geo.passthrough and not stage.force_staged and stage.rects is None)


def clip_duration(video: Path) -> float:
    """The recording's length in seconds, as ``VideoFileClip(video).duration`` reads it, without
    opening a reader: the builder plans each scene up to ``min(tl.end, clip_duration)``."""
    from moviepy.video.io.ffmpeg_reader import ffmpeg_parse_infos
    return ffmpeg_parse_infos(str(video), decode_file=False).get("video_duration", 0.0)


def caption_array(png: Path) -> np.ndarray:
    """A caption PNG as an RGBA array (what ``scene_plan`` takes)."""
    with Image.open(png) as img:
        return np.asarray(img.convert("RGBA"), dtype=np.uint8).copy()


@cache
def _black(size: tuple[int, int]) -> np.ndarray:
    """A black canvas, shared read-only by every stage of that size."""
    arr = np.zeros((size[1], size[0], 3), np.uint8)
    arr.flags.writeable = False
    return arr


def _staged(geo: "Geometry", stage: StageInputs, plan: "OverlayPlan",
            rects: "np.ndarray | None") -> "Stage":
    from annai.stage import Stage
    backgrounds = list(stage.backgrounds) or [(0.0, _black(tuple(geo.canvas)))]
    return Stage(geo, backgrounds, plan, rects)


def scene_clip(video: Path, tl: Timeline, captions: list[Span], style: Style,
               look: Settings = DEFAULT_SETTINGS, stage: StageInputs | None = None,
               freezes: list[Freeze] = []) -> VideoClip:
    """The recording cut to ``[tl.start, tl.end]`` with ring, captions, ripples, cursor and fades.

    ``captions`` holds caption PNG spans relative to ``tl.start`` (see ``caption_spans``).
    ``look`` is the scene's resolved settings. ``stage`` None or pass-through: the MoviePy
    graph of before; otherwise one ``Stage`` frame path onto the canvas (spec 8.2).
    ``freezes`` (source time, extra s) hold frames for a voice (spec 9.3), before the fades.
    """
    source = VideoFileClip(str(video), audio=False)
    try:
        if _passthrough(stage):
            return _scene_clip(source, video, tl, captions, style, look, freezes)
        return _staged_scene(source, video, tl, captions, style, look, stage, freezes)
    except BaseException:
        source.close()
        raise


def _staged_scene(source: VideoFileClip, video: Path, tl: Timeline, captions: list[Span],
                  style: Style, look: Settings, stage: StageInputs,
                  freezes: list[Freeze] = []) -> VideoClip:
    from annai.stage import scene_plan, staged_clip
    geo = stage.geo
    end = min(tl.end, source.duration)
    if end <= tl.start:
        raise ValueError(f"{video}: timeline start {tl.start} is past the clip end {end}")
    if tuple(source.size) != tuple(geo.page):
        raise FrameSizeError(tuple(source.size), geo.page)
    plan, rects = stage.plan, stage.rects
    if plan is None:
        accent = parse_color(safe_accent(style))
        arrays = [(s, e, caption_array(png)) for s, e, png in captions]
        # Planned over what is filmed: a recording shorter than its timeline ends the caption
        # and spotlight fades inside the clip, as the pass-through layers do. No Scene here,
        # so no camera: zoom needs the builder's plan.
        plan, rects = scene_plan(tl.model_copy(update={"end": end}), None, arrays, look, accent,
                                 geo)
    clip = staged_clip(source, tl, _staged(geo, stage, plan, rects))
    clip.clips = [source]  # close_clip closes the recording with the clip
    return fade(frozen(clip, freezes), look.timing.fade)


def _scene_clip(source: VideoFileClip, video: Path, tl: Timeline, captions: list[Span],
                style: Style, look: Settings, freezes: list[Freeze] = []) -> CompositeVideoClip:
    end = min(tl.end, source.duration)
    if end <= tl.start:
        raise ValueError(f"{video}: timeline start {tl.start} is past the clip end {end}")
    base = source.subclipped(tl.start, end)
    length = base.duration
    accent = parse_color(safe_accent(style))
    hl = look.highlight
    scale = tl.scale  # the recording's device scale factor: sprites and paddings grow with it
    tl = scaled(tl)  # logged CSS px -> frame px
    runs = sorted((run for h in tl.highlights for run in ring_runs(h, tl.start, length)),
                  key=lambda run: run.start)
    if hl.spotlight and runs:
        from annai.spotlight import SPOT_RADIUS, spotlight_transform  # it imports this module
        base = base.transform(spotlight_transform(runs, round(hl.padding * scale), hl.dim,
                                                  round(SPOT_RADIUS * scale), length))
    layers: list[VideoClip] = [base]

    if hl.ring:
        ring_rgb = parse_color(hl.color) if hl.color else accent
        margin = ring_margin(hl.padding, scale)
        for run in runs:
            layers.append(_moving(ring_sprite(run.w, run.h, ring_rgb, hl.padding, scale, run.radius),
                                  run.points, run.start, run.end, margin, margin))

    timing = look.timing
    # Placed against the frame's real size; caption PNGs are rendered at device scale ``scale``.
    layers += _caption_layers(captions, tuple(base.size), length, timing.caption_fade, look.caption,
                              u=scale)

    cursor = look.cursor
    ripple_rgb = parse_color(cursor.ripple_color) if cursor.ripple_color else accent
    frames = ripple_sprites(ripple_rgb, scale) if cursor.ripple else ()
    step = timing.ripple / RIPPLE_FRAMES
    for t, x, y in tl.clicks if frames else ():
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
    if cursor.style != "none" and points and points[0][0] < length:
        hx, hy = cursor_hotspot(cursor.style, cursor.size, scale)
        layers.append(_moving(cursor_sprite(cursor.style, cursor.size, scale), points, points[0][0], length,
                              hx, hy, hold_gap=2 * TICK))

    return _faded(layers, base.size, length, timing.fade, freezes)


def fit_image(path: Path, viewport: tuple[int, int]) -> np.ndarray:
    """The image scaled to fit ``viewport`` (aspect kept), centred on black, as RGB."""
    with Image.open(path) as img:
        img = img.convert("RGBA")
    img = ImageOps.contain(img, viewport, Image.LANCZOS)
    canvas = Image.new("RGB", viewport, (0, 0, 0))
    canvas.paste(img, ((viewport[0] - img.width) // 2, (viewport[1] - img.height) // 2), img)
    return np.asarray(canvas, dtype=np.uint8).copy()


def fill_image(path: Path, size: tuple[int, int]) -> np.ndarray:
    """The image resized to exactly ``size`` (aspect not kept: a touch still's screen already
    has the image's aspect), over black, as RGB."""
    with Image.open(path) as img:
        img = img.convert("RGBA")
    img = img.resize(size, Image.LANCZOS)
    canvas = Image.new("RGB", size, (0, 0, 0))
    canvas.paste(img, (0, 0), img)
    return np.asarray(canvas, dtype=np.uint8).copy()


def image_clip(image: Path | np.ndarray, duration: float, captions: list[Span],
               frame: tuple[int, int], look: Settings = DEFAULT_SETTINGS,
               stage: StageInputs | None = None, scale: float = 1.0,
               freezes: list[Freeze] = []) -> VideoClip:
    """A still (card render or image) shown for ``duration`` with its captions and fades.

    ``frame`` is the image's size in px (a still: the page, the CSS viewport times
    ``output.scale``; a card: the canvas); ``scale`` is the device scale the caption PNGs were
    rendered at. ``look`` is the resolved settings. With a staged ``stage`` the page-size image
    goes through a ``Stage`` onto the canvas, with its captions and no page overlay.
    ``freezes`` as for ``scene_clip`` (the builder lengthens a voiced still's hold instead)."""
    if not isinstance(image, np.ndarray):
        arr = fit_image(Path(image), frame)
    elif image.ndim == 2:
        arr = np.repeat(image[:, :, None], 3, axis=2)
    else:
        arr = image[:, :, :3]
    t = look.timing
    if not _passthrough(stage):
        from annai.overlay import OverlayPlan, caption_stills
        geo = stage.geo
        if arr.shape[:2] != (geo.page[1], geo.page[0]):
            raise FrameSizeError((arr.shape[1], arr.shape[0]), geo.page)
        arrays = [(s, e, caption_array(png)) for s, e, png in captions]
        plan = OverlayPlan(length=duration, captions=caption_stills(arrays, look, geo, duration))
        st = _staged(geo, stage, plan, None)
        page = np.ascontiguousarray(arr)
        clip = VideoClip(frame_function=lambda time: st.frame(page, time), duration=duration)
        return fade(frozen(clip, freezes), t.fade)
    base = ImageClip(arr).with_duration(duration)
    return _faded([base, *_caption_layers(captions, frame, duration, t.caption_fade, look.caption,
                                          u=scale)],
                  frame, duration, t.fade, freezes)


# --- output ------------------------------------------------------------------

def close_clip(clip: VideoClip) -> None:
    """Close a clip and the clips it is built from (CompositeVideoClip leaves them open)."""
    for child in [getattr(clip, "bg", None), *getattr(clip, "clips", ())]:
        if child is not None and child is not clip:
            close_clip(child)
    clip.close()


def write_video(clips: list[VideoClip], out: Path, *, bitrate: int | None,
                title: str | None = None) -> None:
    """Concatenate and encode to ``out`` (H.264 yuv420p, 25 fps, no audio) via a temp file."""
    write_outputs(clips, {"mp4": Path(out)}, bitrate=bitrate, gif_width=0, gif_fps=0,
                  title=title)


def _has_encoder(name: str) -> bool:
    proc = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-encoders"],
                          capture_output=True, text=True)
    return any(line.split()[1:2] == [name] for line in proc.stdout.splitlines())


def check_encoders(formats: Iterable[str], *, has_audio: bool) -> None:
    """Raise ``BuildError`` when this ffmpeg cannot write ``formats``."""
    from annai.builder import BuildError
    if "webm" in formats:
        if not _has_encoder("libvpx-vp9"):
            raise BuildError("this ffmpeg has no libvpx-vp9 encoder; drop webm from output.formats")
        if has_audio and not _has_encoder("libopus"):
            raise BuildError("this ffmpeg has no libopus encoder; drop webm from output.formats")


def transcode(src: Path, dst: Path, fmt: str, *, gif_width: int, gif_fps: int,
              has_audio: bool) -> None:
    """Transcode the finished mp4 ``src`` to ``dst`` (``webm`` or ``gif``). ``dst`` keeps its
    real extension so ffmpeg picks the muxer. Raises ``RuntimeError`` with ffmpeg's stderr tail."""
    if fmt == "webm":
        args = ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-deadline", "realtime",
                "-cpu-used", "6", "-row-mt", "1", "-tile-columns", "2",
                *(["-c:a", "libopus", "-b:a", "128k"] if has_audio else ["-an"])]
    elif fmt == "gif":
        args = ["-an", "-vf", f"fps={gif_fps},scale={gif_width}:-2:flags=lanczos,split[a][b];"
                "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a",
                "-loop", "0"]
    else:
        raise ValueError(f"cannot transcode to {fmt}")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(src), *args, str(dst)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-8:])
        raise RuntimeError(f"ffmpeg failed writing {dst.name}: {tail}")


def write_outputs(clips: list[VideoClip], outs: dict[str, Path], *, bitrate: int | None,
                  gif_width: int, gif_fps: int, audio: "AudioClip | None" = None,
                  title: str | None = None) -> None:
    """Concatenate and encode the mp4 (H.264 yuv420p, 25 fps), then transcode the other
    ``outs`` ("webm", "gif") from it. Everything is written to ``.<name>.part.<ext>`` files
    and moved into place only once all succeeded (the mp4 last); on any failure no part is
    left and the previous outputs are untouched."""
    out = Path(outs["mp4"])
    out.parent.mkdir(parents=True, exist_ok=True)
    parts = {fmt: Path(path).parent / f".{Path(path).stem}.part.{fmt}" for fmt, path in outs.items()}
    final = None
    try:
        check_encoders(outs, has_audio=audio is not None)
        sizes = list(dict.fromkeys(tuple(c.size) for c in clips))
        if len(sizes) > 1:  # "chain" would feed them to one raw writer: a garbled mp4
            raise ValueError("frame sizes differ: " + " and ".join(f"{w}x{h}" for w, h in sizes))
        final = concatenate_videoclips(clips, method="chain")
        if audio is not None:
            final = final.with_audio(audio)
        # With audio: AAC 160 kb/s 48 kHz, its temp file next to the parts (not in the cwd).
        # Without, the kwargs are exactly what they always were.
        sound = ({"audio_codec": "aac", "audio_bitrate": f"{AUDIO_BITRATE // 1000}k",
                  "audio_fps": AUDIO_FPS, "temp_audiofile_path": str(out.parent)}
                 if audio is not None else {})
        final.write_videofile(
            str(parts["mp4"]), fps=FPS, codec="libx264", audio=audio is not None,
            **sound, preset="medium",
            bitrate=f"{bitrate}" if bitrate else None,
            ffmpeg_params=[*(["-crf", "23"] if not bitrate else []),
                           "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                           *(["-metadata", f"title={title}"] if title and title.strip() else [])],
            logger=None,
        )
        for fmt in outs:
            if fmt != "mp4":
                transcode(parts["mp4"], parts[fmt], fmt, gif_width=gif_width, gif_fps=gif_fps,
                          has_audio=audio is not None)
        for fmt in outs:
            if fmt != "mp4":
                os.replace(parts[fmt], outs[fmt])
        os.replace(parts["mp4"], out)
    except BaseException:
        for part in parts.values():
            part.unlink(missing_ok=True)
        raise
    finally:
        if final is not None:
            final.close()
        for clip in clips:
            close_clip(clip)

"""Composite recorded clips with their overlay and encode the mp4 (MoviePy)."""

import math
import re
import warnings
from pathlib import Path

from annai.browser import executable
from annai.cache import clip_path, status, timeline_path
from annai.compose import caption_spans, close_clip, scene_clip, write_video
from annai.models import Scenario
from annai.render import RenderError, RenderJob, caption_html, render_all, render_dir
from annai.timeline import load_timeline

_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3}


class BuildError(Exception):
    pass


_SIZE = re.compile(r"\s*([0-9]+(?:\.[0-9]+)?)\s*([KMG])?\s*", re.IGNORECASE | re.ASCII)


def parse_size(value: str) -> int:
    match = _SIZE.fullmatch(value)
    size = 0
    if match:
        try:
            size = int(float(match.group(1)) * _UNITS.get((match.group(2) or "").upper(), 1))
        except OverflowError:  # float() gave inf
            size = 0
    if size <= 0:
        raise ValueError(f"invalid size '{value}': use e.g. 10M, 500K, 1G or bytes")
    return size


def video_bitrate(max_bytes: int, duration: float) -> int:
    return math.floor(max_bytes * 8 * 0.95 / duration)


def build(sc: Scenario, *, strict: bool = False, max_size: int | None = None) -> Path:
    states = status(sc)
    missing = [n for n, s in states.items() if s == "missing"]
    if missing:
        raise BuildError(f"missing scenes (run `annai record`): {', '.join(missing)}")
    stale = [n for n, s in states.items() if s == "stale"]
    if stale:
        msg = f"stale scenes: {', '.join(stale)}"
        if strict:
            raise BuildError(msg)
        warnings.warn(msg, stacklevel=2)

    plans = []  # (name, timeline, [(start, end, text)])
    jobs: dict[tuple[str, tuple[int, int]], RenderJob] = {}
    for name in states:
        tl = load_timeline(timeline_path(sc, name))
        if tl is None:  # status() checked this; the file changed since
            raise BuildError(f"scene {name}: timeline unreadable (run `annai record`)")
        spans = caption_spans(tl, sc.scenes.get(name))
        for _, _, text in spans:
            jobs.setdefault((text, tl.viewport), RenderJob(
                html=caption_html(text, sc.site.style, tl.viewport), file=None,
                viewport=tl.viewport, element="#wrap", transparent=True))
        plans.append((name, tl, spans))

    out = sc.root / "out" / f"{sc.name}.mp4"
    clips = []
    try:
        pngs = render_all(list(jobs.values()), render_dir(sc), executable(sc.site))
        for name, tl, spans in plans:
            captions = [(s, e, pngs[jobs[(text, tl.viewport)]]) for s, e, text in spans]
            clips.append(scene_clip(clip_path(sc, name), tl, captions, sc.site.style))
        total = sum(c.duration for c in clips)
        if max_size and total <= 0:
            raise BuildError("cannot apply --max-size: total clip duration is not positive")
        bitrate = video_bitrate(max_size, total) if max_size else None
        done, clips = clips, []  # write_video closes what it is given
        write_video(done, out, bitrate=bitrate)
    except BuildError:
        raise
    except RenderError as e:
        raise BuildError(str(e)) from e
    except (OSError, ValueError, RuntimeError) as e:
        raise BuildError(f"cannot build {out.name}: {e}") from e
    finally:
        for clip in clips:
            close_clip(clip)
    return out

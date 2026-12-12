"""Composite recorded clips with their overlay and encode the mp4 (MoviePy)."""

import math
import re
import warnings
from pathlib import Path

from annai.browser import executable
from annai.cache import (
    clip_path, compose_fingerprint, output_path, read_sidecar, recorded, status, timeline_path,
    write_manifest,
)
from annai.compose import (
    CARD_HOLD, DEFAULT_HOLD, caption_spans, close_clip, fit_image, image_clip, scene_clip, write_video,
)
from annai.models import Card, Scenario, effective_style
from annai.render import (
    RenderError, RenderJob, caption_html, card_look, render_all, render_card, render_dir, still_html,
)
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
    # Snapshot what this build is made of. The record side is the sidecar's (the clip
    # actually used), not the current fingerprint, so a stale scene stays stale.
    manifest: dict[str, dict[str, str | None]] = {}
    for name in states:
        side = read_sidecar(sc, name) if recorded(sc, name) else None
        if recorded(sc, name) and side is None:  # status() checked this; the file changed since
            raise BuildError(f"scene {name}: sidecar unreadable (run `annai record`)")
        manifest[name] = {"record": side["record_fingerprint"] if side else None,
                          "compose": compose_fingerprint(sc, name)}

    viewport = sc.viewport
    style = effective_style(sc)
    blur = (*sc.site.blur, *sc.blur)
    jobs: dict[tuple, RenderJob] = {}

    def caption_job(text: str) -> RenderJob:
        return jobs.setdefault(("caption", text, viewport), RenderJob(
            html=caption_html(text, style, viewport), file=None,
            viewport=viewport, element="#wrap", transparent=True))

    def card_job(card: Card) -> RenderJob:
        if card.html is not None:
            # Rendered as is, like an HTML still (but no blur). The cache key hashes this
            # file's bytes only: assets it loads by relative URL are not tracked.
            return RenderJob(html=None, file=card.html, viewport=viewport, element=None,
                             transparent=False)
        # The HTML embeds every input (accent, colours, font, background image and logo as
        # data URIs, the template's text), so RenderJob.key changes whenever the card would.
        return RenderJob(html=render_card(card, card_look(sc, card), viewport), file=None,
                         viewport=viewport, element=None, transparent=False)

    def still_job(still: Path) -> RenderJob | None:
        suffix = still.suffix.lower()
        if suffix in (".html", ".htm"):
            return RenderJob(html=None, file=still, viewport=viewport, element=None,
                             transparent=False, blur=blur)
        if suffix == ".svg":
            return RenderJob(html=still_html(still), file=None, viewport=viewport, element=None,
                             transparent=False, blur=blur)
        return None  # a raster image: fitted at composite time

    plans = []  # (name, kind, data)
    for name in states:
        if name in ("_intro", "_outro"):
            card = sc.intro if name == "_intro" else sc.outro
            job = jobs[("card", name)] = card_job(card)
            plans.append((name, "card", (job, card.hold or CARD_HOLD)))
        elif recorded(sc, name):
            tl = load_timeline(timeline_path(sc, name))
            if tl is None:  # status() checked this; the file changed since
                raise BuildError(f"scene {name}: timeline unreadable (run `annai record`)")
            spans = caption_spans(tl, sc.scenes[name])
            for _, _, text in spans:
                caption_job(text)
            plans.append((name, "video", (tl, spans)))
        else:
            scene = sc.scenes[name]
            hold = scene.hold if scene.hold is not None else DEFAULT_HOLD
            job = still_job(scene.still)
            if job is not None:
                jobs[("still", name)] = job
            if scene.caption:
                caption_job(scene.caption)
            plans.append((name, "still", (scene, hold, job)))

    out = output_path(sc)
    clips = []
    try:
        pngs = render_all(list(jobs.values()), render_dir(sc), executable(sc.site))
        for name, kind, data in plans:
            if kind == "card":
                job, hold = data
                clips.append(image_clip(pngs[job], hold, [], viewport))
            elif kind == "video":
                tl, spans = data
                captions = [(s, e, pngs[caption_job(text)]) for s, e, text in spans]
                clips.append(scene_clip(clip_path(sc, name), tl, captions, style))
            else:
                scene, hold, job = data
                captions = [(0.0, hold, pngs[caption_job(scene.caption)])] if scene.caption else []
                image = pngs[job] if job is not None else fit_image(scene.still, viewport)
                clips.append(image_clip(image, hold, captions, viewport))
        total = sum(c.duration for c in clips)
        if max_size and total <= 0:
            raise BuildError("cannot apply --max-size: total clip duration is not positive")
        bitrate = video_bitrate(max_size, total) if max_size else None
        done, clips = clips, []  # write_video closes what it is given
        write_video(done, out, bitrate=bitrate)
        write_manifest(sc, manifest)
    except BuildError:
        raise
    except RenderError as e:
        raise BuildError(str(e)) from e
    except Exception as e:
        raise BuildError(f"cannot build {out.name}: {type(e).__name__}: {e}") from e
    finally:
        for clip in clips:
            close_clip(clip)
    return out

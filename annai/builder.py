"""Composite recorded clips with their overlay and encode the mp4 (MoviePy)."""

import math
import re
import warnings
from pathlib import Path

from annai.browser import executable
from annai.cache import (
    clip_path, manifest_entry, output_path, recorded, status, timeline_path, write_manifest,
)
from annai.compose import caption_spans, close_clip, fit_image, image_clip, scene_clip, write_video
from annai.models import Card, Scenario, effective_style
from annai.render import (
    RenderError, RenderJob, caption_html, card_look, render_all, render_card, render_dir, still_html,
)
from annai.settings import effective_settings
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


def _size(wh) -> str:
    return f"{wh[0]}x{wh[1]}"


def video_bitrate(max_bytes: int, duration: float) -> int:
    return math.floor(max_bytes * 8 * 0.95 / duration)


def _prune_renders(cache: Path, used: set[Path]) -> None:
    """After a successful build, drop cached PNGs it did not use (old captions, cards)."""
    if not cache.is_dir():
        return
    for png in cache.glob("*.png"):
        if png not in used:
            png.unlink(missing_ok=True)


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
    # Snapshot what this build is made of: the sidecar's fingerprint and take (the clip
    # actually used), not the current fingerprint, so a stale scene stays stale. A sidecar
    # removed since status() records None, so the scene does not show ok afterwards.
    manifest = {name: manifest_entry(sc, name) for name in states}

    viewport = sc.viewport  # CSS px: what pages are laid out at
    style = effective_style(sc)
    blur = (*sc.site.blur, *sc.blur)
    # output.scale: recordings and renders are at device scale ``scale``, so every clip's
    # frames are ``frame`` px. With scale 1 the jobs, keys and sizes are what they always were.
    scale = effective_settings(sc).output.scale
    frame = (viewport[0] * scale, viewport[1] * scale)
    jobs: dict[tuple, RenderJob] = {}

    def caption_job(html: str) -> RenderJob:
        """One job per distinct page: the HTML already holds the text and the scene's look."""
        return jobs.setdefault(("caption", html, viewport, scale), RenderJob(
            html=html, file=None, viewport=viewport, element="#wrap", transparent=True,
            scale=scale))

    def card_job(card: Card) -> RenderJob:
        if card.html is not None:
            # Rendered as is, like an HTML still (but no blur). The cache key hashes this
            # file's path and bytes only: assets it loads by relative URL are not tracked.
            return RenderJob(html=None, file=card.html, viewport=viewport, element=None,
                             transparent=False, scale=scale)
        # The HTML embeds every input (accent, colours, font, background image and logo as
        # data URIs, the template's text), so RenderJob.key changes whenever the card would.
        return RenderJob(html=render_card(card, card_look(sc, card), viewport), file=None,
                         viewport=viewport, element=None, transparent=False, scale=scale)

    def still_job(still: Path) -> RenderJob | None:
        suffix = still.suffix.lower()
        if suffix in (".html", ".htm"):
            return RenderJob(html=None, file=still, viewport=viewport, element=None,
                             transparent=False, blur=blur, scale=scale)
        if suffix == ".svg":
            return RenderJob(html=still_html(still), file=None, viewport=viewport, element=None,
                             transparent=False, blur=blur, scale=scale)
        return None  # a raster image: fitted at composite time

    out = output_path(sc)
    clips = []
    try:
        # Planning reads files (timelines, stills, card templates, logos) that may have
        # changed since load, so it sits inside the try: any failure is a BuildError.
        plans = []  # (name, kind, data)
        resized = []  # recorded scenes whose timeline viewport is not the scenario's
        rescaled = []  # recorded scenes filmed at another device scale than output.scale
        looks = {name: effective_settings(sc, name) for name in states}
        for name in states:
            timing = looks[name].timing
            if name in ("_intro", "_outro"):
                card = sc.intro if name == "_intro" else sc.outro
                job = jobs[("card", name)] = card_job(card)
                plans.append((name, "card", (job, card.hold or timing.card_hold)))
            elif recorded(sc, name):
                tl = load_timeline(timeline_path(sc, name))
                if tl is None:  # status() checked this; the file changed since
                    raise BuildError(f"scene {name}: timeline unreadable (run `annai record`)")
                if tuple(tl.viewport) != tuple(viewport):
                    resized.append((name, tl.viewport))
                elif tl.scale != scale:
                    rescaled.append((name, tl.scale))
                spans = [(start, end, caption_html(text, style, viewport, looks[name].caption))
                         for start, end, text in caption_spans(tl, sc.scenes[name])]
                for _, _, page in spans:
                    caption_job(page)
                plans.append((name, "video", (tl, spans)))
            else:
                scene = sc.scenes[name]
                hold = scene.hold if scene.hold is not None else timing.still_hold
                job = still_job(scene.still)
                if job is not None:
                    jobs[("still", name)] = job
                page = (caption_html(scene.caption, style, viewport, looks[name].caption)
                        if scene.caption else None)
                if page is not None:
                    caption_job(page)
                plans.append((name, "still", (scene, hold, job, page)))
        if resized:
            # Even when not --strict: frames of another size cannot be concatenated (the
            # writer would produce a short, garbled mp4), and resizing would misplace the
            # overlay drawn from timeline coordinates.
            found = ", ".join(f"{n} ({_size(vp)})" for n, vp in resized)
            raise BuildError(
                f"scenes recorded at another size than the scenario viewport {_size(viewport)}: "
                f"{found}. Re-record them: annai record {sc.path.name} "
                f"{' '.join(n for n, _ in resized)}")
        if rescaled:
            # Before Chromium starts: the overlay would be drawn at the wrong scale.
            found = ", ".join(f"{n} (scale {was})" for n, was in rescaled)
            raise BuildError(
                f"scenes recorded at another scale than output.scale {scale}: {found}. "
                f"Re-record them: annai record {sc.path.name} {' '.join(n for n, _ in rescaled)}")
        pngs = render_all(list(jobs.values()), render_dir(sc), executable(sc.site))
        for name, kind, data in plans:
            if kind == "card":
                job, hold = data
                clips.append(image_clip(pngs[job], hold, [], frame, looks[name], scale=scale))
            elif kind == "video":
                tl, spans = data
                captions = [(s, e, pngs[caption_job(page)]) for s, e, page in spans]
                clip = scene_clip(clip_path(sc, name), tl, captions, style, looks[name])
                clips.append(clip)
                if tuple(clip.size) != frame:
                    expected = (f"scenario viewport is {_size(viewport)}" if scale == 1 else
                                f"expected {_size(frame)} (viewport {_size(viewport)} at scale {scale})")
                    raise BuildError(
                        f"scene {name}: clip frames are {_size(clip.size)}, {expected}. "
                        f"Re-record it: annai record {sc.path.name} {name}")
            else:
                scene, hold, job, page = data
                captions = [(0.0, hold, pngs[caption_job(page)])] if page is not None else []
                image = pngs[job] if job is not None else fit_image(scene.still, frame)
                clips.append(image_clip(image, hold, captions, frame, looks[name], scale=scale))
        total = sum(c.duration for c in clips)
        if max_size and total <= 0:
            raise BuildError("cannot apply --max-size: total clip duration is not positive")
        bitrate = video_bitrate(max_size, total) if max_size else None
        done, clips = clips, []  # write_video closes what it is given
        write_video(done, out, bitrate=bitrate)
        write_manifest(sc, manifest, max_size=max_size)
        _prune_renders(render_dir(sc), set(pngs.values()))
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

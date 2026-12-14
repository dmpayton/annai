"""Composite recorded clips with their overlay and encode the mp4 (MoviePy), plus webm and gif."""

import math
import re
import warnings
from pathlib import Path

import numpy as np
from PIL import Image

from annai.audio import (
    AUDIO_BITRATE, VOICE_PAD, WARN_FREEZE, Freeze, calm_frames, close_audio, extra, mapped, mix,
    music_track, overrun_warning, plan_file_voice, voice_duration, voice_track,
)
from annai.browser import executable
from annai.cache import (
    clip_path, manifest_entry, output_path, output_paths, recorded, status, timeline_path,
    write_manifest,
)
from annai.compose import (
    FrameSizeError, StageInputs, caption_array, caption_spans, clip_duration, close_clip, fit_image,
    image_clip, scene_clip, write_outputs, write_video,
)
from annai.models import Card, Scenario, Scene, effective_style
from annai.render import (
    RenderError, RenderJob, caption_html, card_look, render_all, render_card, render_dir,
    safe_accent, still_html,
)
from annai.settings import effective_settings, gif_size_for, scene_voice
from annai.sprites import parse_color
from annai.stage import (
    draws_frame, frame_html, full_canvas, layout, scene_plan, upscale_warning, url_segments,
)
from annai.timeline import load_timeline, timeline_tail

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


MIN_VIDEO_BPS = 100_000  # with audio, --max-size must leave the video more than this


def video_bitrate(max_bytes: int, duration: float, audio_bps: int = 0) -> int:
    """The video bitrate that fits ``max_bytes`` (5% for the container), after the audio
    track's ``audio_bps``."""
    bps = math.floor(max_bytes * 8 * 0.95 / duration) - audio_bps
    if audio_bps and bps <= MIN_VIDEO_BPS:
        raise BuildError("--max-size too small for the audio track")
    return bps


def _prune_renders(cache: Path, used: set[Path]) -> None:
    """After a successful build, drop cached PNGs it did not use (old captions, cards)."""
    if not cache.is_dir():
        return
    for png in cache.glob("*.png"):
        if png not in used:
            png.unlink(missing_ok=True)


def _exact(png: Path, size: tuple[int, int]) -> Path | np.ndarray:
    """A rendered card at exactly ``size``: the PNG itself when it already is (as with
    defaults), else resized (a fractional UI scale can leave Chromium's PNG a pixel off)."""
    with Image.open(png) as img:
        if img.size == size:
            return png
        rgb = img.convert("RGB").resize(size, Image.LANCZOS)
    return np.asarray(rgb, dtype=np.uint8).copy()


def _canvas_array(png: Path, size: tuple[int, int]) -> np.ndarray:
    """A rendered frame as an RGB array of exactly ``size`` (resized when a pixel off)."""
    with Image.open(png) as img:
        rgb = img.convert("RGB")
    if rgb.size != size:
        rgb = rgb.resize(size, Image.LANCZOS)
    arr = np.asarray(rgb, dtype=np.uint8).copy()
    arr.flags.writeable = False  # shared by every stage that shows this URL text
    return arr


def _may_zoom(look, scene) -> bool:
    """Whether a scene can have a camera: automatic zoom on, or a step with a zoom."""
    return look.zoom.auto or any(step.zoom_value is not None for step in scene.steps)


def _step_hold(scene: Scene, index: int) -> float | None:
    """The ``hold`` step ``index`` (1-based) already has: its ``hold:`` key, or a hold step's."""
    step = scene.steps[index - 1]
    if step.hold is not None:
        return step.hold
    return step.arg if step.verb == "hold" else None


def _voiced_hold(hold: float, fade: float, voice: float) -> float:
    """A card's or still's hold, long enough for its voice (spec 9.3): no freeze, no warning."""
    return max(hold, fade + voice + VOICE_PAD + fade)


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
    video_look = effective_settings(sc)
    scale = video_look.output.scale
    frame = (viewport[0] * scale, viewport[1] * scale)  # the page: every recording's frame size
    # The canvas (output.size / aspect) and where the page sits on it, video-wide. Cards and
    # captions are canvas-space: they render at the canvas CSS size with device scale u.
    try:
        geo = layout(video_look, viewport, scale)
    except ValueError as e:
        raise BuildError(str(e)) from None
    u = geo.u
    canvas_css = (round(geo.canvas[0] / u), round(geo.canvas[1] / u))
    upscaled = upscale_warning(geo, scale)
    if upscaled:
        warnings.warn(upscaled, stacklevel=2)
    jobs: dict[tuple, RenderJob] = {}
    frame_look = video_look.frame
    # The frame PNG (background, window, title bar, URL text): only when something shows
    # around the page. Without it a staged page sits on black, as before.
    framed = draws_frame(video_look, viewport)

    def frame_job(text: str | None) -> RenderJob:
        """One job per distinct URL text: opaque, full canvas, device scale u."""
        key = ("frame", text)
        if key not in jobs:  # the HTML inlines the background image: build it once
            jobs[key] = RenderJob(html=frame_html(geo, frame_look, text), file=None,
                                  viewport=canvas_css, element=None, transparent=False, scale=u)
        return jobs[key]

    def segments(name: str, tl) -> list[tuple[float, str | None]]:
        if not framed:
            return []
        out = url_segments(sc, name, tl)
        for _, text in out:
            frame_job(text)
        return out

    # Whether every clip goes through the stage, decided once per build after planning: the
    # canvas is shared, so one zoomed scene stages them all (one layer order, decision D10).
    forced = False
    scene_plans: dict[str, tuple] = {}  # recorded scene -> (overlay plan, camera rects)

    def stage_for(segs: list[tuple[float, str | None]], pngs,
                  name: str | None = None) -> StageInputs:
        plan, rects = scene_plans.get(name, (None, None))
        return StageInputs(geo=geo, backgrounds=tuple((t, frames[pngs[frame_job(text)]])
                                                      for t, text in segs),
                           force_staged=forced, plan=plan, rects=rects)

    frames: dict[Path, np.ndarray] = {}

    def caption_job(html: str) -> RenderJob:
        """One job per distinct page: the HTML already holds the text and the scene's look."""
        return jobs.setdefault(("caption", html, canvas_css, u), RenderJob(
            html=html, file=None, viewport=canvas_css, element="#wrap", transparent=True,
            scale=u))

    def card_job(card: Card) -> RenderJob:
        if card.html is not None:
            # Rendered as is, like an HTML still (but no blur). The cache key hashes this
            # file's path and bytes only: assets it loads by relative URL are not tracked.
            return RenderJob(html=None, file=card.html, viewport=canvas_css, element=None,
                             transparent=False, scale=u)
        # The HTML embeds every input (accent, colours, font, background image and logo as
        # data URIs, the template's text), so RenderJob.key changes whenever the card would.
        return RenderJob(html=render_card(card, card_look(sc, card), canvas_css), file=None,
                         viewport=canvas_css, element=None, transparent=False, scale=u)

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
    audio = None
    voices = []  # voice tracks; closed with ``audio`` once mixed, else on their own
    try:
        # Planning reads files (timelines, stills, card templates, logos) that may have
        # changed since load, so it sits inside the try: any failure is a BuildError.
        plans = []  # (name, kind, data)
        resized = []  # recorded scenes whose timeline viewport is not the scenario's
        rescaled = []  # recorded scenes filmed at another device scale than output.scale
        looks = {name: effective_settings(sc, name) for name in states}
        # Each scene's and card's voice (its own, else audio.voice) and the file lengths,
        # read with the file closed at once.
        voice_of = {name: scene_voice(sc, name) for name in states}
        for name, voice in voice_of.items():
            if voice == "captions":  # rejected at load until audio.tts exists
                raise BuildError(f"scene {name}: voice: 'captions' needs audio.tts")
        seconds = {name: voice_duration(v) for name, v in voice_of.items() if isinstance(v, Path)}
        for name in states:
            timing = looks[name].timing
            if name in ("_intro", "_outro"):
                card = sc.intro if name == "_intro" else sc.outro
                job = jobs[("card", name)] = card_job(card)
                hold = card.hold or timing.card_hold
                if name in seconds:
                    hold = _voiced_hold(hold, timing.fade, seconds[name])
                plans.append((name, "card", (job, hold)))
            elif recorded(sc, name):
                tl = load_timeline(timeline_path(sc, name))
                if tl is None:  # status() checked this; the file changed since
                    raise BuildError(f"scene {name}: timeline unreadable (run `annai record`)")
                if tuple(tl.viewport) != tuple(viewport):
                    resized.append((name, tl.viewport))
                elif tl.scale != scale:
                    rescaled.append((name, tl.scale))
                spans = [(start, end, caption_html(text, style, canvas_css, looks[name].caption))
                         for start, end, text in caption_spans(tl, sc.scenes[name])]
                for _, _, page in spans:
                    caption_job(page)
                plans.append((name, "video", (tl, spans, segments(name, tl))))
            else:
                scene = sc.scenes[name]
                hold = scene.hold if scene.hold is not None else timing.still_hold
                if name in seconds:
                    hold = _voiced_hold(hold, timing.fade, seconds[name])
                job = still_job(scene.still)
                if job is not None:
                    jobs[("still", name)] = job
                page = (caption_html(scene.caption, style, canvas_css, looks[name].caption)
                        if scene.caption else None)
                if page is not None:
                    caption_job(page)
                plans.append((name, "still", (scene, hold, job, page, segments(name, None))))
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
        for key, job in jobs.items():
            if key[0] == "frame" and pngs[job] not in frames:
                frames[pngs[job]] = _canvas_array(pngs[job], geo.canvas)
        # The overlay plan and camera of every scene that may zoom or has a voice, over what is
        # filmed (the timeline cut to the recording's end, as scene_clip cuts it). Other scenes
        # have no camera: scene_clip plans them itself, so a build without zoom or voice reads
        # nothing more. A voiced scene's freezes are planned on the same plan, at calm frames,
        # against the timeline's own tail (never the current settle: spec 9.3).
        accent = parse_color(safe_accent(style))
        freezes: dict[str, list[Freeze]] = {}
        voice_at: dict[str, float] = {}  # voiced scene or card -> voice start, source time
        for name, kind, data in plans:
            if kind != "video":
                if name in seconds:
                    voice_at[name] = looks[name].timing.fade
                continue
            if name not in seconds and not _may_zoom(looks[name], sc.scenes[name]):
                continue
            tl, spans, _ = data
            end = min(tl.end, clip_duration(clip_path(sc, name)))
            if end <= tl.start:
                continue  # scene_clip reports it
            arrays = [(s, e, caption_array(pngs[caption_job(page)])) for s, e, page in spans]
            plan, rects = scene_plans[name] = scene_plan(
                tl.model_copy(update={"end": end}), sc.scenes[name], arrays, looks[name], accent,
                geo)
            if name not in seconds:
                continue
            length = end - tl.start
            freezes[name], voice_at[name] = plan_file_voice(
                length, timeline_tail(tl), looks[name].timing.fade, seconds[name],
                calm_frames(plan, rects, length))
            if extra(freezes[name]) > WARN_FREEZE:
                scene = sc.scenes[name]
                last = len(scene.steps)  # a file voice's freezes are the last step's to fix
                warnings.warn(overrun_warning(name, last, extra(freezes[name]),
                                              _step_hold(scene, last)), UserWarning, stacklevel=2)
        forced = not geo.passthrough or any(r is not None for _, r in scene_plans.values())
        card_stage = StageInputs(geo=full_canvas(geo), force_staged=forced)
        voice_spans = []  # (start, end) in the video, for ducking
        for name, kind, data in plans:
            offset = sum(c.duration for c in clips)
            if name in voice_at:
                start = offset + mapped(voice_at[name], freezes.get(name, []))
                voices.append(voice_track(voice_of[name], start, video_look.audio.voice_volume))
                voice_spans.append((start, start + seconds[name]))
            if kind == "card":
                job, hold = data
                clips.append(image_clip(_exact(pngs[job], geo.canvas), hold, [], geo.canvas,
                                        looks[name], card_stage, scale=u))
            elif kind == "video":
                tl, spans, segs = data
                captions = [(s, e, pngs[caption_job(page)]) for s, e, page in spans]

                def wrong_size(got) -> BuildError:
                    expected = (f"scenario viewport is {_size(viewport)}" if scale == 1 else
                                f"expected {_size(frame)} (viewport {_size(viewport)} at scale {scale})")
                    return BuildError(
                        f"scene {name}: clip frames are {_size(got)}, {expected}. "
                        f"Re-record it: annai record {sc.path.name} {name}")

                # Only voiced scenes take freezes: every other call is as before.
                frozen = {"freezes": freezes[name]} if freezes.get(name) else {}
                try:
                    clip = scene_clip(clip_path(sc, name), tl, captions, style, looks[name],
                                      stage_for(segs, pngs, name), **frozen)
                except FrameSizeError as e:  # staged: checked against the page before drawing
                    raise wrong_size(e.size) from None
                clips.append(clip)
                if tuple(clip.size) != geo.canvas:  # pass-through: the canvas is the page
                    raise wrong_size(clip.size)
            else:
                scene, hold, job, page, segs = data
                captions = [(0.0, hold, pngs[caption_job(page)])] if page is not None else []
                image = pngs[job] if job is not None else fit_image(scene.still, frame)
                clips.append(image_clip(image, hold, captions, frame, looks[name],
                                        stage_for(segs, pngs), scale=u))
        total = sum(c.duration for c in clips)
        if max_size and total <= 0:
            raise BuildError("cannot apply --max-size: total clip duration is not positive")
        # The soundtrack: music under the whole video, ducked under the voices.
        audio = mix([music_track(video_look.audio, total, voice_spans), *voices], total)
        voices = []  # closed with the mix
        bitrate = (video_bitrate(max_size, total, AUDIO_BITRATE if audio is not None else 0)
                   if max_size else None)
        done, clips = clips, []  # write_video closes what it is given
        formats = list(video_look.output.formats)
        if formats == ["mp4"] and audio is None:
            write_video(done, out, bitrate=bitrate)
        else:
            gif_width, gif_fps = gif_size_for(video_look.output, geo.canvas[0])
            write_outputs(done, output_paths(sc, formats), bitrate=bitrate,
                          gif_width=gif_width, gif_fps=gif_fps, audio=audio)
        write_manifest(sc, manifest, max_size=max_size, outputs=formats)
        for fmt, stale_out in output_paths(sc, ("webm", "gif")).items():
            if fmt not in formats:  # an earlier build's output that is no longer wanted
                stale_out.unlink(missing_ok=True)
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
        close_audio(audio)
        for track in voices:
            close_audio(track)
    return out

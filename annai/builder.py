"""Composite recorded clips with their overlay and encode the mp4 (MoviePy), plus webm and gif."""

import math
import re
import time
import warnings
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image

from annai.audio import (
    AUDIO_BITRATE, PART_SUFFIX, TTS_TIMEOUT, VOICE_PAD, WARN_FREEZE, Freeze, TTSError, calm_frames,
    close_audio, extra, mapped, mix, music_track, overrun_warning, plan_caption_voice,
    plan_file_voice, speak, tts_command, voice_duration, voice_track,
)
from annai.browser import executable
from annai.cache import (
    clip_path, manifest_entry, MigrationError, migrate, output_path, output_paths, recorded, scene_captioned, status,
    timeline_path, voice_dir, write_manifest,
)
from annai.compose import (
    FrameSizeError, StageInputs, caption_array, caption_spans, clip_duration, close_clip,
    fill_image, fit_image, image_clip, scene_clip, write_outputs, write_video,
)
from annai.devices import (
    MARKUP_STILLS, device_viewport, is_email, is_touch, page_viewport, scene_device, top_strips,
)
from annai.languages import tag_slug
from annai.mail import MailError, email_view
from annai.models import Card, Scenario, Scene, effective_style
from annai.render import (
    CAPTION_SHADOW, RenderError, RenderJob, caption_html, card_look, render_all, render_card,
    render_dir, safe_accent, still_html,
)
from annai.say import respell
from annai.settings import FrameLook, Settings, effective_settings, gif_size_for, scene_voice
from annai.sms import sms_html, sms_status
from annai.sprites import parse_color
from annai.stage import (
    Geometry, address_segments, caption_line_box, device_html, draws_frame, frame_html,
    full_canvas, layout, mail_header_height, mail_html, scene_plan, upscale_warning, url_segments,
)
from annai.timeline import load_timeline, timeline_tail
from annai.voices import TtsPreset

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


def _lang_flag(sc: Scenario) -> str:
    """`` --lang <tag>`` for a re-record hint when the scenario has languages, else nothing."""
    return f" --lang {tag_slug(sc.lang)}" if sc.lang else ""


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


def _prune_renders(cache: Path, used: set[Path], pattern: str = "*.png") -> None:
    """After a successful build, drop cached files it did not use: PNGs (old captions,
    cards), or with ``pattern="*.wav"`` spoken captions. A TTS part file goes only once it is
    older than any call can last (a crashed build's): younger, a parallel build is writing it."""
    if not cache.is_dir():
        return
    stale = time.time() - 2 * TTS_TIMEOUT
    for png in cache.glob(pattern):
        if png in used:
            continue
        try:
            if png.name.endswith(PART_SUFFIX) and png.stat().st_mtime > stale:
                continue
        except FileNotFoundError:  # renamed or removed by that other build meanwhile
            continue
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


def _step_at(tl, scene: Scene, at: float) -> int:
    """The step (1-based) whose window holds clip time ``at``: the last one started by then.
    Only steps the scenario still has count (a stale timeline may log more); none: the last."""
    steps = [i for i, t in tl.steps
             if 1 <= i <= len(scene.steps) and t - tl.start <= at + 1e-9]
    return steps[-1] if steps else len(scene.steps)


def _voiced_hold(hold: float, fade: float, voice: float) -> float:
    """A card's or still's hold, long enough for its voice (spec 9.3): no freeze, no warning."""
    return max(hold, fade + voice + VOICE_PAD + fade)


def scene_geometry(sc: Scenario, name: str, look: Settings, video_geo: Geometry,
                   header: dict[str, str] | None = None,
                   caption_height: float | None = None) -> Geometry:
    """Where scene ``name`` (``look``: its settings) goes on the canvas. Cards and desktop
    scenes share ``video_geo``; a desktop email scene has its mail window (``look`` says
    so), its header block as tall as ``header`` needs (the scene's header as ``email_view``
    gives it: required for a desktop email scene). A touch scene's screen is its device
    viewport less its bars (``devices.top_strips``: the status bar, then a web scene's
    address bar or an email scene's header strip), which leave the page its
    ``page_viewport``; a raster still has no bars and its screen is the image's own px size,
    the page then being the screen as shown (the image is filled to it, never resized
    again). A framed scene with a caption (``cache.scene_captioned``: hook captions count) is fitted clear
    of the caption band, a desktop one in its own geometry. The canvas and ``u`` stay the
    scenario's. ``caption_height``: the measured box of the scene's tallest caption in CSS
    px, for the band of a caption that wraps to more than one line. Raises ValueError (no room for the
    page) or OSError (an unreadable image)."""
    if name in ("_intro", "_outro"):
        return video_geo
    scale = look.output.scale
    scene = sc.scenes[name]
    captioned = scene_captioned(sc, name, look)  # framed and captioned (hooks too)
    if not is_touch(scene_device(sc, name)):
        if not is_email(scene):
            return (layout(look, sc.viewport, scale, captioned=True, caption_height=caption_height)
                    if captioned else video_geo)
        return layout(look, sc.viewport, scale, mail_header=mail_header_height(header),
                      captioned=captioned, caption_height=caption_height)
    if is_email(scene) or scene.still is None or scene.still.suffix.lower() in MARKUP_STILLS:
        return layout(look, sc.viewport, scale, screen=device_viewport(sc, name),
                      strips=top_strips(sc, name), captioned=captioned,
                      caption_height=caption_height)
    with Image.open(scene.still) as img:
        size = img.size
    geo = layout(look, sc.viewport, scale, screen=size, captioned=captioned,
                 caption_height=caption_height)
    return replace(geo, page=(geo.content[2], geo.content[3]))


def side_width(geo: Geometry) -> int | None:
    """The caption's max width in CSS px beside a phone (``geo.caption_side``), else None."""
    return int(geo.caption_side / geo.u) if geo.caption_side else None


def build(sc: Scenario, *, strict: bool = False, max_size: int | None = None) -> Path:
    tts = effective_settings(sc).audio.tts
    if isinstance(tts, TtsPreset) and tts.missing:  # loaded without fetch_voices
        raise BuildError(f"voice {tts.spec} is not installed "
                         f"(run: annai voices --get {tts.get_name})")
    try:
        migrate(sc)
    except MigrationError as exc:
        raise BuildError(str(exc)) from exc
    states = status(sc)
    missing = [n for n, s in states.items() if s == "missing"]
    if missing:
        raise BuildError(f"missing scenes (run `annai record{_lang_flag(sc)}`): {', '.join(missing)}")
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
    warned = {upscaled}  # each distinct upscale message once (touch geometries add theirs)
    jobs: dict[tuple, RenderJob] = {}
    frame_look = video_look.frame
    # The frame PNG (background, window, title bar, URL text): only when something shows
    # around the page. Without it a staged page sits on black, as before.
    framed = draws_frame(video_look, viewport)

    def frame_job(g: Geometry, look: FrameLook, text: str | None,
                  header: tuple[tuple[str, str], ...] | None = None,
                  status: tuple[str, str] | None = None) -> tuple:
        """The key of the frame job for geometry ``g``, frame look ``look``, URL text,
        email header (sorted ``(key, value)`` pairs, None: not an email) and status bar
        colours (an SMS scene's, None: the theme's): one job (one PNG) per distinct set.
        Opaque, full canvas, device scale u. A device geometry draws its body and bars
        (``device_html``: ``text`` is the address bar's host, ``header`` the email header
        strip's), a desktop email the mail window (``mail_html``), any other the desktop
        frame."""
        key = ("frame", g, look, text, header, status)
        if key not in jobs:  # the HTML inlines the background image: build it once
            shown = dict(header) if header is not None else None
            if g.device is not None:
                page = device_html(g, look, shown, host=text, status=status)
            elif shown is not None:
                page = mail_html(g, look, shown)
            else:
                page = frame_html(g, look, text)
            jobs[key] = RenderJob(html=page, file=None, viewport=canvas_css, element=None,
                                  transparent=False, scale=u)
        return key

    def segments(name: str, tl, g: Geometry, look: Settings,
                 header: tuple[tuple[str, str], ...] | None = None,
                 status: tuple[str, str] | None = None) -> list[tuple[float, tuple]]:
        """The scene's frame backgrounds: ``(start time, frame job key)``. A touch web
        scene has one per address bar host; another touch scene or an email scene
        (``header``) one, its device (its status bar in ``status`` colours when given) or
        mail window; a desktop scene one per URL text when framed."""
        if g.device is not None and any(kind == "address" for kind, _ in g.strips):
            return [(t, frame_job(g, look.frame, text))
                    for t, text in address_segments(sc, name, tl)]
        if g.device is not None or header is not None:
            return [(0.0, frame_job(g, look.frame, None, header, status))]
        if not framed:
            return []
        return [(t, frame_job(g, frame_look, text)) for t, text in url_segments(sc, name, tl)]

    # Whether every clip goes through the stage, decided once per build after planning: the
    # canvas is shared, so one zoomed scene stages them all (one layer order, decision D10).
    forced = False
    scene_plans: dict[str, tuple] = {}  # recorded scene -> (overlay plan, camera rects)

    def stage_for(segs: list[tuple[float, tuple]], pngs, g: Geometry,
                  name: str | None = None) -> StageInputs:
        plan, rects = scene_plans.get(name, (None, None))
        return StageInputs(geo=g, backgrounds=tuple((t, frames[pngs[jobs[key]]])
                                                    for t, key in segs),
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

    def still_job(still: Path, at: tuple[int, int]) -> RenderJob | None:
        """An HTML or SVG still's job, rendered at the CSS viewport ``at`` (the scenario's,
        or a touch scene's device viewport)."""
        suffix = still.suffix.lower()
        if suffix in (".html", ".htm"):
            return RenderJob(html=None, file=still, viewport=at, element=None,
                             transparent=False, blur=blur, scale=scale)
        if suffix == ".svg":
            return RenderJob(html=still_html(still), file=None, viewport=at, element=None,
                             transparent=False, blur=blur, scale=scale)
        return None  # a raster image: fitted (filled on a touch device) at composite time

    def caption_pages(name: str, look: Settings) -> list[str]:
        """The caption pages of scene ``name`` (hook captions included), as the build renders
        them, so the PNGs measured here are the ones composed later."""
        scene = sc.scenes[name]
        if recorded(sc, name):
            tl = load_timeline(timeline_path(sc, name))
            texts = [text for _, _, text in caption_spans(tl, scene)] if tl is not None else []
        else:
            texts = [scene.caption] if scene.caption else []
        return sorted({caption_html(text, style, canvas_css, look.caption)
                       for text in dict.fromkeys(texts) if text.strip()})

    def caption_boxes(pending: dict[str, list[str]],
                      boxed: dict[str, Settings]) -> dict[str, float | None]:
        """Each scene's tallest caption box in CSS px when it is taller than the one-line
        box of its look (+1 px for rounding), else None. All scenes' captions are rendered in
        one ``render_all`` (one Chromium launch on a cold cache, none when cached; the PNGs
        are reused by the compose step), the height read from the PNG less the shadow
        padding. A custom ``caption_template`` is judged by its measured box, not by a line
        count: any box taller than one built-in line moves the band."""
        made = render_all([caption_job(page) for pages in pending.values() for page in pages],
                          render_dir(sc), executable(sc.site))
        heights: dict[str, float | None] = {}
        for name, pages in pending.items():
            tallest = 0.0
            for page in pages:
                with Image.open(made[caption_job(page)]) as img:
                    tallest = max(tallest, img.height / u - 2 * CAPTION_SHADOW)
            heights[name] = tallest if tallest > caption_line_box(boxed[name].caption) + 1 else None
        return heights

    out = output_path(sc)
    clips = []
    audio = None
    voices = []  # voice tracks; closed with ``audio`` once mixed, else on their own
    try:
        # Planning reads files (timelines, stills, card templates, logos) that may have
        # changed since load, so it sits inside the try: any failure is a BuildError.
        plans = []  # (name, kind, data)
        resized = []  # recorded scenes whose timeline viewport is not their page viewport
        rescaled = []  # recorded scenes filmed at another device scale than output.scale
        redevice = []  # recorded scenes filmed on another device (at the same viewport)
        looks = {name: effective_settings(sc, name) for name in states}
        geos: dict[str, Geometry] = {}  # each scene's geometry: the video's, or its device's
        # email scene -> (its header as sorted pairs, the .eml body or None for an HTML still)
        mails: dict[str, tuple[tuple[tuple[str, str], ...], str | None]] = {}
        headers: dict[str, dict[str, str] | None] = {}  # scenes whose band may need measuring
        for name in states:
            try:
                header = None
                if name in sc.scenes and is_email(sc.scenes[name]):
                    header, body = email_view(sc, name)
                    mails[name] = (tuple(sorted(header.items())), body)
                geos[name] = scene_geometry(sc, name, looks[name], geo, header)
                if (not geos[name].caption_side and looks[name].frame.window != "none"
                        and scene_captioned(sc, name, looks[name])):
                    headers[name] = header  # a candidate for the measured caption band
            except (ValueError, MailError, OSError) as e:  # OSError: an unreadable image
                raise BuildError(f"scene {name}: {e}") from None
        # The caption band holds the scene's tallest caption: measure the rendered boxes (the
        # real wrapping) of every candidate in one render, and lay a scene out again only when
        # its box is taller than one line. This starts Chromium (on a cold cache) during
        # planning, before the cheaper checks below.
        pages = {name: caption_pages(name, looks[name]) for name in headers}
        pages = {name: texts for name, texts in pages.items() if texts}
        if pages:
            heights = caption_boxes(pages, looks)
            for name, height in heights.items():
                if height is not None:
                    try:
                        geos[name] = scene_geometry(sc, name, looks[name], geo, headers[name],
                                                    height)
                    except (ValueError, MailError, OSError) as e:
                        raise BuildError(f"scene {name}: {e}") from None
        for name in states:
            g = geos[name]
            source = sc.scenes[name].still if name in sc.scenes else None
            filmed = name in sc.scenes and (source is None or name in mails
                                            or source.suffix.lower() in MARKUP_STILLS)
            if g is not geo and filmed:  # a raster still's page is never upscaled
                upscaled = upscale_warning(g, scale)
                if upscaled and upscaled not in warned:
                    warned.add(upscaled)
                    warnings.warn(upscaled, stacklevel=2)
        # Each scene's and card's voice (its own, else audio.voice) and the file lengths,
        # read with the file closed at once.
        voice_of = {name: scene_voice(sc, name) for name in states}
        tts = video_look.audio.tts
        for name, voice in voice_of.items():
            if voice == "captions" and tts is None:  # rejected at load; the scenario changed
                raise BuildError(f"scene {name}: voice: 'captions' needs audio.tts")
        seconds = {name: voice_duration(v) for name, v in voice_of.items() if isinstance(v, Path)}
        spoken: dict[str, tuple[Path, float]] = {}  # caption text -> (wav, seconds)
        tts_argv, tts_ident = tts_command(tts) if tts is not None and any(
            v == "captions" for v in voice_of.values()) else ([], None)

        def say(text: str) -> tuple[Path, float]:
            """A caption spoken by ``audio.tts`` (cached), once per distinct text per build."""
            if text not in spoken:
                wav = speak(tts_argv, respell(" ".join(text.split()), video_look.audio.say),
                            voice_dir(sc), ident=tts_ident)
                spoken[text] = (wav, voice_duration(wav))
            return spoken[text]

        said: dict[str, list[tuple[float, float, str]]] = {}  # scene -> the captions it speaks
        # voiced scene or card -> its voice segments: (file, start in the clip's OUTPUT time,
        # seconds). Starts are final: freezes are already counted in.
        parts: dict[str, list[tuple[Path, float, float]]] = {}
        for name in states:
            timing = looks[name].timing
            if name in ("_intro", "_outro"):
                card = sc.intro if name == "_intro" else sc.outro
                job = jobs[("card", name)] = card_job(card)
                hold = card.hold or timing.card_hold
                if name in seconds:  # a card has no captions: ``captions`` leaves it silent
                    hold = _voiced_hold(hold, timing.fade, seconds[name])
                    parts[name] = [(voice_of[name], timing.fade, seconds[name])]
                plans.append((name, "card", (job, hold)))
            elif recorded(sc, name):
                tl = load_timeline(timeline_path(sc, name))
                if tl is None:  # status() checked this; the file changed since
                    raise BuildError(f"scene {name}: timeline unreadable (run `annai record{_lang_flag(sc)}`)")
                if tuple(tl.viewport) != tuple(page_viewport(sc, name)):
                    resized.append((name, tl.viewport))
                elif tl.device != scene_device(sc, name):
                    redevice.append((name, tl.device))
                elif tl.scale != scale:
                    rescaled.append((name, tl.scale))
                texts = caption_spans(tl, sc.scenes[name])
                spans = [(start, end, caption_html(text, style, canvas_css, looks[name].caption,
                                                   side_width(geos[name])))
                         for start, end, text in texts]
                texts = [span for span in texts if span[2].strip()]  # whitespace: nothing to say
                if voice_of[name] == "captions" and texts:
                    said[name] = texts
                    for _, _, text in texts:  # before the main render: a failure is quick
                        say(text)
                for _, _, page in spans:
                    caption_job(page)
                plans.append((name, "video",
                              (tl, spans, segments(name, tl, geos[name], looks[name]))))
            else:
                scene = sc.scenes[name]
                hold = scene.hold if scene.hold is not None else timing.still_hold
                if name in seconds:
                    hold = _voiced_hold(hold, timing.fade, seconds[name])
                    parts[name] = [(voice_of[name], timing.fade, seconds[name])]
                elif voice_of[name] == "captions" and scene.caption and scene.caption.strip():
                    wav, length = say(scene.caption)
                    hold = _voiced_hold(hold, timing.fade, length)
                    parts[name] = [(wav, timing.fade, length)]
                header, status_colors = None, None
                if scene.sms is not None:  # annai's own page: offline, no blur
                    job = RenderJob(html=sms_html(sc, name), file=None,
                                    viewport=page_viewport(sc, name), element=None,
                                    transparent=False, scale=scale, offline=True,
                                    label=f"scene {name}")
                    status_colors = sms_status(sc, name)
                elif name in mails:  # untrusted HTML: rendered offline, under its header
                    header, body = mails[name]
                    job = RenderJob(
                        html=body, file=None if body is not None else scene.still,
                        viewport=page_viewport(sc, name),
                        element=None, transparent=False, blur=blur, scale=scale, offline=True,
                        label=f"scene {name}")
                else:
                    job = still_job(scene.still, page_viewport(sc, name))
                if job is not None:
                    jobs[("still", name)] = job
                page = (caption_html(scene.caption, style, canvas_css, looks[name].caption,
                                     side_width(geos[name]))
                        if scene.caption else None)
                if page is not None:
                    caption_job(page)
                plans.append((name, "still", (scene, hold, job, page,
                                              segments(name, None, geos[name], looks[name],
                                                       header, status_colors))))
        if resized:
            # Even when not --strict: frames of another size cannot be concatenated (the
            # writer would produce a short, garbled mp4), and resizing would misplace the
            # overlay drawn from timeline coordinates.
            # A touch scene's entry names its device and page viewport (the screen less
            # its bars); the wording names the scenario viewport whenever a desktop scene is
            # listed (as it always did).
            touch = {n: scene_device(sc, n) for n, _ in resized
                     if is_touch(scene_device(sc, n))}
            found = ", ".join(
                f"{n} ({_size(vp)}; {touch[n]} page {_size(page_viewport(sc, n))})"
                if n in touch else f"{n} ({_size(vp)})" for n, vp in resized)
            against = ("their device page viewport" if len(touch) == len(resized)
                       else f"the scenario viewport {_size(viewport)}")
            raise BuildError(
                f"scenes recorded at another size than {against}: "
                f"{found}. Re-record them: annai record {sc.path.name} "
                f"{' '.join(n for n, _ in resized)}{_lang_flag(sc)}")
        if redevice:
            # Even when not --strict: the clip's marker (a pointer or taps) and its frame
            # would be the wrong device's.
            found = ", ".join(f"{n} ({was}; now {scene_device(sc, n)})" for n, was in redevice)
            raise BuildError(
                f"scenes recorded on another device: {found}. Re-record them: annai record "
                f"{sc.path.name} {' '.join(n for n, _ in redevice)}{_lang_flag(sc)}")
        if rescaled:
            # Before Chromium starts: the overlay would be drawn at the wrong scale.
            found = ", ".join(f"{n} (scale {was})" for n, was in rescaled)
            raise BuildError(
                f"scenes recorded at another scale than output.scale {scale}: {found}. "
                f"Re-record them: annai record {sc.path.name} {' '.join(n for n, _ in rescaled)}{_lang_flag(sc)}")
        pngs = render_all(list(jobs.values()), render_dir(sc),
                         lambda: executable(sc.site, sc.path))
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
        for name, kind, data in plans:
            if kind != "video":
                continue
            voiced = name in seconds or name in said
            if not voiced and not _may_zoom(looks[name], sc.scenes[name]):
                continue
            tl, spans, _ = data
            end = min(tl.end, clip_duration(clip_path(sc, name)))
            if end <= tl.start:
                continue  # scene_clip reports it
            arrays = [(s, e, caption_array(pngs[caption_job(page)])) for s, e, page in spans]
            plan, rects = scene_plans[name] = scene_plan(
                tl.model_copy(update={"end": end}), sc.scenes[name], arrays, looks[name], accent,
                geos[name])
            if not voiced:
                continue
            length = end - tl.start
            fade = looks[name].timing.fade
            calm = calm_frames(plan, rects, length)
            scene = sc.scenes[name]
            if name in seconds:
                freezes[name], at = plan_file_voice(length, timeline_tail(tl), fade,
                                                    seconds[name], calm)
                parts[name] = [(voice_of[name], mapped(at, freezes[name]), seconds[name])]
                last = len(scene.steps)  # a file voice's freezes are the last step's to fix
                by_step = {last: extra(freezes[name])}
            else:
                texts = [span for span in said[name] if span[0] < length]
                if not texts:
                    continue
                voices_of = [say(text) for _, _, text in texts]
                # The starts come back as output times (each waits for the speech before):
                # placed as they are, never mapped again.
                freezes[name], starts = plan_caption_voice(
                    texts, [d for _, d in voices_of], length, timeline_tail(tl), fade, calm)
                parts[name] = [(wav, at, d) for (wav, d), at in zip(voices_of, starts)]
                by_step = {}
                for at, more in freezes[name]:
                    step = _step_at(tl, scene, at)
                    by_step[step] = by_step.get(step, 0.0) + more
            if extra(freezes[name]) > WARN_FREEZE:
                for step, more in sorted(by_step.items()):
                    warnings.warn(overrun_warning(name, step, more, _step_hold(scene, step)),
                                  UserWarning, stacklevel=2)
        # A touch scene is never pass-through (no pointer is drawn on it) and stages them all.
        forced = (not geo.passthrough or any(r is not None for _, r in scene_plans.values())
                  or any(g.device is not None for g in geos.values()))
        card_stage = StageInputs(geo=full_canvas(geo), force_staged=forced)
        voice_spans = []  # (start, end) in the video, for ducking
        for name, kind, data in plans:
            offset = sum(c.duration for c in clips)
            for path, at, length in parts.get(name, ()):
                start = offset + at
                voices.append(voice_track(path, start, video_look.audio.voice_volume))
                voice_spans.append((start, start + length))
            if kind == "card":
                job, hold = data
                clips.append(image_clip(_exact(pngs[job], geo.canvas), hold, [], geo.canvas,
                                        looks[name], card_stage, scale=u))
            elif kind == "video":
                tl, spans, segs = data
                captions = [(s, e, pngs[caption_job(page)]) for s, e, page in spans]

                def wrong_size(got) -> BuildError:
                    device = scene_device(sc, name)
                    vp = page_viewport(sc, name)
                    what = f"{device} page " if is_touch(device) else ""
                    page = (vp[0] * scale, vp[1] * scale)
                    expected = (f"{what or 'scenario '}viewport is {_size(vp)}" if scale == 1 else
                                f"expected {_size(page)} ({what or 'viewport '}{_size(vp)} "
                                f"at scale {scale})")
                    return BuildError(
                        f"scene {name}: clip frames are {_size(got)}, {expected}. "
                        f"Re-record it: annai record {sc.path.name} {name}{_lang_flag(sc)}")

                # Only voiced scenes take freezes: every other call is as before.
                frozen = {"freezes": freezes[name]} if freezes.get(name) else {}
                try:
                    clip = scene_clip(clip_path(sc, name), tl, captions, style, looks[name],
                                      stage_for(segs, pngs, geos[name], name), **frozen)
                except FrameSizeError as e:  # staged: checked against the page before drawing
                    raise wrong_size(e.size) from None
                clips.append(clip)
                if tuple(clip.size) != geos[name].canvas:  # pass-through: the canvas is the page
                    raise wrong_size(clip.size)
            else:
                scene, hold, job, page, segs = data
                captions = [(0.0, hold, pngs[caption_job(page)])] if page is not None else []
                g = geos[name]
                if job is not None:
                    image = pngs[job]
                elif g.device is not None:  # the screen has the image's aspect: fill it
                    image = fill_image(scene.still, g.page)
                else:
                    image = fit_image(scene.still, frame)
                clips.append(image_clip(image, hold, captions, g.page, looks[name],
                                        stage_for(segs, pngs, g), scale=u))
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
        titled = {"title": sc.title} if sc.title and sc.title.strip() else {}  # the mp4's title metadata
        if formats == ["mp4"] and audio is None:
            write_video(done, out, bitrate=bitrate, **titled)
        else:
            gif_width, gif_fps = gif_size_for(video_look.output, geo.canvas[0])
            write_outputs(done, output_paths(sc, formats), bitrate=bitrate,
                          gif_width=gif_width, gif_fps=gif_fps, audio=audio, **titled)
        write_manifest(sc, manifest, max_size=max_size, outputs=formats)
        for fmt, stale_out in output_paths(sc, ("webm", "gif")).items():
            if fmt not in formats:  # an earlier build's output that is no longer wanted
                stale_out.unlink(missing_ok=True)
        _prune_renders(render_dir(sc), set(pngs.values()))
        _prune_renders(voice_dir(sc), {wav for wav, _ in spoken.values()}, "*.wav")
    except BuildError:
        raise
    except TTSError as e:
        raise BuildError(str(e)) from e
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

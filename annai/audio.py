"""The soundtrack: background music under the whole video, with fades, looping and ducking,
and voiceovers, with the picture freezes that keep them in sync (spec 9.3).

Everything here is vectorised over the audio sample times MoviePy asks for (a scalar ``t``
or an array of them); no per-sample Python."""

import math
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import numpy as np
from moviepy import AudioClip, AudioFileClip, CompositeAudioClip, afx

from annai.settings import AudioLook
from annai.timeline import FPS, TICK

if TYPE_CHECKING:  # overlay imports compose, which imports this module
    from annai.overlay import OverlayPlan

AUDIO_FPS = 48000  # Hz, the mp4's AAC track
AUDIO_BITRATE = 160_000  # b/s, the mp4's AAC track (the webm's Opus track is 128 kb/s)
DUCK_RAMP = 0.15  # s, how long the music takes to go down to ``duck`` and back up
END_FADE = 0.05  # s, the fade at the end of music played once that ends before the video
VOICE_PAD = 0.3  # s, after a voice ends before the scene's tail (a file voice, or on a still)
CAPTION_GAP = 0.25  # s, between a spoken caption and the next caption
WARN_FREEZE = 1.0  # s, a scene whose freezes total more than this warns

# (source time, extra seconds): the frame at ``source time`` is held ``extra`` seconds longer.
Freeze = tuple[float, float]


def duck_envelope(spans: list[tuple[float, float]], level: float,
                  ramp: float = DUCK_RAMP) -> Callable[[float | np.ndarray], np.ndarray]:
    """A gain over time: 1 outside ``spans``, ``level`` inside, with linear ramps of ``ramp``
    seconds just before each span and just after it. Overlapping ramps take the lowest gain.
    Takes a scalar or an array of times; returns an array of shape ``(len(t),)``."""
    spans = [(float(a), float(b)) for a, b in spans]

    def env(t: float | np.ndarray) -> np.ndarray:
        t = np.atleast_1d(np.asarray(t, dtype=float))
        gain = np.ones(len(t))
        for start, end in spans:
            # distance outside the span (0 inside), as a fraction of the ramp
            away = np.maximum(np.maximum(start - t, t - end), 0.0)
            frac = np.minimum(away / ramp, 1.0) if ramp > 0 else (away > 0).astype(float)
            np.minimum(gain, level + (1.0 - level) * frac, out=gain)
        return gain
    return env


def _ducker(env: Callable[[float | np.ndarray], np.ndarray]):
    def ducked(gf, t):
        """The transform for ``music.transform(ducked)``: a scalar ``t`` gives one frame of
        shape ``(nchannels,)``, an array of times a block of shape ``(len(t), nchannels)``."""
        a = gf(t)
        g = env(t)
        return a * g[:, None] if a.ndim == 2 else a * g[0]
    return ducked


def music_track(look: AudioLook, duration: float,
                voice_spans: list[tuple[float, float]]) -> AudioClip | None:
    """The music under a video of ``duration`` seconds, from 0: looped (``music_loop``) or
    played once and then silent (its own end faded over ``END_FADE``, so it does not click),
    cut to ``duration``, scaled by ``music_volume``, faded in and out over ``music_fade``, and
    ducked to ``duck`` during ``voice_spans``. None without music. Close the result with
    ``close_audio`` once written.

    ``voice_spans`` are ``(start, end)`` in seconds of the final video: after each scene's
    freeze time map, offset by the intro card and the clips before it. ``[]``: no ducking."""
    if look.music is None:
        return None
    source = AudioFileClip(str(look.music), fps=AUDIO_FPS)
    try:
        if look.music_loop and source.duration < duration:
            music = source.with_effects([afx.AudioLoop(duration=duration)])
        elif source.duration > duration:
            music = source.subclipped(0, duration)
        else:  # played once: silence after it ends
            end = min(END_FADE, source.duration / 2) if source.duration < duration else 0
            once = source.with_effects([afx.AudioFadeOut(end)]) if end > 0 else source
            music = CompositeAudioClip([once]).with_duration(duration)
        music = music.with_volume_scaled(look.music_volume)
        fade = min(look.music_fade, duration / 2)
        if fade > 0:
            music = music.with_effects([afx.AudioFadeIn(fade), afx.AudioFadeOut(fade)])
        if voice_spans and look.duck < 1:
            music = music.transform(_ducker(duck_envelope(voice_spans, look.duck)),
                                    keep_duration=True)
        music._annai_source = source  # closed by close_audio
        return music
    except BaseException:
        source.close()
        raise


def mix(tracks: list[AudioClip], duration: float | None = None) -> AudioClip | None:
    """The tracks played together from 0 (each at its own start), ``duration`` s long when
    given (silence after the last track), or None for no tracks."""
    tracks = [t for t in tracks if t is not None]
    if not tracks:
        return None
    out = CompositeAudioClip(tracks)
    return out.with_duration(duration) if duration is not None else out


def close_audio(clip: AudioClip | None) -> None:
    """Close the files behind a track from ``music_track`` or ``mix``."""
    if clip is None:
        return
    for child in getattr(clip, "clips", ()):
        close_audio(child)
    source = getattr(clip, "_annai_source", None)
    if source is not None:
        source.close()
    clip.close()


# --- voice ------------------------------------------------------------------------------------

def voice_duration(path: Path) -> float:
    """A voice file's length in seconds; the file is closed at once."""
    clip = AudioFileClip(str(path), fps=AUDIO_FPS)
    try:
        return float(clip.duration)
    finally:
        clip.close()


def voice_track(path: Path, start: float, volume: float) -> AudioClip:
    """A voice file placed at ``start`` s of the video and scaled by ``volume``
    (``voice_volume``). Loaded like the music (``AudioFileClip`` at ``AUDIO_FPS``). Close it
    with ``close_audio``."""
    source = AudioFileClip(str(path), fps=AUDIO_FPS)
    try:
        track = source.with_volume_scaled(volume).with_start(start)
    except BaseException:
        source.close()
        raise
    track._annai_source = source  # closed by close_audio
    return track


def _sorted(freezes: list[Freeze]) -> tuple[np.ndarray, np.ndarray]:
    ordered = sorted((float(at), float(more)) for at, more in freezes)
    at = np.array([a for a, _ in ordered])
    more = np.array([m for _, m in ordered])
    return at, more


def extra(freezes: list[Freeze]) -> float:
    """How much longer the freezes make a clip."""
    return float(sum(more for _, more in freezes))


def freeze_map(freezes: list[Freeze]) -> Callable[[float | np.ndarray], float | np.ndarray]:
    """Output time -> source time for ``clip.time_transform``: the frame at each freeze's
    source time holds for its extra seconds, then the clip plays on. Takes a scalar (returns a
    float) or an array of times."""
    at, more = _sorted(freezes)
    starts = at + np.concatenate(([0.0], np.cumsum(more)[:-1])) if len(at) else at

    def source(t: float | np.ndarray) -> float | np.ndarray:
        arr = np.asarray(t, dtype=float)
        held = np.clip(arr[..., None] - starts, 0.0, more).sum(axis=-1)
        out = arr - held
        return float(out) if out.ndim == 0 else out
    return source


def mapped(t: float, freezes: list[Freeze]) -> float:
    """Source time -> output time (where a voice segment starting at source ``t`` plays). A
    freeze at ``t`` itself is not counted: something starting on the held frame starts with
    the hold."""
    return float(t) + sum(more for at, more in freezes if at < t)


def calm_frames(plan: "OverlayPlan", rects: np.ndarray | None, length: float) -> np.ndarray:
    """Per frame of a clip ``length`` s long (at ``FPS``), whether the picture is calm enough to
    hold: no pointer sample within 2 ticks (a glide), no ripple showing, no spotlight or caption
    fade running, and the camera still (``camera.is_calm``)."""
    from annai.camera import is_calm
    from annai.spotlight import FADE_LEVELS, _level

    n = max(1, math.ceil(length * FPS - 1e-9))
    times = np.arange(n) / FPS
    calm = np.ones(n, bool)
    eps = 1e-9
    if plan.cursor is not None and plan.cursor.points:
        samples = np.array([p[0] for p in plan.cursor.points])
        i = np.searchsorted(samples, times)
        before = np.abs(times - samples[np.clip(i - 1, 0, len(samples) - 1)])
        after = np.abs(samples[np.clip(i, 0, len(samples) - 1)] - times)
        calm &= np.minimum(before, after) > 2 * TICK + eps
    for r in plan.ripples:
        calm &= ~((times >= r.start - eps) & (times < r.end))
    for c in plan.captions:
        if c.fade > 0:
            fading = (((times >= c.start - eps) & (times < c.start + c.fade))
                      | ((times >= c.end - c.fade) & (times < c.end)))
            calm &= ~fading
    for run in plan.spot_runs:
        start, end = run.chain or (run.start, run.end)
        end = min(end, plan.length or length)
        inside = np.flatnonzero((times >= run.start) & (times < run.end))
        for k in inside:
            if _level(times[k], start, end) < FADE_LEVELS:
                calm[k] = False
    if rects is not None:
        for k in range(n):
            if calm[k] and not is_calm(rects, k):
                calm[k] = False
    return calm


def freeze_point(calm: np.ndarray, deadline: float, earliest: float) -> float:
    """The time of the latest calm frame in ``[earliest, deadline)``, else one frame before
    ``deadline``."""
    eps = 1e-9
    times = np.arange(len(calm)) / FPS
    ok = np.flatnonzero(calm & (times >= earliest - eps) & (times < deadline - eps))
    if len(ok):
        return float(ok[-1] / FPS)
    return max(0.0, deadline - 1 / FPS)


def _frames_up(seconds: float) -> float:
    """``seconds`` rounded up to whole frames, so a freeze never leaves a fraction of one."""
    return math.ceil(seconds * FPS - 1e-9) / FPS


def plan_file_voice(length: float, tail: float, fade: float, voice: float,
                    calm: np.ndarray) -> tuple[list[Freeze], float]:
    """Freezes for a voice file of ``voice`` s in a clip ``length`` s long whose last ``tail``
    s are the recorded end tail. The voice starts at ``fade``; when it (plus ``VOICE_PAD``)
    runs past ``length - tail``, the picture freezes for the overrun (whole frames) at a calm
    frame in ``[fade, length - tail)``, never before ``fade``. Returns the freezes and the
    voice's start (source time: place it at ``mapped(start, freezes)``)."""
    content = length - tail
    over = fade + voice + VOICE_PAD - content
    if over <= 1e-9:
        return [], fade
    return [(max(fade, freeze_point(calm, content, fade)), _frames_up(over))], fade


def plan_caption_voice(spans: list[tuple[float, float, str]], durations: list[float],
                       length: float, tail: float, fade: float, calm: np.ndarray,
                       gap: float = CAPTION_GAP) -> tuple[list[Freeze], list[float]]:
    """Freezes for speaking each caption span (``durations`` s each), and each caption's
    speech start as an OUTPUT time of the frozen clip (already mapped: callers place the
    voices there and must not map them again).

    Caption *k* is spoken from ``speak = max(start_k, fade)`` (nothing during the fade-in),
    and never before the previous speech plus ``gap`` has ended. When its speech plus ``gap``
    runs past the next caption's start (the last: ``length - tail``), the picture freezes for
    the overrun (whole frames) at the latest calm frame in ``[speak, next start)``, never
    before ``speak``, so the speech absorbs it. Every freeze shifts all that follows. Two
    speeches never overlap, even when several captions start before the fade ends."""
    freezes: list[Freeze] = []
    starts: list[float] = []
    free = -math.inf  # output time the previous speech (plus gap) ends
    for k, ((start, _, _), seconds) in enumerate(zip(spans, durations)):
        speak = max(start, fade)
        deadline = max(spans[k + 1][0] if k + 1 < len(spans) else length - tail, speak)
        out = max(mapped(speak, freezes), free)
        over = out + seconds + gap - mapped(deadline, freezes)
        if over > 1e-9:
            at = max(speak, freeze_point(calm, deadline, speak))
            freezes.append((at, _frames_up(over)))
        starts.append(out)
        free = out + seconds + gap
    return freezes, starts


def _tenths_up(seconds: float) -> float:
    return math.ceil(round(seconds * 10, 6)) / 10


def overrun_warning(scene: str, step: int, seconds: float, existing_hold: float | None) -> str:
    """The build's warning for a scene whose voice freezes the picture, with the ``hold`` that
    would give it a live picture instead (rounded up to 0.1 s, added to the step's own)."""
    over = _tenths_up(seconds)
    hold = _tenths_up(over + (existing_hold or 0.0))
    return (f"scene {scene!r}, step {step}: voice overruns by {over:g} s (frozen picture); "
            f"add 'hold: {hold:g}s' to step {step} for a live picture (needs a re-record)")

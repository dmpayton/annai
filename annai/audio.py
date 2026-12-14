"""The soundtrack: background music under the whole video, with fades, looping and ducking,
and voiceovers, with the picture freezes that keep them in sync (spec 9.3).

Everything here is vectorised over the audio sample times MoviePy asks for (a scalar ``t``
or an array of them); no per-sample Python."""

import hashlib
import json
import math
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import numpy as np
from moviepy import AudioClip, AudioFileClip, CompositeAudioClip, afx

from annai.settings import AudioLook
from annai.voices import TtsPreset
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
TTS_TIMEOUT = 120  # s, per TTS call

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


def _close_file(clip: AudioFileClip) -> None:
    """Close an ``AudioFileClip``. MoviePy leaves ffmpeg's pipes open when ffmpeg has already
    exited (a short file decoded at once, such as a spoken caption): close them too."""
    proc = getattr(getattr(clip, "reader", None), "proc", None)
    clip.close()
    for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
        if pipe is not None:
            pipe.close()


def close_audio(clip: AudioClip | None) -> None:
    """Close the files behind a track from ``music_track`` or ``mix``."""
    if clip is None:
        return
    for child in getattr(clip, "clips", ()):
        close_audio(child)
    source = getattr(clip, "_annai_source", None)
    if source is not None:
        _close_file(source)
    clip.close()


# --- voice ------------------------------------------------------------------------------------

def voice_duration(path: Path) -> float:
    """A voice file's length in seconds; the file is closed at once."""
    clip = AudioFileClip(str(path), fps=AUDIO_FPS)
    try:
        return float(clip.duration)
    finally:
        _close_file(clip)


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


# --- TTS --------------------------------------------------------------------------------------

class TTSError(Exception):
    """The TTS command failed, timed out or wrote nothing (the builder makes it a BuildError)."""


_TTS_PLACEHOLDER = re.compile(r"\{(out|text)\}")
_WAV_HEADER = 44  # bytes: a wav no larger holds no audio
PART_SUFFIX = ".part.wav"  # a wav being written: ``.<key>.<random>.part.wav``


def tts_key(argv: list[str], text: str) -> str:
    """The cache name of ``text`` spoken by ``argv``: sha256 of the JSON pair. The engine and
    its model are not part of it (decision D22): delete the voice cache after upgrading them."""
    return hashlib.sha256(json.dumps([list(argv), text]).encode()).hexdigest()


def tts_command(tts: "tuple[str, ...] | TtsPreset") -> tuple[list[str], list[str]]:
    """``audio.tts`` as (the argv to run, what keys its wavs in the voice cache). An argv list
    is both; a resolved preset keys by its string and its voice's ``.onnx.json`` digest, so
    the cache does not depend on where the voice is installed."""
    if isinstance(tts, TtsPreset):
        return list(tts.argv()), tts.ident()
    return list(tts), list(tts)


def expand(arg: str, out: str, text: str) -> str:
    """One argument with ``{out}`` and ``{text}`` replaced in one pass, so a path or text that
    itself contains ``{text}`` is never substituted again."""
    return _TTS_PLACEHOLDER.sub(lambda m: out if m.group(1) == "out" else text, arg)


def _tail(stderr: str | bytes | None, lines: int = 5) -> str:
    """``": "`` and the last ``lines`` lines of a command's stderr, or nothing when it is empty."""
    if isinstance(stderr, bytes):  # TimeoutExpired may carry bytes even with text=True
        stderr = stderr.decode(errors="replace")
    tail = "\n".join((stderr or "").strip().splitlines()[-lines:])
    return f": {tail}" if tail else ""


def _kill(proc: subprocess.Popen) -> None:
    """Kill the command and everything it started (its own session, so a wrapper script's
    engine goes too), then reap it."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass


def _run(args: list[str], stdin: str | None) -> tuple[int, str]:
    """Run the command in its own session with UTF-8 pipes (undecodable bytes replaced), text
    on stdin or no stdin at all. Returns the exit code and stderr; raises
    ``subprocess.TimeoutExpired`` (with what stderr said) after ``TTS_TIMEOUT``."""
    proc = subprocess.Popen(
        args, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
        shell=False, start_new_session=os.name == "posix")
    try:
        _, err = proc.communicate(stdin, timeout=TTS_TIMEOUT)
    except subprocess.TimeoutExpired as e:
        _kill(proc)
        try:
            _, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:  # something outside the session holds the pipes
            err = ""
            for pipe in (proc.stdout, proc.stderr):
                pipe.close()
            proc.wait()
        raise subprocess.TimeoutExpired(e.cmd, e.timeout, stderr=err) from None
    except BaseException:  # Ctrl-C and the like: leave no engine running
        _kill(proc)
        proc.wait()
        raise
    return proc.returncode, err


def speak(argv: list[str], text: str, cache: Path, ident: list[str] | None = None) -> Path:
    """``text`` spoken to ``cache/<tts_key>.wav`` by the user's command (never through a shell),
    or that file as is when it exists. Runs of whitespace (newlines too) are one space first,
    and that is what is spoken and keyed. ``{out}`` in ``argv`` is the wav to write; ``{text}``
    the text (then the command gets no stdin), else the text goes to stdin, UTF-8. The command
    writes to a hidden part file unique to this call, renamed once it exits 0 with a non-empty
    wav; any failure or timeout (the command and all it started are killed) raises
    ``TTSError`` with the last lines of its stderr and leaves no file behind. The cache name
    is keyed by ``ident`` instead of ``argv`` when given (``tts_command``)."""
    text = " ".join(text.split())
    key = tts_key(argv if ident is None else ident, text)
    wav = cache / f"{key}.wav"
    if wav.exists():
        return wav
    cache.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=cache, prefix=f".{key}.", suffix=PART_SUFFIX)
    os.close(fd)
    part = Path(name)
    part.unlink()  # a random mkstemp name makes a clash negligible; engines that refuse to overwrite work
    # No shell runs the command, so a leading ~ is expanded here, before the placeholders
    # (the text is never expanded). The cache key keeps the argv as written.
    args = [expand(os.path.expanduser(a), str(part), text) for a in argv]
    stdin = None if any("{text}" in a for a in argv) else text
    failed = f"tts failed for {text[:40]!r}"
    try:
        try:
            code, err = _run(args, stdin)
        except subprocess.TimeoutExpired as e:
            raise TTSError(f"{failed}: timed out after {TTS_TIMEOUT:g} s{_tail(e.stderr)}") from None
        except OSError as e:
            raise TTSError(f"{failed}: cannot run {argv[0]!r}: {e.strerror or e}") from None
        if code != 0:
            raise TTSError(f"{failed}: exit {code}{_tail(err)}")
        if not part.is_file() or part.stat().st_size <= _WAV_HEADER:
            raise TTSError(f"{failed}: exit 0: empty output{_tail(err)}")
        os.replace(part, wav)
    finally:
        part.unlink(missing_ok=True)
    return wav

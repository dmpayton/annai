"""The soundtrack: background music under the whole video, with fades, looping and ducking.

Everything here is vectorised over the audio sample times MoviePy asks for (a scalar ``t``
or an array of them); no per-sample Python."""

from typing import Callable

import numpy as np
from moviepy import AudioClip, AudioFileClip, CompositeAudioClip, afx

from annai.settings import AudioLook

AUDIO_FPS = 48000  # Hz, the mp4's AAC track
AUDIO_BITRATE = 160_000  # b/s, the mp4's AAC track (the webm's Opus track is 128 kb/s)
DUCK_RAMP = 0.15  # s, how long the music takes to go down to ``duck`` and back up
END_FADE = 0.05  # s, the fade at the end of music played once that ends before the video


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


def mix(tracks: list[AudioClip]) -> AudioClip | None:
    """The tracks played together from 0, or None for no tracks."""
    tracks = [t for t in tracks if t is not None]
    return CompositeAudioClip(tracks) if tracks else None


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

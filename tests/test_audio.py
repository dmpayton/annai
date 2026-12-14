import wave
from dataclasses import replace

import numpy as np
import pytest

from annai.audio import (
    AUDIO_BITRATE, AUDIO_FPS, DUCK_RAMP, close_audio, duck_envelope, mix, music_track,
)
from annai.settings import AudioLook


@pytest.fixture
def tone(tmp_path):
    """2 s of 440 Hz, mono, 22.05 kHz, half scale: written here, never committed."""
    path = tmp_path / "tone.wav"
    rate = 22050
    t = np.arange(2 * rate) / rate
    samples = (np.sin(2 * np.pi * 440 * t) * 0.5 * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return path


def peak(clip, start, end, n=2000):
    return float(np.abs(clip.get_frame(np.linspace(start, end, n))).max())


def look(tone, **kw):
    return replace(AudioLook(music=tone, music_volume=1.0, music_fade=0.0), **kw)


def test_constants():
    assert (AUDIO_FPS, AUDIO_BITRATE, DUCK_RAMP) == (48000, 160_000, 0.15)


def test_duck_envelope_inside_outside_and_ramps():
    env = duck_envelope([(2.0, 4.0)], 0.4, ramp=0.2)
    t = np.array([0.0, 1.7, 1.9, 2.0, 3.0, 4.0, 4.1, 4.3, 9.0])
    assert env(t) == pytest.approx([1, 1, 0.7, 0.4, 0.4, 0.4, 0.7, 1, 1])
    assert env(3.0).shape == (1,) and env(3.0)[0] == pytest.approx(0.4)
    assert env(0.5)[0] == pytest.approx(1.0)
    assert env(1.9)[0] == pytest.approx(0.7)
    assert env(t).shape == (len(t),)


def test_duck_envelope_overlapping_spans_take_the_lowest():
    env = duck_envelope([(1.0, 2.0), (2.1, 3.0)], 0.5)  # the gap is shorter than two ramps
    assert env(np.array([2.05]))[0] == pytest.approx(0.5 + 0.5 * 0.05 / DUCK_RAMP)
    assert duck_envelope([], 0.5)(np.array([1.0, 2.0])) == pytest.approx([1, 1])


def test_music_track_loops_to_the_video_length(tone):
    track = music_track(look(tone), 5.0, [])
    try:
        assert track.duration == pytest.approx(5.0)
        assert peak(track, 4.4, 4.6) > 0.3
    finally:
        close_audio(track)


def test_music_track_without_loop_is_silent_after_the_music(tone):
    track = music_track(look(tone, music_loop=False), 5.0, [])
    try:
        assert track.duration == pytest.approx(5.0)
        assert peak(track, 0.5, 1.5) > 0.3
        assert peak(track, 2.05, 4.9) == 0.0
    finally:
        close_audio(track)


def test_music_track_trims_a_long_track(tone):
    track = music_track(look(tone, music_loop=False), 1.5, [])
    try:
        assert track.duration == pytest.approx(1.5)
    finally:
        close_audio(track)


def test_music_volume_scales(tone):
    full, quiet = music_track(look(tone), 2.0, []), music_track(look(tone, music_volume=0.25), 2.0, [])
    try:
        assert peak(quiet, 0.5, 1.5) == pytest.approx(0.25 * peak(full, 0.5, 1.5), rel=0.02)
    finally:
        close_audio(full), close_audio(quiet)


def test_fade_in_and_out(tone):
    track = music_track(look(tone, music_fade=1.0), 5.0, [])
    try:
        middle = peak(track, 2.0, 3.0)
        assert peak(track, 0.0, 0.05) < 0.2 * middle
        assert peak(track, 4.95, 5.0) < 0.2 * middle
    finally:
        close_audio(track)


def test_ducked_track_get_frame_scalar_and_array(tone):
    track = music_track(look(tone, duck=0.5), 5.0, [(2.0, 3.0)])
    try:
        assert np.shape(track.get_frame(2.5)) == np.shape(track.get_frame(0.5))
        assert np.ndim(track.get_frame(2.5)) == 1
        assert track.get_frame(np.linspace(2.4, 2.6, 7)).shape[0] == 7
        assert peak(track, 2.3, 2.7) == pytest.approx(0.5 * peak(track, 0.3, 0.7), rel=0.02)
        assert peak(track, 4.0, 4.5) == pytest.approx(peak(track, 0.3, 0.7), rel=0.02)
    finally:
        close_audio(track)


def test_no_ducking_when_duck_is_one(tone):
    track = music_track(look(tone, duck=1.0), 5.0, [(2.0, 3.0)])
    try:
        assert peak(track, 2.3, 2.7) == pytest.approx(peak(track, 0.3, 0.7), rel=0.02)
    finally:
        close_audio(track)


def test_no_music_no_track():
    assert music_track(AudioLook(), 5.0, []) is None
    assert mix([]) is None


def test_mix_composes(tone):
    track = music_track(look(tone), 2.0, [])
    try:
        mixed = mix([track])
        assert mixed.duration == pytest.approx(2.0)
        assert peak(mixed, 0.5, 1.5) == pytest.approx(peak(track, 0.5, 1.5))
    finally:
        close_audio(track)


def test_music_played_once_fades_at_its_own_end(tone):
    """Without loop, a track shorter than the video ends with a ~50 ms fade, not a click."""
    track = music_track(look(tone, music_loop=False), 5.0, [])
    try:
        assert peak(track, 1.0, 1.5) > 0.3
        assert peak(track, 1.995, 2.0) < 0.1 * peak(track, 1.0, 1.5)
        assert peak(track, 1.9, 1.94) > 0.3  # only the last ~50 ms
    finally:
        close_audio(track)

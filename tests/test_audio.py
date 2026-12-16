import hashlib
import json
import shutil
import sys
import wave
from dataclasses import replace
from pathlib import Path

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


# --- voice: freezes ---------------------------------------------------------------------------

from annai.audio import (  # noqa: E402
    calm_frames, extra, freeze_map, freeze_point, mapped, overrun_warning, plan_caption_voice,
    plan_file_voice, voice_duration,
)
from annai.compose import FPS, TICK  # noqa: E402
from annai.overlay import OverlayPlan, _Moving, _Still  # noqa: E402


def test_freeze_map_and_mapped_round_trip_with_two_freezes():
    freezes = [(1.0, 0.5), (2.0, 1.0)]
    src = freeze_map(freezes)
    assert extra(freezes) == pytest.approx(1.5)
    # output -> source: held at 1.0 for 0.5 s, then at 2.0 (output 2.5) for 1 s
    out = np.array([0.0, 0.9, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 3.4, 3.5, 4.0])
    assert src(out) == pytest.approx([0.0, 0.9, 1.0, 1.0, 1.0, 1.5, 2.0, 2.0, 2.0, 2.0, 2.5])
    assert isinstance(src(1.2), float) and src(1.2) == pytest.approx(1.0)
    # source -> output, and back, away from the held instants
    for t in (0.3, 1.4, 2.7, 3.9):
        assert src(mapped(t, freezes)) == pytest.approx(t)
    assert mapped(1.0, freezes) == pytest.approx(1.0)  # the held frame starts its hold
    assert mapped(1.5, freezes) == pytest.approx(2.0)
    assert mapped(2.5, freezes) == pytest.approx(4.0)
    assert freeze_map([])(np.array([0.5, 1.5])) == pytest.approx([0.5, 1.5])
    assert mapped(1.5, []) == 1.5 and extra([]) == 0


def test_freeze_point_picks_the_latest_calm_frame_else_one_frame_before():
    calm = np.zeros(100, bool)
    calm[[10, 20, 30, 60]] = True
    assert freeze_point(calm, 2.0, 0.0) == pytest.approx(30 / FPS)  # 60 is past the deadline
    assert freeze_point(calm, 1.2, 0.0) == pytest.approx(20 / FPS)  # [earliest, deadline)
    assert freeze_point(calm, 3.0, 1.0) == pytest.approx(60 / FPS)
    assert freeze_point(calm, 1.0, 0.85) == pytest.approx(1.0 - 1 / FPS)  # none calm in range
    assert freeze_point(calm, 0.8, 0.8) == pytest.approx(0.8 - 1 / FPS)


def test_plan_file_voice_shorter_voice_does_not_freeze():
    calm = np.ones(250, bool)
    assert plan_file_voice(10.0, 0.9, 0.4, 5.0, calm) == ([], 0.4)
    # exactly fits: fade + voice + 0.3 == length - tail
    assert plan_file_voice(10.0, 0.9, 0.4, 8.4, calm) == ([], 0.4)


def test_plan_file_voice_longer_voice_freezes_once_at_a_calm_frame():
    calm = np.zeros(250, bool)
    calm[[50, 180, 230]] = True  # 2.0 s, 7.2 s, 9.2 s (past length - tail = 9.1)
    freezes, start = plan_file_voice(10.0, 0.9, 0.4, 10.0, calm)
    assert start == 0.4
    [(at, more)] = freezes
    assert at == pytest.approx(7.2)
    assert more == pytest.approx(0.4 + 10.0 + 0.3 - 9.1)  # 1.6 s: whole frames already


def test_plan_file_voice_uses_the_given_tail():
    """The builder passes timeline_tail(tl): a 1.5 s tail plans against 1.5, whatever settle says."""
    calm = np.ones(250, bool)
    freezes, _ = plan_file_voice(10.0, 1.5, 0.4, 8.0, calm)  # 8.7 > 8.5
    assert extra(freezes) == pytest.approx(0.2)
    assert plan_file_voice(10.0, 0.9, 0.4, 8.0, calm)[0] == []  # 8.7 <= 9.1


def test_plan_file_voice_rounds_up_to_frames_and_never_freezes_before_the_fade():
    calm = np.zeros(250, bool)
    [(at, more)], _ = plan_file_voice(1.0, 0.9, 0.4, 1.0, calm)  # content ends at 0.1
    assert at == pytest.approx(0.4)  # not 0.1 - 1/FPS: the voice starts at the fade
    assert more == pytest.approx(1.6)  # 1.7 - 0.1, whole frames
    [(_, more)], _ = plan_file_voice(10.0, 0.9, 0.4, 8.41, np.ones(250, bool))
    assert more == pytest.approx(0.04)  # 0.01 s over: one frame


def test_plan_caption_voice_without_overrun():
    calm = np.ones(250, bool)
    spans = [(0.0, 3.0, "a"), (3.0, 6.0, "b")]
    assert plan_caption_voice(spans, [2.0, 2.0], 10.0, 0.9, 0.4, calm) == ([], [0.4, 3.0])


def test_plan_caption_voice_one_overrun_freezes_before_the_next_caption():
    calm = np.zeros(250, bool)
    calm[[40, 60]] = True  # 1.6 s, 2.4 s
    spans = [(1.0, 3.0, "a"), (3.0, 6.0, "b")]
    freezes, starts = plan_caption_voice(spans, [2.5, 1.0], 10.0, 0.9, 0.4, calm)
    [(at, more)] = freezes
    assert at == pytest.approx(2.4)  # the latest calm frame in [1.0, 3.0)
    assert more == pytest.approx(0.76)  # 1.0 + 2.5 + 0.25 - 3.0 = 0.75, whole frames up
    assert starts == pytest.approx([1.0, 3.0 + more])  # output times: b is heard after it


def test_plan_caption_voice_overruns_are_cumulative_and_the_last_runs_into_the_tail():
    calm = np.ones(250, bool)
    spans = [(1.0, 3.0, "a"), (3.0, 9.1, "b")]
    freezes, starts = plan_caption_voice(spans, [2.5, 6.5], 10.0, 0.9, 0.4, calm)
    (a_at, a_more), (b_at, b_more) = freezes
    assert 1.0 <= a_at < 3.0 and 3.0 <= b_at < 9.1
    assert a_more == pytest.approx(0.76)
    assert b_more == pytest.approx(0.68)  # 3.76 + 6.75 - 9.86 = 0.65, whole frames up
    assert starts == pytest.approx([1.0, 3.0 + a_more])
    assert mapped(9.1, freezes) == pytest.approx(9.1 + a_more + b_more)


def no_overlap(starts, durations, fade, gap=0.25):
    ends = [s + d for s, d in zip(starts, durations)]
    assert all(s >= fade - 1e-9 for s in starts)  # nothing spoken during the fade-in
    for k in range(len(starts) - 1):
        assert ends[k] + gap <= starts[k + 1] + 1e-9


def test_plan_caption_voice_never_freezes_before_the_speech():
    """Calm only during the fade-in: the freeze still falls inside the speech, and the next
    caption's speech waits for it (review repro)."""
    calm = np.zeros(250, bool)
    calm[: round(0.5 * FPS)] = True
    spans = [(0.0, 1.0, "a"), (1.0, 4.0, "b")]
    freezes, starts = plan_caption_voice(spans, [1.0, 1.0], 10.0, 0.9, 0.5, calm)
    [(at, more)] = freezes
    assert 0.5 <= at < 1.0 and more == pytest.approx(0.76)
    assert starts == pytest.approx([0.5, 1.76])
    no_overlap(starts, [1.0, 1.0], 0.5)


def test_plan_caption_voice_two_captions_before_the_fade():
    calm = np.ones(250, bool)
    spans = [(0.0, 0.2, "a"), (0.2, 4.0, "b"), (4.0, 6.0, "c")]
    durations = [1.0, 1.5, 0.5]
    freezes, starts = plan_caption_voice(spans, durations, 10.0, 0.9, 0.5, calm)
    no_overlap(starts, durations, 0.5)
    assert all(at >= 0.5 for at, _ in freezes)
    # c still waits for b: its start is after b's speech plus the gap
    assert starts[2] >= starts[1] + 1.5 + 0.25 - 1e-9


def test_plan_caption_voice_a_caption_at_zero_is_spoken_from_the_fade():
    calm = np.ones(250, bool)
    freezes, starts = plan_caption_voice([(0.0, 4.0, "a")], [1.0], 10.0, 0.9, 0.4, calm)
    assert starts == [0.4] and freezes == []


def test_overrun_warning_text():
    assert overrun_warning("add_task", 3, 2.4, None) == (
        "scene 'add_task', step 3: voice overruns by 2.4 s (frozen picture); add 'hold: 2.4s' "
        "to step 3 for a live picture (needs a re-record)")
    assert overrun_warning("add_task", 3, 2.4, 1.0).endswith(
        "add 'hold: 3.4s' to step 3 for a live picture (needs a re-record)")
    # rounded up to 0.1 s
    assert "add 'hold: 2.5s'" in overrun_warning("x", 1, 2.41, None)
    assert "add 'hold: 2.4s'" in overrun_warning("x", 1, 2.4000000001, None)


def test_calm_frames_pointer_ripple_caption_fade_and_camera():
    plan = OverlayPlan(length=4.0)
    sprite = np.zeros((2, 2, 4), np.uint8)
    # a glide sampled every tick over [1.0, 1.4]
    points = [(round(1.0 + i * TICK, 3), 10.0 + i, 10.0) for i in range(11)]
    plan.cursor = _Moving(sprite, points, 1.0, 4.0, 0, 0, hold_gap=2 * TICK)
    plan.ripples = [_Still(sprite, 0, 0, 2.0, 2.35)]
    plan.captions = [_Still(sprite, 0, 0, 3.0, 4.0, fade=0.15)]
    rects = np.tile([0.0, 0.0, 64.0, 48.0], (100, 1))
    rects[75:80, 2] = [60, 56, 52, 48, 44]  # the camera moves over frames 75-79
    calm = calm_frames(plan, rects, 4.0)
    assert calm.shape == (100,) and calm.dtype == bool
    frame = lambda t: round(t * FPS)  # noqa: E731
    assert calm[frame(0.5)] and calm[frame(1.6)] and calm[frame(2.6)]
    assert not calm[frame(1.2)] and not calm[frame(0.92)]  # within 2 ticks of a sample
    assert not calm[frame(2.2)]  # ripple showing
    assert not calm[frame(3.04)] and calm[frame(3.4)]  # caption fade-in, then shown
    assert not calm[77] and not calm[74]  # camera moving (and the conservative edge)
    assert calm_frames(OverlayPlan(length=1.0), None, 1.0).all()


def test_calm_frames_spotlight_fade():
    from annai.compose import RingRun
    plan = OverlayPlan(length=4.0, spot_runs=[RingRun(1.0, 3.0, 10, 10, [(1.0, 5.0, 5.0)])],
                       spot_pad=2, dim=0.5)
    plan.spot_runs[0].chain = (1.0, 3.0)
    calm = calm_frames(plan, None, 4.0)
    assert not calm[round(1.1 * FPS)] and calm[round(2.0 * FPS)] and not calm[round(2.9 * FPS)]


def test_voice_duration_closes_the_file(tone, monkeypatch):
    import annai.audio as audio_mod
    opened, closed = [], []
    real = audio_mod.AudioFileClip

    class Counting(real):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            opened.append(self)

        def close(self):
            closed.append(self)
            super().close()

    monkeypatch.setattr(audio_mod, "AudioFileClip", Counting)
    assert voice_duration(tone) == pytest.approx(2.0, abs=0.01)
    assert len(opened) == 1 and closed == opened


# --- TTS ----------------------------------------------------------------------------------------

from annai.audio import TTS_TIMEOUT, TTSError, expand, speak, tts_key  # noqa: E402

FAKE_TTS = str(Path(__file__).parent / "fixtures" / "tts" / "fake_tts.py")
STDIN_ARGV = [sys.executable, FAKE_TTS, "--out", "{out}"]
TEXT_ARGV = [sys.executable, FAKE_TTS, "--out", "{out}", "--text", "{text}"]


@pytest.fixture
def tts_log(tmp_path, monkeypatch):
    log = tmp_path / "tts.log"
    monkeypatch.setenv("FAKE_TTS_LOG", str(log))
    monkeypatch.delenv("FAKE_TTS_MODE", raising=False)

    def calls():
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]
    return calls


def test_tts_constants_and_key():
    assert TTS_TIMEOUT == 120
    key = tts_key(["piper", "{out}"], "Hello")
    assert key == hashlib.sha256(json.dumps([["piper", "{out}"], "Hello"]).encode()).hexdigest()
    assert key != tts_key(["piper", "{out}"], "Hello!")
    assert key != tts_key(["piper", "--x", "{out}"], "Hello")


def test_expand_is_one_pass():
    assert expand("{out}", "/c/a.wav", "hi") == "/c/a.wav"
    assert expand("--text={text}", "/c/a.wav", "hi") == "--text=hi"
    # substituted values are never substituted again
    assert expand("{text}", "/c/a.wav", "say {out} and {text}") == "say {out} and {text}"
    assert expand("{out}", "/c/{text}.wav", "hi") == "/c/{text}.wav"
    assert expand("{voice}", "/c/a.wav", "hi") == "{voice}"


def test_speak_writes_a_wav_and_caches_it(tmp_path, tts_log):
    cache = tmp_path / "voice"
    wav = speak(STDIN_ARGV, "Hello there", cache)
    assert wav == cache / f"{tts_key(STDIN_ARGV, 'Hello there')}.wav"
    assert voice_duration(wav) == pytest.approx(0.5, abs=0.01)
    assert sorted(p.name for p in cache.iterdir()) == [wav.name]  # no part file left
    assert speak(STDIN_ARGV, "Hello there", cache) == wav
    assert len(tts_log()) == 1  # the second call ran nothing


def test_speak_text_on_stdin_or_in_argv(tmp_path, tts_log):
    speak(STDIN_ARGV, "-starts with a dash", tmp_path / "v")
    speak(TEXT_ARGV, "In {the} argv", tmp_path / "v")
    on_stdin, in_argv = tts_log()
    assert on_stdin["text"] == "-starts with a dash"
    assert "-starts with a dash" not in on_stdin["argv"]
    assert in_argv["text"] == "In {the} argv"
    assert in_argv["argv"][-2:] == ["--text", "In {the} argv"]
    out = in_argv["argv"][in_argv["argv"].index("--out") + 1]
    assert Path(out).name.startswith(".") and out.endswith(".part.wav")


def test_speak_failure_reports_the_stderr_tail(tmp_path, tts_log, monkeypatch):
    monkeypatch.setenv("FAKE_TTS_MODE", "fail")
    with pytest.raises(TTSError) as err:
        speak(STDIN_ARGV, "A caption that is rather longer than forty characters", tmp_path / "v")
    msg = str(err.value)
    assert msg.startswith("tts failed for 'A caption that is rather longer than for': exit 3")
    assert "engine line 3" in msg and "engine line 7" in msg and "engine line 2" not in msg
    assert not list((tmp_path / "v").iterdir())  # no part file, no wav


def test_speak_empty_output_is_an_error(tmp_path, tts_log, monkeypatch):
    monkeypatch.setenv("FAKE_TTS_MODE", "empty")
    with pytest.raises(TTSError, match="tts failed for 'Hi': exit 0: empty output"):
        speak(STDIN_ARGV, "Hi", tmp_path / "v")
    assert not list((tmp_path / "v").iterdir())


def test_speak_timeout(tmp_path, tts_log, monkeypatch):
    import annai.audio as audio_mod
    monkeypatch.setattr(audio_mod, "TTS_TIMEOUT", 1)
    monkeypatch.setenv("FAKE_TTS_MODE", "sleep")
    with pytest.raises(TTSError, match=r"tts failed for 'Hi': timed out after 1 s"):
        speak(STDIN_ARGV, "Hi", tmp_path / "v")
    assert not list((tmp_path / "v").iterdir())


def test_speak_collapses_whitespace_and_keeps_unicode(tmp_path, tts_log):
    wav = speak(STDIN_ARGV, "  Ready\n\tset \u2014 go \U0001F680 caf\u00e9  ", tmp_path / "v")
    [call] = tts_log()
    assert call["text"] == "Ready set \u2014 go \U0001F680 caf\u00e9"
    assert wav.name == f"{tts_key(STDIN_ARGV, call['text'])}.wav"
    speak(TEXT_ARGV, "line one\nline two", tmp_path / "v")
    assert tts_log()[1]["argv"][-1] == "line one line two"


def test_speak_with_text_in_argv_gives_the_child_no_stdin(tmp_path, monkeypatch):
    # with {text} in argv, the engine reading stdin sees end of file at once
    import annai.audio as audio_mod
    monkeypatch.setattr(audio_mod, "TTS_TIMEOUT", 5)  # an inherited terminal would block
    probe = tmp_path / "probe.py"
    probe.write_text("import sys\nassert sys.stdin.read() == ''\n")  # writes no wav
    with pytest.raises(TTSError, match="exit 0: empty output"):  # exit 0: stdin was empty
        speak([sys.executable, str(probe), "{out}", "{text}"], "Hi", tmp_path / "v")


def test_speak_survives_undecodable_stderr(tmp_path):
    script = tmp_path / "latin1.py"
    script.write_text("import sys, wave\n"
                      "sys.stderr.buffer.write(b'caf\\xe9 warning\\n')\n"
                      "sys.stdin.read()\n"
                      "w = wave.open(sys.argv[1], 'wb'); w.setnchannels(1); w.setsampwidth(2)\n"
                      "w.setframerate(8000); w.writeframes(b'\\0\\0' * 800); w.close()\n")
    wav = speak([sys.executable, str(script), "{out}"], "Hi", tmp_path / "v")
    assert wav.exists()
    failing = tmp_path / "fail.py"
    failing.write_text("import sys\nsys.stderr.buffer.write(b'caf\\xe9 broke\\n')\nsys.exit(2)\n")
    with pytest.raises(TTSError, match="exit 2: caf\ufffd broke"):
        speak([sys.executable, str(failing), "{out}"], "Hi", tmp_path / "v")


def test_speak_timeout_kills_the_whole_process_group(tmp_path, monkeypatch):
    import annai.audio as audio_mod
    monkeypatch.setattr(audio_mod, "TTS_TIMEOUT", 1)
    pidfile = tmp_path / "engine.pid"
    wrapper = tmp_path / "wrap.sh"
    wrapper.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {pidfile}\nwait\n")
    wrapper.chmod(0o755)
    with pytest.raises(TTSError, match="timed out after 1 s"):
        speak([str(wrapper), "{out}"], "Hi", tmp_path / "v")
    engine = int(pidfile.read_text())
    import os
    import time
    for _ in range(50):  # the engine the wrapper started is gone too, not orphaned
        try:
            os.kill(engine, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(engine, 9)
        pytest.fail("the engine outlived the timeout")


def test_speak_part_files_are_unique(tmp_path, tts_log):
    speak(STDIN_ARGV, "A", tmp_path / "v")
    speak(STDIN_ARGV, "B", tmp_path / "v")
    outs = [c["argv"][c["argv"].index("--out") + 1] for c in tts_log()]
    key = tts_key(STDIN_ARGV, "A")
    assert Path(outs[0]).name.startswith(f".{key}.") and outs[0].endswith(".part.wav")
    assert Path(outs[0]).name != f".{key}.part.wav"  # mkstemp: unique per call


def test_speak_part_file_is_fresh_for_engines_that_refuse_to_overwrite(tmp_path, tts_log,
                                                                      monkeypatch):
    monkeypatch.setenv("FAKE_TTS_MODE", "exclusive")
    wav = speak(STDIN_ARGV, "Hi", tmp_path / "v")
    assert wav.is_file() and [p.name for p in (tmp_path / "v").iterdir()] == [wav.name]


def test_speak_missing_program(tmp_path):
    with pytest.raises(TTSError, match="tts failed for 'Hi': cannot run 'no-such-tts-xyz'"):
        speak(["no-such-tts-xyz", "{out}"], "Hi", tmp_path / "v")


def test_speak_expands_a_leading_tilde_but_not_the_text(tmp_path, tts_log, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    shutil.copy(FAKE_TTS, tmp_path / "home" / "fake_tts.py")
    argv = [sys.executable, "~/fake_tts.py", "--out", "{out}", "--text", "{text}"]
    wav = speak(argv, "~/not a path", tmp_path / "v")
    [call] = tts_log()
    assert call["argv"][0] == str(tmp_path / "home" / "fake_tts.py")
    assert call["text"] == "~/not a path"
    assert wav.name == f"{tts_key(argv, '~/not a path')}.wav"  # keyed by the argv as written

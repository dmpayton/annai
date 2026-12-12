import json
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest
import yaml

from annai import builder
from annai.builder import (
    BuildError, build, ffmpeg_args, parse_size, video_bitrate,
)
from annai.cache import clip_path, sidecar_path, write_sidecar
from annai.models import load_scenario


def make(tmp_path, scenes=None):
    (tmp_path / "sites").mkdir(exist_ok=True)
    (tmp_path / "sites" / "demo.yaml").write_text("base_url: http://x\n")
    scenes = scenes or {
        "a": {"steps": [{"go": "/a"}]},
        "b": {"steps": [{"go": "/b"}]},
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "scenes": scenes}))
    return load_scenario(path)


def record(sc, scene, trim=0.0, duration=2.0):
    p = clip_path(sc, scene)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    write_sidecar(sc, scene, trim_start=trim, duration=duration)


def test_parse_size():
    assert parse_size("10M") == 10 * 1024 * 1024 == 10485760
    assert parse_size("500K") == 500 * 1024
    assert parse_size("123") == 123
    assert parse_size("10m") == 10485760


def test_video_bitrate():
    assert video_bitrate(10485760, 264) == int(10485760 * 8 * 0.95 // 264)


def test_ffmpeg_args():
    out = Path("/o/x.mp4")
    entries = [(Path("/c/a.webm"), 0.8), (Path("/c/b.webm"), 0)]
    tail = ["-map", "[out]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart"]
    fc = ("[0:v]trim=start=0.800,setpts=PTS-STARTPTS,fps=25,scale=1280:720,setsar=1[v0];"
          "[1:v]setpts=PTS-STARTPTS,fps=25,scale=1280:720,setsar=1[v1];"
          "[v0][v1]concat=n=2:v=1:a=0[out]")
    head = ["ffmpeg", "-y", "-i", "/c/a.webm", "-i", "/c/b.webm", "-filter_complex", fc]
    assert ffmpeg_args(entries, out, viewport=(1280, 720), bitrate=None) == head + tail + [
        "-crf", "23", "-preset", "medium", "-an", "/o/x.mp4"]
    assert ffmpeg_args(entries, out, viewport=(1280, 720), bitrate=300000) == head + tail + [
        "-b:v", "300000", "-an", "/o/x.mp4"]


def test_build_missing_scene_raises(tmp_path):
    sc = make(tmp_path)
    record(sc, "a")
    with pytest.raises(BuildError, match="b"):
        build(sc)


def test_build_stale_strict_raises(tmp_path):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    side = sidecar_path(sc, "b")
    data = json.loads(side.read_text())
    data["fingerprint"] = "0" * 64
    side.write_text(json.dumps(data))
    with pytest.raises(BuildError, match="b"):
        build(sc, strict=True)


def stub_run(monkeypatch, calls, rc=0, stderr=""):
    def fake(args, **kw):
        calls.append((args, kw))
        return subprocess.CompletedProcess(args, rc, stdout="", stderr=stderr)
    monkeypatch.setattr(builder.subprocess, "run", fake)


def test_build_stale_nonstrict_warns_and_runs(tmp_path, monkeypatch):
    sc = make(tmp_path)
    record(sc, "a", trim=0.5, duration=2.0)
    record(sc, "b", duration=3.0)
    side = sidecar_path(sc, "b")
    data = json.loads(side.read_text())
    data["fingerprint"] = "0" * 64
    side.write_text(json.dumps(data))
    calls = []
    stub_run(monkeypatch, calls)
    with pytest.warns(UserWarning, match="b"):
        out = build(sc, max_size=10485760)
    assert out == tmp_path / "out" / "t.mp4"
    assert out.parent.is_dir()
    args = calls[0][0]
    assert args[0] == "ffmpeg" and args[-1] == str(out)
    assert args[args.index("-b:v") + 1] == str(video_bitrate(10485760, 4.5))


def test_build_ok_no_warning_default_crf(tmp_path, monkeypatch):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    calls = []
    stub_run(monkeypatch, calls)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        build(sc)
    assert "-crf" in calls[0][0] and "-b:v" not in calls[0][0]


def test_build_ffmpeg_failure_removes_partial(tmp_path, monkeypatch):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    out = tmp_path / "out" / "t.mp4"

    def fake(args, **kw):
        out.write_bytes(b"partial")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="line1\nboom happened")

    monkeypatch.setattr(builder.subprocess, "run", fake)
    with pytest.raises(BuildError, match="boom happened"):
        build(sc)
    assert not out.exists()


def test_build_ffmpeg_missing(tmp_path, monkeypatch):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")

    def boom(*a, **k):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(builder.subprocess, "run", boom)
    with pytest.raises(BuildError, match="ffmpeg not found"):
        build(sc)


def test_build_max_size_zero_duration(tmp_path):
    sc = make(tmp_path)
    record(sc, "a", duration=0.0)
    record(sc, "b", duration=0.0)
    with pytest.raises(BuildError, match="duration"):
        build(sc, max_size=1000)


def test_parse_size_invalid():
    with pytest.raises(ValueError, match="invalid size '10MB'"):
        parse_size("10MB")


@pytest.mark.browser
def test_build_real_ffmpeg(tmp_path):
    ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
    sc = make(tmp_path)
    for scene in ("a", "b"):
        p = clip_path(sc, scene)
        p.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25",
             "-t", "1", "-c:v", "libvpx", "-g", "1000", str(p)],
            check=True, capture_output=True)
    write_sidecar(sc, "a", trim_start=0.4, duration=1.0)
    write_sidecar(sc, "b", trim_start=0.0, duration=1.0)
    out = build(sc)
    assert out.exists()
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(out)],
        check=True, capture_output=True, text=True)
    assert float(probe.stdout) == pytest.approx(1.6, abs=0.1)


@pytest.mark.parametrize("value", ["0", "0M", "-1", "-5K"])
def test_parse_size_rejects_non_positive(value):
    with pytest.raises(ValueError, match=f"invalid size '{value}'"):
        parse_size(value)


@pytest.mark.parametrize("value", ["infM", "1e3K", "1_000", "+5", "nan", "inf", "10MB", "", "1.5.5M"])
def test_parse_size_rejects_odd_forms(value):
    with pytest.raises(ValueError, match="invalid size"):
        parse_size(value)


def test_parse_size_fractional():
    assert parse_size("1.5M") == 1572864
    assert parse_size(" 2k ") == 2048


@pytest.mark.parametrize("value", ["9" * 400, "9" * 400 + "G", "١٢M"])
def test_parse_size_rejects_overflow_and_non_ascii_digits(value):
    with pytest.raises(ValueError, match="invalid size"):
        parse_size(value)

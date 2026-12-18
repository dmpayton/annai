import json
import os
import re
import subprocess
import sys
import time
import warnings
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
import yaml
from moviepy import ColorClip
from PIL import Image

from annai import builder, render
from annai.builder import BuildError, build, parse_size, video_bitrate
from annai.cache import (
    clip_path, compose_fingerprint, manifest_path, read_manifest, read_sidecar, record_fingerprint,
    sidecar_path,
    status, timeline_path, voice_dir, write_sidecar,
)
from annai.models import load_scenario
from annai.settings import DEFAULT_SETTINGS
from annai.render import RenderJob, caption_html, caption_position, render_dir
from annai.timeline import Timeline, save_timeline

VP = (64, 48)



def touch_stills(root, scenes):
    """Stills must exist at load: create an empty placeholder for any that does not."""
    for raw in (scenes or {}).values():
        if isinstance(raw, dict) and isinstance(raw.get("still"), str):
            path = root / raw["still"]
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

def make(tmp_path, scenes=None, lang=None, **extra):
    (tmp_path / "shared").mkdir(exist_ok=True)
    (tmp_path / "shared" / "base.yaml").write_text("base_url: http://x\n")
    scenes = scenes or {
        "a": {"steps": [{"go": "/a"}]},
        "b": {"steps": [{"go": "/b"}]},
    }
    touch_stills(tmp_path, scenes)
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"extends": "shared/base.yaml", "scenes": scenes, **extra}))
    return load_scenario(path, lang=lang)


def make_timeline(sc, scene, start=0.0, end=2.0, captions=()):
    save_timeline(Timeline(
        viewport=sc.viewport, start=start, end=end, steps=[], captions=list(captions),
        cursor=[], clicks=[], highlights=[]), timeline_path(sc, scene))


def record(sc, scene, trim=0.0, duration=2.0, captions=()):
    p = clip_path(sc, scene)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    write_sidecar(sc, scene, fingerprint=record_fingerprint(sc, scene))
    make_timeline(sc, scene, trim, duration, captions)


@pytest.fixture(autouse=True)
def no_clip_io(monkeypatch):
    """The builder plans zooming scenes from the clip's length and the caption PNGs; the fake
    clips and renders here have neither, so stand in for both."""
    monkeypatch.setattr(builder, "clip_duration", lambda path: 1e9)
    monkeypatch.setattr(builder, "caption_array", lambda png: np.zeros((4, 4, 4), np.uint8))


def test_parse_size():
    assert parse_size("10M") == 10 * 1024 * 1024 == 10485760
    assert parse_size("500K") == 500 * 1024
    assert parse_size("123") == 123
    assert parse_size("10m") == 10485760


def test_video_bitrate():
    assert video_bitrate(10485760, 264) == int(10485760 * 8 * 0.95 // 264)


def test_video_bitrate_subtracts_the_audio():
    assert video_bitrate(10485760, 100, 160_000) == int(10485760 * 8 * 0.95 // 100) - 160_000
    with pytest.raises(BuildError, match="--max-size too small for the audio track"):
        video_bitrate(1024 * 1024, 40, 160_000)  # 199 kb/s total, 39 kb/s left
    with pytest.raises(BuildError, match="--max-size too small for the audio track"):
        video_bitrate(100_000, 30, 160_000)  # less than the audio alone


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
    data["record_fingerprint"] = "0" * 64
    side.write_text(json.dumps(data))
    with pytest.raises(BuildError, match="b"):
        build(sc, strict=True)


class FakeClip:
    def __init__(self, duration, size=VP):
        self.duration = duration
        self.size = size

    def close(self):
        pass


@pytest.fixture
def fakes(monkeypatch):
    """Stub the renderer, scene_clip and write_video; record what they were given."""
    calls = {"jobs": [], "write": [], "render": 0, "looks": {}}

    def fake_render(jobs, cache, executable):
        calls["render"] += 1
        calls["jobs"] = list(jobs)
        return {j: cache / "x.png" for j in jobs}

    def fake_scene_clip(video, tl, captions, style, look=DEFAULT_SETTINGS, stage=None):
        calls["looks"][video.stem] = look
        calls.setdefault("stages", []).append(stage)
        # a staged clip is canvas-sized; pass-through, the canvas is the recording
        return FakeClip(tl.end - tl.start, stage.geo.canvas if stage else tl.viewport)

    def fake_write(clips, out, *, bitrate, title=None):
        calls["write"].append((clips, out, bitrate))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")

    monkeypatch.setattr(builder, "render_all", fake_render)
    monkeypatch.setattr(builder, "scene_clip", fake_scene_clip)
    monkeypatch.setattr(builder, "write_video", fake_write)
    return calls


def test_build_stale_nonstrict_warns_and_builds(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a", trim=0.5, duration=2.0)
    record(sc, "b", duration=3.0)
    side = sidecar_path(sc, "b")
    data = json.loads(side.read_text())
    data["record_fingerprint"] = "0" * 64
    side.write_text(json.dumps(data))
    with pytest.warns(UserWarning, match="b"):
        out = build(sc, max_size=10485760)
    assert out == tmp_path / "out" / "t.mp4" and out.exists()
    _, _, bitrate = fakes["write"][0]
    assert bitrate == video_bitrate(10485760, 4.5)


def test_build_ok_no_warning_default_crf(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        build(sc)
    assert fakes["write"][0][2] is None
    assert len(fakes["write"][0][0]) == 2


def test_build_passes_title_to_the_mp4_only_when_set(tmp_path, fakes, monkeypatch):
    seen = []

    def fake_write(clips, out, *, bitrate, title=None):
        seen.append(title)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")

    monkeypatch.setattr(builder, "write_video", fake_write)
    for title in ("Tour", None):
        sub = tmp_path / str(title)
        sub.mkdir()
        sc = make(sub, **({"title": title} if title else {}))
        record(sc, "a")
        record(sc, "b")
        build(sc)
    assert seen == ["Tour", None]


def test_build_with_missing_bare_executable_only_fails_when_rendering(tmp_path, monkeypatch):
    monkeypatch.delenv("ANNAI_CHROMIUM", raising=False)
    Image.new("RGB", (64, 48)).save(tmp_path / "a.png")
    plain = {"a": {"still": "a.png", "hold": 1}}
    sc = make(tmp_path, plain, browser={"executable": "no-such-chromium-xyz"})
    monkeypatch.setattr(builder, "write_video", lambda clips, out, *, bitrate, title=None: (out.parent.mkdir(parents=True, exist_ok=True), out.write_bytes(b"mp4")))
    monkeypatch.setattr(builder, "image_clip", lambda *a, **k: FakeClip(1.0))
    assert build(sc).exists()  # nothing to render: no browser, no lookup
    sub = tmp_path / "r"
    sub.mkdir()
    Image.new("RGB", (64, 48)).save(sub / "a.png")
    sc2 = make(sub, {"a": {"still": "a.png", "caption": "Hi"}},
               browser={"executable": "no-such-chromium-xyz"})
    with pytest.raises(BuildError, match=r"t\.yaml: key 'browser.executable': 'no-such-chromium-xyz'.*PATH"):
        build(sc2)


def test_build_writes_manifest_and_status_ok(tmp_path, fakes):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a", "caption": "Hi"}]}, "b": {"steps": [{"go": "/b"}]}})
    record(sc, "a")
    record(sc, "b")
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}
    build(sc)
    manifest = read_manifest(sc)
    assert manifest_path(sc) == tmp_path / ".build" / "t" / "manifest.json"
    assert "T" in manifest["built_at"]
    assert manifest["scenes"] == {
        n: {"record": record_fingerprint(sc, n), "take": read_sidecar(sc, n)["take"],
            "compose": compose_fingerprint(sc, n)} for n in ("a", "b")}
    assert status(sc) == {"a": "ok", "b": "ok"}
    edited = make(tmp_path, {"a": {"steps": [{"go": "/a", "caption": "Bye"}]}, "b": {"steps": [{"go": "/b"}]}})
    assert status(edited) == {"a": "rebuild", "b": "ok"}


def test_build_manifest_records_max_size_and_reencodes_on_change(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    build(sc, max_size=10485760)
    assert read_manifest(sc)["max_size"] == 10485760
    assert status(sc) == {"a": "ok", "b": "ok"}  # status ignores the cap
    build(sc, max_size=1048576)  # a different cap: encoded again
    assert len(fakes["write"]) == 2
    assert fakes["write"][1][2] == video_bitrate(1048576, 4.0)
    assert read_manifest(sc)["max_size"] == 1048576
    build(sc)
    assert len(fakes["write"]) == 3 and fakes["write"][2][2] is None
    assert read_manifest(sc)["max_size"] is None


def test_build_sidecar_gone_after_status_records_no_fingerprint(tmp_path, fakes, monkeypatch):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    real = builder.status

    def status_then_lose_sidecar(sc):
        states = real(sc)
        sidecar_path(sc, "b").unlink()
        return states

    monkeypatch.setattr(builder, "status", status_then_lose_sidecar)
    build(sc)
    assert read_manifest(sc)["scenes"]["b"]["record"] is None
    assert status(sc) == {"a": "ok", "b": "missing"}


def test_build_rerecord_same_inputs_needs_rebuild(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    build(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}
    record(sc, "a")  # a new take, inputs unchanged (e.g. the app changed)
    assert status(sc) == {"a": "rebuild", "b": "ok"}
    build(sc)
    assert read_manifest(sc)["scenes"]["a"]["take"] == read_sidecar(sc, "a")["take"]
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_build_manifest_keeps_stale_scene_stale(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    side = sidecar_path(sc, "b")
    data = json.loads(side.read_text())
    data["record_fingerprint"] = "0" * 64
    side.write_text(json.dumps(data))
    with pytest.warns(UserWarning, match="b"):
        build(sc)
    assert read_manifest(sc)["scenes"]["b"]["record"] == "0" * 64  # the sidecar's, not the current fp
    assert status(sc) == {"a": "ok", "b": "stale"}


def test_build_manifest_cards_and_stills_have_no_record(tmp_path, fakes, stills):
    Image.new("RGB", (8, 8)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"s": {"still": "pic.png"}}, intro={"card": "T"})
    assert status(sc) == {"_intro": "rebuild", "s": "rebuild"}
    build(sc)
    assert read_manifest(sc)["scenes"]["s"] == {
        "record": None, "take": None, "compose": compose_fingerprint(sc, "s")}
    assert status(sc) == {"_intro": "ok", "s": "ok"}
    edited = make(tmp_path, {"s": {"still": "pic.png"}}, intro={"card": "Other"})
    assert status(edited) == {"_intro": "rebuild", "s": "ok"}


def test_build_one_render_job_per_distinct_text(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a", captions=[(0.2, "Hello"), (1.0, "World")])
    record(sc, "b", captions=[(0.2, "Hello")])
    build(sc)
    assert fakes["render"] == 1
    texts = {j.html for j in fakes["jobs"]}
    assert len(fakes["jobs"]) == 2 == len(texts)
    assert all(j.element == "#wrap" and j.transparent for j in fakes["jobs"])
    assert all(j.viewport == sc.viewport for j in fakes["jobs"])


def test_build_same_caption_text_with_different_looks_gets_two_jobs(tmp_path, fakes):
    scenes = {
        "a": {"steps": [{"go": "/a"}]},
        "b": {"steps": [{"go": "/b"}], "style": {"caption": {"color": "#123456"}}},
    }
    sc = make(tmp_path, scenes)
    record(sc, "a", captions=[(0.2, "Same")])
    record(sc, "b", captions=[(0.2, "Same")])
    build(sc)
    htmls = [j.html for j in fakes["jobs"]]
    assert len(htmls) == 2 and len({j.key for j in fakes["jobs"]}) == 2
    assert sum("color:#123456" in h for h in htmls) == 1


def test_build_still_caption_uses_its_scene_look(tmp_path, fakes, stills):
    scenes = {"s": {"still": "s.png", "caption": "Hi", "style": {"caption": {"size": 50}}}}
    sc = make(tmp_path, scenes)
    build(sc)
    assert any("font-size:50px" in (j.html or "") for j in fakes["jobs"])


def test_build_write_failure_is_build_error_and_keeps_old_mp4(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    out = tmp_path / "out" / "t.mp4"
    out.parent.mkdir()
    out.write_bytes(b"old")

    def boom(clips, out, *, bitrate):
        raise OSError("disk on fire")

    monkeypatch.setattr(builder, "write_video", boom)
    with pytest.raises(BuildError, match="disk on fire"):
        build(sc)
    assert out.read_bytes() == b"old"
    assert read_manifest(sc) is None  # no manifest for a build that did not finish
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}


def test_build_render_error_is_build_error(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path)
    record(sc, "a", captions=[(0.2, "Hi")])
    record(sc, "b")

    def boom(jobs, cache, executable):
        raise render.RenderError("no chromium")

    monkeypatch.setattr(builder, "render_all", boom)
    with pytest.raises(BuildError, match="no chromium"):
        build(sc)
    assert not (tmp_path / "out" / "t.mp4").exists()


def test_build_max_size_zero_duration(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a", duration=0.0)
    record(sc, "b", duration=0.0)
    with pytest.raises(BuildError, match="duration"):
        build(sc, max_size=1000)


def test_parse_size_invalid():
    with pytest.raises(ValueError, match="invalid size '10MB'"):
        parse_size("10MB")


def grey_webm(path, duration=1.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    ColorClip(VP, color=(200, 200, 200), duration=duration).write_videofile(
        str(path), fps=25, codec="libvpx", audio=False, logger=None)


def decode_frame(path, t):
    proc = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-ss", str(t), "-i", str(path),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True)
    return np.frombuffer(proc.stdout, np.uint8).reshape(VP[1], VP[0], 3)


def test_build_end_to_end_without_browser(tmp_path, monkeypatch):
    sc = make(tmp_path, viewport="64x48")
    for name in ("a", "b"):
        grey_webm(clip_path(sc, name))
        write_sidecar(sc, name, fingerprint=record_fingerprint(sc, name))
    make_timeline(sc, "a", 0.0, 1.0, captions=[(0.0, "Hello")])
    make_timeline(sc, "b", 0.0, 1.0)
    # seed the cache with a dark caption PNG under the key the build will compute
    job = RenderJob(caption_html("Hello", sc.style, VP), None, VP, "#wrap", True)
    render_dir(sc).mkdir(parents=True)
    Image.new("RGBA", (VP[0], 20), (0, 0, 0, 255)).save(render_dir(sc) / f"{job.key}.png")

    def no_browser():
        raise AssertionError("Chromium must not launch when captions are cached")

    monkeypatch.setattr(render, "sync_playwright", no_browser)
    out = build(sc)
    assert out.exists()
    _, y = caption_position((VP[0], 20), VP)
    inside = decode_frame(out, 0.5)[min(y + 10, VP[1] - 1), VP[0] // 2].mean()
    outside = decode_frame(out, 0.5)[2, VP[0] // 2].mean()
    assert inside < 60 < 150 < outside
    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(out)],
                          capture_output=True, text=True).stderr
    h, m, sec = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info).groups()
    assert int(h) * 3600 + int(m) * 60 + float(sec) == pytest.approx(2.0, abs=0.1)
    assert sorted(p.name for p in out.parent.iterdir()) == ["t.mp4"]  # no temp files
    assert "Audio:" not in info  # no music: no audio stream, as before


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


# --- cards and stills (rendered at build) -------------------------------------

@pytest.fixture
def stills(monkeypatch, fakes):
    """Record image_clip / fit_image calls; return a FakeClip with the requested duration."""
    calls = {"image": [], "fit": [], "looks": []}

    def fake_image_clip(image, duration, captions, viewport, look=DEFAULT_SETTINGS, stage=None,
                        scale=1.0):
        calls["image"].append((image, duration, captions, viewport))
        calls["looks"].append(look)
        return FakeClip(duration)

    def fake_fit(path, viewport):
        calls["fit"].append((path, viewport))
        return np.zeros((viewport[1], viewport[0], 3), np.uint8)

    monkeypatch.setattr(builder, "image_clip", fake_image_clip)
    monkeypatch.setattr(builder, "fit_image", fake_fit)
    monkeypatch.setattr(builder, "_exact", lambda png, size: png)  # fake renders write no PNG
    return calls


def test_build_card_is_an_opaque_render_job(tmp_path, fakes, stills):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, intro={"card": "Hello", "subtitle": "Sub"})
    record(sc, "a")
    build(sc)
    (job,) = [j for j in fakes["jobs"] if j.element is None]
    assert job.html is not None and "Hello" in job.html and "Sub" in job.html
    assert not job.transparent and job.viewport == sc.viewport and job.blur == ()
    image, duration, captions, viewport = stills["image"][0]
    assert image == tmp_path / ".build" / "t" / "clips" / "render" / "x.png"
    assert duration == DEFAULT_SETTINGS.timing.card_hold and captions == [] and viewport == sc.viewport
    assert [c.duration for c in fakes["write"][0][0]] == [DEFAULT_SETTINGS.timing.card_hold, 2.0]


def test_build_html_still_is_a_file_job_with_blur(tmp_path, fakes, stills):
    (tmp_path / "page.html").write_text("<h1>x</h1>")
    sc = make(tmp_path, {"s": {"still": "page.html", "caption": "Look", "hold": "2s"}},
              blur=[".secret"])
    build(sc)
    (job,) = [j for j in fakes["jobs"] if j.file is not None]
    assert job.file == tmp_path / "page.html" and job.html is None
    assert job.blur == (".secret",) and not job.transparent and job.element is None
    image, duration, captions, _ = stills["image"][0]
    assert duration == 2.0
    assert [(s, e) for s, e, _ in captions] == [(0.0, 2.0)]  # caption spans the whole still
    assert any(j.element == "#wrap" and "Look" in j.html for j in fakes["jobs"])
    assert stills["fit"] == []


def test_build_svg_still_goes_through_still_html(tmp_path, fakes, stills):
    (tmp_path / "pic.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    sc = make(tmp_path, {"s": {"still": "pic.svg"}}, blur=[".b"])
    build(sc)
    (job,) = fakes["jobs"]
    assert job.html is not None and "data:image/svg+xml" in job.html and job.blur == (".b",)
    assert stills["image"][0][1] == DEFAULT_SETTINGS.timing.still_hold


def test_build_png_still_uses_fit_image(tmp_path, fakes, stills):
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"s": {"still": "pic.png"}})
    build(sc)
    assert fakes["jobs"] == []
    assert stills["fit"] == [(tmp_path / "pic.png", sc.viewport)]
    image, duration, _, _ = stills["image"][0]
    assert isinstance(image, np.ndarray) and duration == DEFAULT_SETTINGS.timing.still_hold


def test_build_unexpected_error_becomes_build_error(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")

    def boom(*args, **kw):
        raise KeyError("oops")

    monkeypatch.setattr(builder, "scene_clip", boom)
    with pytest.raises(BuildError, match=r"^cannot build t\.mp4: KeyError: 'oops'"):
        build(sc)


def test_build_error_messages_pass_through(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path)
    record(sc, "a", captions=[(0.2, "Hi")])
    record(sc, "b")

    def boom(*args, **kw):
        raise render.RenderError("no chromium")

    monkeypatch.setattr(builder, "render_all", boom)
    with pytest.raises(BuildError) as info:
        build(sc)
    assert str(info.value) == "no chromium"


# --- card styling (Task 8b) ----------------------------------------------------

def test_build_card_hold_overrides_card_hold(tmp_path, fakes, stills):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}},
              intro={"card": "Hi", "hold": "1.5s"}, outro={"card": "Bye"})
    record(sc, "a")
    build(sc)
    assert [d for _, d, _, _ in stills["image"]] == [1.5, DEFAULT_SETTINGS.timing.card_hold]


def test_build_html_card_is_a_file_job(tmp_path, fakes, stills):
    (tmp_path / "page.html").write_text("<body style='background:#0f0'></body>")
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, intro={"html": "page.html", "hold": 2},
              blur=[".secret"])
    record(sc, "a")
    build(sc)
    (job,) = [j for j in fakes["jobs"] if j.element is None]
    assert job.file == tmp_path / "page.html" and job.html is None
    assert not job.transparent and job.blur == ()
    assert stills["image"][0][1] == 2.0


def test_build_card_uses_scenario_style_over_base(tmp_path, fakes, stills):
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"s": {"still": "pic.png", "caption": "Cap"}},
              intro={"card": "Hi"}, style={"accent": "#0a0b0c", "caption_font": "Georgia"})
    build(sc)
    (card,) = [j for j in fakes["jobs"] if j.element is None]
    assert "#0a0b0c" in card.html and "Georgia" in card.html
    (cap,) = [j for j in fakes["jobs"] if j.element == "#wrap"]
    assert "Georgia" in cap.html  # captions use the effective style too


def _card_variants(tmp_path):
    """name -> (scenario extra keys, mutate files) pairs, each changing one card input."""
    Image.new("RGB", (8, 8), "red").save(tmp_path / "bg.png")
    (tmp_path / "l.svg").write_text("<svg id='1'/>")
    (tmp_path / "tpl.html").write_text("<h1>{{title}}</h1>")
    (tmp_path / "page.html").write_text("<body>1</body>")
    return {
        "accent": ({"card": "T", "accent": "#000001"}, {"card": "T", "accent": "#000002"}, None),
        "background": ({"card": "T", "background": "bg.png"}, None,
                       lambda: Image.new("RGB", (8, 8), "blue").save(tmp_path / "bg.png")),
        "text_color": ({"card": "T", "text_color": "#000001"}, {"card": "T", "text_color": "#000002"}, None),
        "font": ({"card": "T", "font": "Georgia"}, {"card": "T", "font": "Verdana"}, None),
        "logo": ({"card": "T", "logo": "l.svg"}, None, lambda: (tmp_path / "l.svg").write_text("<svg id='2'/>")),
        "hold": ({"card": "T", "hold": 1}, {"card": "T", "hold": 2}, None),
        "template": ({"card": "T"}, None, lambda: (tmp_path / "tpl.html").write_text("<h2>{{title}}</h2>")),
        "html": ({"html": "page.html"}, None, lambda: (tmp_path / "page.html").write_text("<body>2</body>")),
    }


@pytest.mark.parametrize("which", ["accent", "background", "text_color", "font", "logo", "hold",
                                   "template", "html"])
def test_card_inputs_change_render_key_or_duration(tmp_path, fakes, stills, which):
    before, after, mutate = _card_variants(tmp_path)[which]
    style = {"style": {"card_template": "tpl.html"}} if which == "template" else {}

    def run(card):
        stills["image"].clear()
        sc = make(tmp_path, {"s": {"still": "bg.png"}}, intro=card, **style)
        build(sc)
        (job,) = [j for j in fakes["jobs"] if j.element is None and j.file != tmp_path / "bg.png"]
        return job.key, stills["image"][0][1], compose_fingerprint(sc, "_intro")

    first = run(before)
    if mutate:
        mutate()
    second = run(after or before)
    assert first[:2] != second[:2]
    assert first[2] != second[2]


def test_build_scenario_style_logo_false_hides_base_logo(tmp_path, fakes, stills):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")

    def card_html(**extra):
        sc = make(tmp_path, {"s": {"still": "pic.png"}}, intro={"card": "Hi"}, **extra)
        (tmp_path / "shared" / "base.yaml").write_text("base_url: http://x\nstyle: {logo: logo.svg}\n")
        sc = load_scenario(sc.path)
        build(sc)
        (job,) = [j for j in fakes["jobs"] if j.element is None]
        return job.html

    assert '<img class="logo"' in card_html()
    assert '<img class="logo"' not in card_html(style={"logo": False})


# --- final review: planning errors are BuildErrors; clip size must match viewport ---


def test_build_still_gone_after_load_is_build_error(tmp_path, fakes, stills):
    (tmp_path / "pic.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    sc = make(tmp_path, {"s": {"still": "pic.svg"}})
    (tmp_path / "pic.svg").unlink()  # removed between load and build
    with pytest.raises(BuildError, match=r"^cannot build t\.mp4: FileNotFoundError"):
        build(sc)


def test_build_card_render_error_while_planning_is_build_error(tmp_path, monkeypatch, fakes, stills):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, intro={"card": "Hi"})
    record(sc, "a")

    def boom(*args, **kw):
        raise render.RenderError("cannot read card template")

    monkeypatch.setattr(builder, "render_card", boom)
    with pytest.raises(BuildError, match="^cannot read card template$"):
        build(sc)


def test_rerecord_hint_names_the_language(tmp_path, fakes):
    sc = make(tmp_path, viewport="64x48", languages=["en-us"], lang="en-us")
    record(sc, "a")
    record(sc, "b")
    resized = make(tmp_path, viewport="32x24", languages=["en-us"], lang="en-us")
    with pytest.warns(UserWarning, match="stale"), pytest.raises(
            BuildError, match=r"Re-record them: annai record t\.yaml a b --lang en-us$"):
        build(resized)


def test_build_clip_recorded_at_other_viewport_fails_even_when_not_strict(tmp_path, fakes):
    sc = make(tmp_path, viewport="64x48")
    record(sc, "a")
    record(sc, "b")
    resized = make(tmp_path, viewport="32x24")  # both scenes now stale, clips still 64x48
    with pytest.warns(UserWarning, match="stale"), pytest.raises(
            BuildError, match=r"^scenes recorded at another size than the scenario viewport "
                              r"32x24: a \(64x48\), b \(64x48\)\. Re-record them: "
                              r"annai record t\.yaml a b$"):
        build(resized)
    assert fakes["write"] == [] and fakes["render"] == 0
    assert read_manifest(resized) is None


def test_build_clip_frame_size_differs_from_viewport_fails(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path, viewport="64x48")
    record(sc, "a")
    record(sc, "b")
    monkeypatch.setattr(builder, "scene_clip",
                        lambda video, tl, captions, style, look=None, stage=None: FakeClip(1.0, (32, 24)))
    with pytest.raises(BuildError, match=r"scene a: clip frames are 32x24, scenario viewport is "
                                         r"64x48\. Re-record it: annai record t\.yaml a$"):
        build(sc)
    assert fakes["write"] == []


def test_build_prunes_unused_renders(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a", captions=[(0.2, "Hi")])
    record(sc, "b")
    cache = render_dir(sc)
    cache.mkdir(parents=True)
    (cache / "x.png").write_bytes(b"used")  # what the fake renderer returns
    (cache / "old.png").write_bytes(b"from a previous caption")
    (cache / "notes.txt").write_text("not ours")
    build(sc)
    assert sorted(p.name for p in cache.iterdir()) == ["notes.txt", "x.png"]


def test_build_failure_prunes_nothing(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path)
    record(sc, "a")
    record(sc, "b")
    cache = render_dir(sc)
    cache.mkdir(parents=True)
    (cache / "old.png").write_bytes(b"x")
    monkeypatch.setattr(builder, "write_video", lambda *a, **kw: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(BuildError):
        build(sc)
    assert (cache / "old.png").exists()


# --- the timing block ----------------------------------------------------------

def test_build_still_and_card_holds_from_timing(tmp_path, fakes, stills):
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "pic.png"},
                         "h": {"still": "pic.png", "hold": "1s"}},
              intro={"card": "Hi"}, outro={"card": "Bye", "hold": "2s"},
              timing={"still_hold": "4s", "card_hold": "3.5s", "fade": "0.6s"})
    record(sc, "a")
    build(sc)
    assert [d for _, d, _, _ in stills["image"]] == [3.5, 1.0, 4.0, 2.0]  # _intro, h, s, _outro
    assert all(look.timing.fade == 0.6 for look in stills["looks"])
    assert fakes["looks"]["a"].timing.fade == 0.6 and fakes["looks"]["a"].timing.still_hold == 4.0


# --- output.scale ----------------------------------------------------------------

def test_build_scale_two_render_jobs_are_scaled(tmp_path, monkeypatch, fakes, stills):
    monkeypatch.setattr(builder, "scene_clip",
                        lambda video, tl, captions, style, look=None, stage=None: FakeClip(2.0, (128, 96)))
    (tmp_path / "page.html").write_text("<h1>x</h1>")
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]},
                         "s": {"still": "page.html", "caption": "Look"}},
              viewport="64x48", output={"scale": 2}, intro={"card": "Hello"})
    record(sc, "a", captions=[(0.2, "Hi")])
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=2.0, steps=[],
                           captions=[(0.2, "Hi")], cursor=[], clicks=[], highlights=[], scale=2),
                  timeline_path(sc, "a"))
    build(sc)
    assert fakes["jobs"] and {j.scale for j in fakes["jobs"]} == {2.0}
    assert {j.viewport for j in fakes["jobs"]} == {(64, 48)}  # CSS px; the PNGs are 2x
    assert {vp for _, _, _, vp in stills["image"]} == {(128, 96)}


def test_build_scale_one_render_jobs_keep_scale_one(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a", captions=[(0.2, "Hi")])
    record(sc, "b")
    build(sc)
    assert fakes["jobs"] and {j.scale for j in fakes["jobs"]} == {1.0}


def test_build_scene_recorded_at_another_scale_fails_before_rendering(tmp_path, fakes):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="64x48")
    record(sc, "a")
    doubled = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="64x48", output={"scale": 2})
    assert status(doubled) == {"a": "stale"}
    with pytest.warns(UserWarning, match="stale"), pytest.raises(
            BuildError, match=r"^scenes recorded at another scale than output\.scale 2: a \(scale 1\)\. "
                              r"Re-record them: annai record t\.yaml a$"):
        build(doubled)
    assert fakes["write"] == [] and fakes["render"] == 0


def test_build_scale_two_clip_frames_must_be_twice_the_viewport(tmp_path, monkeypatch, fakes):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="64x48", output={"scale": 2})
    record(sc, "a")
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=2.0, steps=[], captions=[],
                           cursor=[], clicks=[], highlights=[], scale=2), timeline_path(sc, "a"))
    monkeypatch.setattr(builder, "scene_clip",
                        lambda video, tl, captions, style, look=None, stage=None: FakeClip(1.0, (64, 48)))
    with pytest.raises(BuildError, match=r"scene a: clip frames are 64x48, expected 128x96 "
                                         r"\(viewport 64x48 at scale 2\)\. Re-record it"):
        build(sc)


def test_build_scale_two_frame_sizes_match_everywhere(tmp_path, monkeypatch):
    """An intro card, a raster still and a captioned recorded scene at scale 2, with the clip
    and the render cache seeded (no browser): every clip the writer gets is 128x96."""
    Image.new("RGB", (40, 40), (200, 0, 0)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}], "caption": "Hello"},
                         "p": {"still": "pic.png", "hold": "1s"}},
              viewport="64x48", output={"scale": 2}, intro={"card": "Hi", "hold": 1})
    big = (128, 96)
    path = clip_path(sc, "a")
    path.parent.mkdir(parents=True, exist_ok=True)
    ColorClip(big, color=(200, 200, 200), duration=1.0).write_videofile(
        str(path), fps=25, codec="libvpx", audio=False, logger=None)
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=1.0, steps=[], captions=[],
                           cursor=[(0.1, 10.0, 10.0)], clicks=[], highlights=[], scale=2),
                  timeline_path(sc, "a"))
    real_render = builder.render_all

    def seeded(jobs, cache, executable):  # what Chromium writes: CSS size times the job's scale
        jobs = list(jobs)
        cache.mkdir(parents=True, exist_ok=True)
        for job in jobs:
            w, h = (round(v * job.scale) for v in job.viewport)
            if job.transparent:
                Image.new("RGBA", (w // 2, h // 3), (0, 0, 0, 255)).save(cache / f"{job.key}.png")
            else:
                Image.new("RGB", (w, h), (0, 0, 255)).save(cache / f"{job.key}.png")
        return real_render(jobs, cache, executable)

    sizes = []
    real_write = builder.write_video

    def write(clips, out, *, bitrate):
        sizes.extend(tuple(c.size) for c in clips)
        return real_write(clips, out, bitrate=bitrate)

    monkeypatch.setattr(builder, "render_all", seeded)
    monkeypatch.setattr(builder, "write_video", write)
    out = build(sc)
    assert sizes == [big, big, big]
    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(out)],
                          capture_output=True, text=True).stderr
    assert "128x96" in info


def test_output_scale_alone_rebuilds_cards_and_stills(tmp_path, fakes, stills):
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")
    scenes = {"s": {"still": "pic.png"}}
    sc = make(tmp_path, scenes, intro={"card": "Hi"})
    build(sc)
    assert status(sc) == {"_intro": "ok", "s": "ok"}
    doubled = make(tmp_path, scenes, intro={"card": "Hi"}, output={"scale": 2})
    assert status(doubled) == {"_intro": "rebuild", "s": "rebuild"}
    assert compose_fingerprint(make(tmp_path, scenes, intro={"card": "Hi"}, output={"scale": 1}),
                               "s") == compose_fingerprint(sc, "s")


def test_build_lists_every_scene_recorded_at_another_scale(tmp_path, fakes):
    sc = make(tmp_path, viewport="64x48")
    record(sc, "a")
    record(sc, "b")
    doubled = make(tmp_path, viewport="64x48", output={"scale": 2})
    with pytest.warns(UserWarning, match="stale"), pytest.raises(
            BuildError, match=r"^scenes recorded at another scale than output\.scale 2: a \(scale 1\), "
                              r"b \(scale 1\)\. Re-record them: annai record t\.yaml a b$"):
        build(doubled)
    assert fakes["render"] == 0


# --- the canvas: cards, captions and the stage ---------------------------------------------

def test_exact_keeps_a_png_of_the_canvas_size_and_resizes_others(tmp_path):
    png = tmp_path / "c.png"
    Image.new("RGB", (40, 30), (0, 0, 255)).save(png)
    assert builder._exact(png, (40, 30)) == png
    arr = builder._exact(png, (41, 30))
    assert arr.shape == (30, 41, 3) and tuple(arr[15, 20]) == (0, 0, 255)


def test_card_job_for_defaults_equals_the_golden_key(tmp_path, fakes, stills):
    from compat_fixture import GOLDEN_RENDER, project
    sc = load_scenario(project(tmp_path, state=True))
    for scene in ("inbox", "compose"):
        (sc.root / "clips" / "compat" / f"{scene}.webm").write_bytes(b"x")
    build(sc)
    keys = {j.key for j in fakes["jobs"]}
    assert GOLDEN_RENDER["intro"] in keys


def test_build_passes_the_geometry_to_every_clip(tmp_path, monkeypatch, fakes, stills):
    seen = []

    def fake_scene_clip(video, tl, captions, style, look=None, stage=None):
        seen.append(stage)
        return FakeClip(2.0, stage.geo.canvas)

    monkeypatch.setattr(builder, "scene_clip", fake_scene_clip)
    real = stills["image"]

    def fake_image_clip(image, duration, captions, frame, look=DEFAULT_SETTINGS, stage=None,
                        scale=1.0):
        real.append((image, duration, captions, frame))
        seen.append(stage)
        return FakeClip(duration, stage.geo.canvas)

    monkeypatch.setattr(builder, "image_clip", fake_image_clip)
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "p": {"still": "pic.png"}},
              viewport="64x48", output={"size": "128x96"}, intro={"card": "Hi"})
    record(sc, "a")
    with pytest.warns(UserWarning, match="upscales"):
        build(sc)
    assert len(seen) == 3 and all(s is not None for s in seen)
    card, scene, still = seen
    assert scene.geo.canvas == (128, 96) and scene.geo.page == (64, 48)
    assert still.geo == scene.geo
    assert card.geo.canvas == (128, 96) and card.geo.passthrough  # cards fill the canvas
    # card and caption jobs render at the canvas CSS size with device scale u
    assert [(j.viewport, j.scale) for j in fakes["jobs"]] == [((64, 48), 2.0)]
    assert [frame for _, _, _, frame in real] == [(128, 96), (64, 48)]  # the card, the page


def test_build_captions_render_at_the_canvas_css_width(tmp_path, fakes):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="64x48",
              output={"size": "720p", "aspect": "9:16"})
    record(sc, "a", captions=[(0.2, "Hi")])
    with pytest.warns(UserWarning, match="upscales"):
        build(sc)
    (job,) = fakes["jobs"]
    # canvas 720x1280, u = 720 / 48 = 15: CSS 48x85 (round(1280 / 15) = 85)
    assert job.viewport == (48, 85) and job.scale == 15.0
    assert "body { width: 48px; }" in job.html


def test_upscale_warning_text(tmp_path, monkeypatch, fakes, stills):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="1280x720",
              output={"size": "1080p"})
    record(sc, "a")
    monkeypatch.setattr(builder, "scene_clip", lambda *a, **k: FakeClip(2.0, (1920, 1080)))
    with pytest.warns(UserWarning) as caught:
        build(sc)
    texts = [str(w.message) for w in caught]
    assert texts.count("output 1920x1080 upscales the 1280x720 recording; set output.scale: 2") == 1


def test_no_upscale_warning_when_downscaling(tmp_path, monkeypatch, fakes, stills):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="1280x720",
              output={"size": "720p", "aspect": "9:16"})
    record(sc, "a")
    monkeypatch.setattr(builder, "scene_clip", lambda *a, **k: FakeClip(2.0, (720, 1280)))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        build(sc)


def test_card_resized_to_the_canvas_and_frame_sizes_match(tmp_path, monkeypatch):
    """1366x768 into 1080p: u = 1.40625, the card renders at 1365x768 CSS (1919.5 px), is
    resized to exactly 1920x1080, and every clip the writer gets is 1920x1080."""
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}], "caption": "Hello"}},
              viewport="1366x768", output={"size": "1080p"}, intro={"card": "Hi", "hold": 1})
    path = clip_path(sc, "a")
    path.parent.mkdir(parents=True, exist_ok=True)
    ColorClip((1366, 768), color=(200, 200, 200), duration=0.4).write_videofile(
        str(path), fps=25, codec="libvpx", audio=False, logger=None)
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=0.4, steps=[], captions=[],
                           cursor=[(0.1, 10.0, 10.0)], clicks=[], highlights=[]),
                  timeline_path(sc, "a"))
    real_render = builder.render_all
    rendered = {}

    def seeded(jobs, cache, executable):  # what Chromium writes: CSS size times the scale
        jobs = list(jobs)
        cache.mkdir(parents=True, exist_ok=True)
        for job in jobs:
            w, h = (int(v * job.scale) for v in job.viewport)  # truncated: a pixel short
            rendered[job.transparent] = (job.viewport, job.scale, (w, h))
            if job.transparent:
                Image.new("RGBA", (w // 2, h // 8), (0, 0, 0, 255)).save(cache / f"{job.key}.png")
            else:
                Image.new("RGB", (w, h), (0, 0, 255)).save(cache / f"{job.key}.png")
        return real_render(jobs, cache, executable)

    sizes = []
    real_write = builder.write_video

    def write(clips, out, *, bitrate):
        sizes.extend(tuple(c.size) for c in clips)
        return real_write(clips, out, bitrate=bitrate)

    monkeypatch.setattr(builder, "render_all", seeded)
    monkeypatch.setattr(builder, "write_video", write)
    with pytest.warns(UserWarning, match="upscales the 1366x768 recording"):
        out = build(sc)
    assert rendered[False] == ((1365, 768), 1.40625, (1919, 1080))
    assert sizes == [(1920, 1080), (1920, 1080)]
    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(out)],
                          capture_output=True, text=True).stderr
    assert "1920x1080" in info


def test_staged_clip_of_another_size_is_a_build_error(tmp_path, monkeypatch, fakes):
    from annai.compose import FrameSizeError

    def wrong(video, tl, captions, style, look=None, stage=None):
        raise FrameSizeError((32, 24), stage.geo.page)

    monkeypatch.setattr(builder, "scene_clip", wrong)
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]}}, viewport="64x48",
              output={"size": "64x64"})
    record(sc, "a")
    with pytest.raises(BuildError, match=r"^scene a: clip frames are 32x24, scenario viewport is "
                                         r"64x48\. Re-record it: annai record t\.yaml a$"):
        build(sc)


# --- the build-wide staging decision (Task 13) ----------------------------------------------

def staging(tmp_path, monkeypatch, fakes, stills, steps, **extra):
    """Build a zoomable scene ``a`` (a click logged at 1.0 s), a PNG still and an intro card on
    a pass-through canvas; return each clip's StageInputs: card, scene, still."""
    seen = []

    def fake_scene_clip(video, tl, captions, style, look=None, stage=None):
        seen.append(stage)
        return FakeClip(tl.end - tl.start, stage.geo.canvas)

    def fake_image_clip(image, duration, captions, frame, look=DEFAULT_SETTINGS, stage=None,
                        scale=1.0):
        seen.append(stage)
        return FakeClip(duration, stage.geo.canvas)

    monkeypatch.setattr(builder, "scene_clip", fake_scene_clip)
    monkeypatch.setattr(builder, "image_clip", fake_image_clip)
    Image.new("RGB", (10, 10)).save(tmp_path / "pic.png")
    sc = make(tmp_path, {"a": {"steps": steps}, "p": {"still": "pic.png"}},
              viewport="64x48", intro={"card": "Hi"}, **extra)
    record(sc, "a")
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=2.0,
                           steps=[(i + 1, 0.5 * i) for i in range(len(steps))], captions=[],
                           cursor=[(0.2, 10.0, 10.0)], clicks=[(1.0, 40.0, 20.0)],
                           highlights=[]), timeline_path(sc, "a"))
    build(sc)
    assert len(seen) == 3 and seen[1].geo.passthrough
    return seen


def test_a_zooming_scene_stages_every_clip(tmp_path, monkeypatch, fakes, stills):
    card, scene, still = staging(tmp_path, monkeypatch, fakes, stills,
                                 [{"go": "/a"}, {"click": "#b"}], style={"zoom": {"auto": True}})
    assert card.force_staged and scene.force_staged and still.force_staged
    assert scene.plan is not None and scene.rects is not None
    assert scene.rects.shape == (50, 4)  # 2 s at 25 fps
    assert still.rects is None and still.plan is None


def test_without_zoom_nothing_is_staged(tmp_path, monkeypatch, fakes, stills):
    card, scene, still = staging(tmp_path, monkeypatch, fakes, stills,
                                 [{"go": "/a"}, {"click": "#b"}])
    assert not (card.force_staged or scene.force_staged or still.force_staged)
    assert scene.plan is None and scene.rects is None  # scene_clip plans it itself


def test_a_scene_whose_only_zoom_is_out_stages_nothing(tmp_path, monkeypatch, fakes, stills):
    card, scene, still = staging(tmp_path, monkeypatch, fakes, stills,
                                 [{"go": "/a"}, {"zoom": "out"}])
    assert not (card.force_staged or scene.force_staged or still.force_staged)
    assert scene.plan is not None and scene.rects is None  # planned: it may zoom, but does not


def fake_outputs(monkeypatch, calls):
    def fake(clips, outs, *, bitrate, gif_width, gif_fps, audio=None):
        calls.append((outs, bitrate, gif_width, gif_fps))
        for path in outs.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")

    monkeypatch.setattr(builder, "write_outputs", fake)


def test_build_extra_formats_use_write_outputs_and_record_outputs(tmp_path, fakes, monkeypatch):
    calls = []
    fake_outputs(monkeypatch, calls)
    sc = make(tmp_path, output={"formats": ["mp4", "webm", "gif"], "gif_fps": 8})
    record(sc, "a"), record(sc, "b")
    out = build(sc)
    assert out == tmp_path / "out" / "t.mp4" and not fakes["write"]
    [(outs, bitrate, width, fps)] = calls
    assert list(outs) == ["mp4", "webm", "gif"] and outs["gif"] == tmp_path / "out" / "t.gif"
    assert (bitrate, fps) == (None, 8)
    assert width == 960  # min(canvas width 1280, 960)
    assert read_manifest(sc)["outputs"] == ["mp4", "webm", "gif"]
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_build_gif_width_default_and_explicit(tmp_path, fakes, monkeypatch):
    calls = []
    fake_outputs(monkeypatch, calls)
    sc = make(tmp_path, output={"formats": ["mp4", "gif"], "gif_width": 480})
    record(sc, "a"), record(sc, "b")
    build(sc)
    assert calls[0][2] == 480


def test_build_default_formats_keep_write_video_and_manifest(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a"), record(sc, "b")
    build(sc)
    assert len(fakes["write"]) == 1
    assert "outputs" not in read_manifest(sc)


def test_build_gif_width_is_clamped_to_the_canvas(tmp_path, fakes, monkeypatch):
    calls = []
    fake_outputs(monkeypatch, calls)
    sc = make(tmp_path, output={"formats": ["mp4", "gif"], "gif_width": 1920, "size": "640x360"})
    record(sc, "a"), record(sc, "b")
    build(sc)
    assert calls[0][2] == 640


def test_build_drops_outputs_no_longer_listed(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a"), record(sc, "b")
    out = tmp_path / "out"
    out.mkdir()
    for name in ("t.webm", "t.gif", "other.gif"):
        (out / name).write_bytes(b"x")
    build(sc)
    assert sorted(p.name for p in out.iterdir() if p.suffix != ".json") == ["other.gif", "t.mp4"]


def write_tone(path, seconds=2.0, rate=22050):
    """A 440 Hz mono tone (stdlib wave), generated per test and never committed."""
    import wave
    t = np.arange(int(seconds * rate)) / rate
    samples = (np.sin(2 * np.pi * 440 * t) * 0.5 * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def probe(path) -> str:
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                          capture_output=True, text=True).stderr


def built_with_music(tmp_path, monkeypatch, **extra):
    write_tone(tmp_path / "bed.wav")
    sc = make(tmp_path, viewport="64x48", audio={"music": "bed.wav"}, **extra)
    for name in ("a", "b"):
        grey_webm(clip_path(sc, name))
        write_sidecar(sc, name, fingerprint=record_fingerprint(sc, name))
        make_timeline(sc, name, 0.0, 1.0)

    def no_browser():
        raise AssertionError("no captions: Chromium must not launch")

    monkeypatch.setattr(render, "sync_playwright", no_browser)
    return sc, build(sc)


def test_build_with_music_writes_aac_48k(tmp_path, monkeypatch):
    sc, out = built_with_music(tmp_path, monkeypatch)
    info = probe(out)
    assert re.search(r"Audio: aac.*48000 Hz", info), info
    assert sorted(p.name for p in out.parent.iterdir()) == ["t.mp4"]  # no temp files
    assert not list(tmp_path.glob("*wvf_snd*")) and not list(sc.root.glob("**/*wvf_snd*"))
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_build_with_music_webm_has_opus_and_gif_no_audio(tmp_path, monkeypatch):
    _, out = built_with_music(tmp_path, monkeypatch,
                              output={"formats": ["mp4", "webm", "gif"]})
    assert re.search(r"Audio: aac", probe(out))
    assert re.search(r"Audio: opus", probe(out.with_suffix(".webm")))
    assert "Audio:" not in probe(out.with_suffix(".gif"))


def test_build_with_music_max_size_subtracts_the_audio(tmp_path, fakes, monkeypatch):
    calls = []
    fake_outputs(monkeypatch, calls)
    write_tone(tmp_path / "bed.wav")
    sc = make(tmp_path, audio={"music": "bed.wav"})
    record(sc, "a"), record(sc, "b")
    build(sc, max_size=1048576)
    [(outs, bitrate, _, _)] = calls
    assert list(outs) == ["mp4"]  # music alone sends the mp4 through write_outputs
    assert bitrate == video_bitrate(1048576, 4.0, 160_000)


def test_build_passes_the_music_track(tmp_path, fakes, monkeypatch):
    got = []

    def fake(clips, outs, *, bitrate, gif_width, gif_fps, audio=None):
        got.append(audio)
        for path in outs.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")

    monkeypatch.setattr(builder, "write_outputs", fake)
    write_tone(tmp_path / "bed.wav")
    sc = make(tmp_path, audio={"music": "bed.wav", "music_loop": True})
    record(sc, "a"), record(sc, "b")
    build(sc)
    assert got[0] is not None and got[0].duration == pytest.approx(4.0)
    assert not fakes["write"]


def test_build_max_size_too_small_for_the_audio(tmp_path, fakes, monkeypatch):
    fake_outputs(monkeypatch, [])
    write_tone(tmp_path / "bed.wav")
    sc = make(tmp_path, audio={"music": "bed.wav"})
    record(sc, "a"), record(sc, "b")
    with pytest.raises(BuildError, match="--max-size too small for the audio track"):
        build(sc, max_size=50_000)


# --- voice ------------------------------------------------------------------------------------

@pytest.fixture
def voiced(monkeypatch, fakes):
    """Fake voice files (``seconds`` per file name), scene clips that grow with their freezes,
    and capture of the voice tracks, the music's duck spans and the scene plans."""
    from annai.audio import extra
    calls = {"seconds": {}, "tracks": [], "spans": [], "freezes": {}, "stages": {}, "plans": []}

    def fake_scene_clip(video, tl, captions, style, look=DEFAULT_SETTINGS, stage=None,
                        freezes=()):
        calls["freezes"][video.stem] = list(freezes)
        calls["stages"][video.stem] = stage
        return FakeClip(tl.end - tl.start + extra(list(freezes)),
                        stage.geo.canvas if stage else tl.viewport)

    def fake_track(path, start, volume):
        calls["tracks"].append((path.name, start, volume))
        return None

    def fake_music(look, duration, voice_spans):
        calls["spans"].append(list(voice_spans))
        return None

    real_plan = builder.scene_plan

    def counting_plan(*args, **kw):
        calls["plans"].append(args[1])
        return real_plan(*args, **kw)

    monkeypatch.setattr(builder, "scene_clip", fake_scene_clip)
    monkeypatch.setattr(builder, "voice_duration", lambda path: calls["seconds"][path.name])
    monkeypatch.setattr(builder, "voice_track", fake_track)
    monkeypatch.setattr(builder, "music_track", fake_music)
    monkeypatch.setattr(builder, "scene_plan", counting_plan)
    monkeypatch.setattr(builder, "mix", lambda tracks, duration=None: None)
    fake_outputs(monkeypatch, [])
    return calls


def voice_files(root, *names):
    for name in names:
        (root / name).write_bytes(b"RIFF")


def timeline_with(sc, scene, end, tail=None, steps=((1, 0.0),)):
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=end, steps=list(steps),
                           captions=[], cursor=[], clicks=[], highlights=[], tail=tail),
                  timeline_path(sc, scene))


def test_build_places_a_short_voice_after_the_fade_without_freezes(tmp_path, voiced):
    voice_files(tmp_path, "vo.wav")
    voiced["seconds"]["vo.wav"] = 1.0
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}]},
                         "b": {"steps": [{"go": "/b"}], "voice": "vo.wav"}},
              audio={"voice_volume": 0.8})
    record(sc, "a", duration=2.0), record(sc, "b", duration=3.0)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        build(sc)
    assert voiced["freezes"] == {"a": [], "b": []}
    assert voiced["tracks"] == [("vo.wav", pytest.approx(2.4), 0.8)]  # after a, at b's fade
    assert voiced["spans"] == [[(pytest.approx(2.4), pytest.approx(3.4))]]


def test_build_freezes_a_long_voice_and_warns_with_the_hold(tmp_path, voiced):
    voice_files(tmp_path, "vo.wav")
    voiced["seconds"]["vo.wav"] = 5.0
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}, {"hold": "1s"}], "voice": "vo.wav"}})
    record(sc, "a")
    timeline_with(sc, "a", 4.0, tail=0.9, steps=[(1, 0.0), (2, 1.0)])
    with pytest.warns(UserWarning) as got:
        build(sc)
    [(at, more)] = voiced["freezes"]["a"]
    assert more == pytest.approx(0.4 + 5.0 + 0.3 - (4.0 - 0.9))
    assert at < 4.0 - 0.9
    texts = [str(w.message) for w in got]
    assert ("scene 'a', step 2: voice overruns by 2.6 s (frozen picture); add 'hold: 3.6s' to "
            "step 2 for a live picture (needs a re-record)") in texts
    # the scene is planned once, and that plan goes on to scene_clip
    assert len(voiced["plans"]) == 1 and voiced["stages"]["a"].plan is not None


def test_build_small_freeze_does_not_warn(tmp_path, voiced):
    voice_files(tmp_path, "vo.wav")
    voiced["seconds"]["vo.wav"] = 3.0
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}], "voice": "vo.wav"}})
    record(sc, "a")
    timeline_with(sc, "a", 4.0, tail=0.9)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        build(sc)
    assert extra_of(voiced["freezes"]["a"]) == pytest.approx(0.6)


def extra_of(freezes):
    return sum(m for _, m in freezes)


def test_build_plans_against_the_timeline_tail_not_settle(tmp_path, voiced):
    voice_files(tmp_path, "vo.wav")
    voiced["seconds"]["vo.wav"] = 8.0
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}], "voice": "vo.wav"}},
              timing={"settle": "0.5s"})
    record(sc, "a")
    timeline_with(sc, "a", 10.0, tail=1.5)
    build(sc)
    assert extra_of(voiced["freezes"]["a"]) == pytest.approx(0.4 + 8.0 + 0.3 - 8.5)


def test_build_still_with_a_long_voice_holds_longer(tmp_path, voiced, stills):
    voice_files(tmp_path, "vo.wav")
    voiced["seconds"]["vo.wav"] = 6.0
    sc = make(tmp_path, {"s": {"still": "s.png", "hold": "3s", "voice": "vo.wav"}})
    build(sc)
    [(_, duration, _, _)] = stills["image"]
    assert duration >= 0.4 + 6.3 + 0.4 - 1e-9
    assert voiced["tracks"] == [("vo.wav", pytest.approx(0.4), 1.0)]


def test_build_card_voice_and_audio_voice_false(tmp_path, voiced, stills):
    voice_files(tmp_path, "intro.wav", "vo.wav")
    voiced["seconds"].update({"intro.wav": 4.0, "vo.wav": 1.0})
    sc = make(tmp_path, {"s": {"still": "s.png", "voice": False},
                         "t": {"still": "t.png", "hold": "2.5s", "voice": "vo.wav"}},
              intro={"card": "Hi", "voice": "intro.wav"}, audio={"voice": False})
    build(sc)
    durations = [d for _, d, _, _ in stills["image"]]
    assert durations[0] == pytest.approx(0.4 + 4.0 + 0.3 + 0.4)  # the card's hold grew
    assert durations[1] == pytest.approx(3.0)  # silent still: the default hold
    assert durations[2] == pytest.approx(2.5)  # 0.4 + 1 + 0.3 + 0.4 fits in its own hold
    assert voiced["tracks"] == [("intro.wav", pytest.approx(0.4), 1.0),
                                ("vo.wav", pytest.approx(durations[0] + 3.0 + 0.4), 1.0)]


def test_build_without_voices_passes_no_freezes(tmp_path, fakes):
    sc = make(tmp_path)
    record(sc, "a"), record(sc, "b")
    build(sc)  # the fakes' scene_clip takes no freezes: none are passed
    assert len(fakes["write"]) == 1


def test_build_with_voice_and_music_end_to_end_closes_every_audio_file(tmp_path, monkeypatch):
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
    write_tone(tmp_path / "bed.wav", seconds=1.0)
    write_tone(tmp_path / "vo.wav", seconds=1.5)
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}], "voice": "vo.wav"}}, viewport="64x48",
              audio={"music": "bed.wav"})
    grey_webm(clip_path(sc, "a"), duration=1.0)
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))
    make_timeline(sc, "a", 0.0, 1.0)
    monkeypatch.setattr(render, "sync_playwright", lambda: (_ for _ in ()).throw(AssertionError))
    with pytest.warns(UserWarning, match="voice overruns by"):
        out = build(sc)
    assert len(opened) >= 3 and {id(c) for c in closed} >= {id(c) for c in opened}
    info = probe(out)
    assert re.search(r"Audio: aac.*48000 Hz", info), info
    h, m, sec = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info).groups()
    # 0.4 fade + 1.5 voice + 0.3 > 1.0 - 0.9 tail: frozen to 0.4 + 1.5 + 0.3 + 0.9
    assert float(sec) == pytest.approx(3.1, abs=0.1)
    assert status(sc) == {"a": "ok"}


# --- caption narration (TTS) --------------------------------------------------------------------

FAKE_TTS = str(Path(__file__).parent / "fixtures" / "tts" / "fake_tts.py")
TTS = [sys.executable, FAKE_TTS, "--out", "{out}"]
SPOKEN = 0.5  # s, every fake_tts clip


@pytest.fixture
def tts_log(tmp_path, monkeypatch):
    log = tmp_path / "tts.log"
    monkeypatch.setenv("FAKE_TTS_LOG", str(log))
    monkeypatch.delenv("FAKE_TTS_MODE", raising=False)

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return calls


@pytest.fixture
def narrated(voiced, monkeypatch, tts_log):
    """``voiced`` with the real voice lengths (the fake TTS writes real wavs)."""
    from annai.audio import voice_duration
    monkeypatch.setattr(builder, "voice_duration", voice_duration)
    return voiced


def captioned(tmp_path, times, *, tail=0.9, end=4.0, scene_extra=None, **extra):
    """Scene ``a``: a go step, then one caption step per time in ``times`` (texts C1, C2...)."""
    steps = [{"go": "/a"}, *({"caption": f"C{i}"} for i in range(1, len(times) + 1))]
    sc = make(tmp_path, {"a": {"steps": steps, **(scene_extra or {})}},
              audio={"tts": TTS, **extra.pop("audio", {})}, **extra)
    record(sc, "a")
    timeline_with(sc, "a", end, tail=tail,
                  steps=[(1, 0.0), *((i, t) for i, t in enumerate(times, start=2))])
    return sc


def test_build_speaks_each_caption_after_the_fade(tmp_path, narrated, tts_log):
    sc = captioned(tmp_path, [0.0, 1.5], scene_extra={"voice": "captions"},
                   audio={"voice_volume": 0.7})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        build(sc)
    assert [c["text"] for c in tts_log()] == ["C1", "C2"]
    assert narrated["freezes"] == {"a": []}
    [(w1, s1, v1), (w2, s2, v2)] = narrated["tracks"]
    assert (s1, s2) == (pytest.approx(0.4), pytest.approx(1.5))  # max(caption start, fade)
    assert v1 == v2 == 0.7 and w1 != w2
    assert narrated["spans"] == [[(pytest.approx(0.4), pytest.approx(0.9)),
                                  (pytest.approx(1.5), pytest.approx(2.0))]]
    voice = voice_dir(sc)
    assert sorted(p.name for p in voice.iterdir()) == sorted([w1, w2])


def test_build_speaks_respelled_text(tmp_path, narrated, tts_log, monkeypatch):
    sc = make(tmp_path, {"a": {"voice": "captions", "steps": [
        {"go": "/a"}, {"caption": "SJVAir reports the AQI."}]}},
        audio={"tts": TTS, "say": {"SJVAir": "S J V Air"}})
    record(sc, "a")
    timeline_with(sc, "a", 4.0, tail=0.9, steps=[(1, 0.0), (2, 0.0)])
    drawn = []
    real = builder.caption_html
    monkeypatch.setattr(builder, "caption_html",
                        lambda text, *a, **k: (drawn.append(text), real(text, *a, **k))[1])
    build(sc)
    assert [c["text"] for c in tts_log()] == ["S J V Air reports the AQI."]
    assert drawn and set(drawn) == {"SJVAir reports the AQI."}  # the screen is unchanged


def test_build_skips_whitespace_only_captions_for_tts(tmp_path, narrated, tts_log):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}, {"caption": "  \n "}, {"caption": "Hi"}],
                               "voice": "captions"}},
              audio={"tts": TTS})
    record(sc, "a")
    timeline_with(sc, "a", 4.0, tail=0.9, steps=[(1, 0.0), (2, 0.0), (3, 1.5)])
    build(sc)
    assert [c["text"] for c in tts_log()] == ["Hi"]


def test_build_speaks_a_repeated_caption_once_and_places_voices_unmapped(tmp_path, narrated,
                                                                          tts_log):
    # C1 at 0.2 and 0.3 overrun the next caption: freezes, and the starts come back already
    # mapped (each waits for the previous speech plus the gap).
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}, {"caption": "Same"}, {"caption": "Same"}],
                               "voice": "captions"}},
              audio={"tts": TTS})
    record(sc, "a")
    timeline_with(sc, "a", 4.0, tail=0.9, steps=[(1, 0.0), (2, 0.2), (3, 2.0)])
    build(sc)
    assert len(tts_log()) == 1  # the same text is spoken once
    starts = [s for _, s, _ in narrated["tracks"]]
    assert starts == [pytest.approx(0.4), pytest.approx(2.0)]


def test_build_caption_voices_follow_the_scenes_before(tmp_path, narrated, stills):
    sc = make(tmp_path, {"s": {"still": "s.png"},  # scenes play in name order: s, then v
                         "v": {"steps": [{"go": "/v"}, {"caption": "C1"}]}},
              audio={"tts": TTS, "voice": "captions"})
    record(sc, "v")
    timeline_with(sc, "v", 4.0, tail=0.9, steps=[(1, 0.0), (2, 1.0)])
    build(sc)
    # the silent still (no caption: nothing to say) lasts 3 s; C1 at 3 + 1.0
    assert [s for _, s, _ in narrated["tracks"]] == [pytest.approx(4.0)]


def test_build_caption_overrun_freezes_and_warns_with_the_step(tmp_path, narrated):
    sc = captioned(tmp_path, [1.0, 1.1, 1.2], scene_extra={"voice": "captions"})
    with pytest.warns(UserWarning) as got:
        build(sc)
    freezes = narrated["freezes"]["a"]
    assert len(freezes) == 2 and sum(m for _, m in freezes) > 1.0
    texts = [str(w.message) for w in got]
    assert any(t.startswith("scene 'a', step 2: voice overruns by ") for t in texts), texts
    assert any(t.startswith("scene 'a', step 3: voice overruns by ") for t in texts), texts
    starts = [s for _, s, _ in narrated["tracks"]]
    assert starts == sorted(starts) and starts[1] >= starts[0] + SPOKEN + 0.25 - 1e-9


def test_build_still_caption_is_spoken_and_holds_longer(tmp_path, narrated, stills, tts_log):
    sc = make(tmp_path, {"s": {"still": "s.png", "caption": "A still", "hold": "0.5s"}},
              audio={"tts": TTS, "voice": "captions"}, intro={"card": "Hi"})
    build(sc)
    assert [c["text"] for c in tts_log()] == ["A still"]  # the card has no caption: silent
    card, still = stills["image"]
    assert still[1] == pytest.approx(0.4 + SPOKEN + 0.3 + 0.4)
    assert [s for _, s, _ in narrated["tracks"]] == [pytest.approx(card[1] + 0.4)]


def test_build_voice_false_scene_runs_no_tts(tmp_path, narrated, tts_log):
    sc = captioned(tmp_path, [0.0], scene_extra={"voice": False}, audio={"voice": "captions"})
    build(sc)
    assert tts_log() == [] and narrated["tracks"] == []


def test_build_rebuild_runs_no_tts_and_prunes_unused_wavs(tmp_path, narrated, tts_log):
    sc = captioned(tmp_path, [0.0, 1.5], scene_extra={"voice": "captions"})
    voice_dir(sc).mkdir(parents=True)
    (voice_dir(sc) / ("0" * 64 + ".wav")).write_bytes(b"old")
    (voice_dir(sc) / ".dead.part.wav").write_bytes(b"part")
    old = time.time() - 3 * 120  # a crashed build's part file, long past any timeout
    os.utime(voice_dir(sc) / ".dead.part.wav", (old, old))
    build(sc)
    kept = sorted(p.name for p in voice_dir(sc).iterdir())
    assert len(kept) == 2 and "0" * 64 + ".wav" not in kept and ".dead.part.wav" not in kept
    build(sc)
    assert len(tts_log()) == 2  # the second build ran no TTS
    assert sorted(p.name for p in voice_dir(sc).iterdir()) == kept


def test_build_keeps_a_fresh_part_file_of_a_parallel_build(tmp_path, narrated):
    import os
    import time
    sc = captioned(tmp_path, [0.0], scene_extra={"voice": "captions"})
    voice_dir(sc).mkdir(parents=True)
    fresh, old = voice_dir(sc) / ".k.abc.part.wav", voice_dir(sc) / ".k.def.part.wav"
    fresh.write_bytes(b"x"), old.write_bytes(b"x")
    then = time.time() - 3 * 120
    os.utime(old, (then, then))
    build(sc)
    assert fresh.exists() and not old.exists()


def test_build_freeze_after_a_step_the_scenario_no_longer_has(tmp_path, narrated):
    # recorded with 7 steps; the scenario now has 4 (stale: builds with a warning)
    sc = captioned(tmp_path, [1.0, 1.1, 1.2], scene_extra={"voice": "captions"})
    timeline_with(sc, "a", 2.5, tail=0.9, steps=[(1, 0.0), (2, 1.0), (3, 1.1), (4, 1.2),
                                                 (5, 1.21), (6, 1.22), (7, 1.23)])
    with pytest.warns(UserWarning) as got:
        build(sc)
    texts = [str(w.message) for w in got]
    steps = {int(m) for t in texts for m in re.findall(r"^scene 'a', step (\d+):", t)}
    assert steps and steps <= {1, 2, 3, 4}, texts


def test_build_failure_prunes_no_wavs(tmp_path, narrated, monkeypatch):
    sc = captioned(tmp_path, [0.0], scene_extra={"voice": "captions"})
    voice_dir(sc).mkdir(parents=True)
    (voice_dir(sc) / "keep.wav").write_bytes(b"x")
    monkeypatch.setattr(builder, "write_manifest", lambda *a, **k: 1 / 0)
    with pytest.raises(BuildError):
        build(sc)
    assert (voice_dir(sc) / "keep.wav").exists()


def test_build_tts_failure_is_a_build_error_with_the_stderr_tail(tmp_path, narrated,
                                                                  monkeypatch):
    monkeypatch.setenv("FAKE_TTS_MODE", "fail")
    sc = captioned(tmp_path, [0.0], scene_extra={"voice": "captions"})
    with pytest.raises(BuildError) as err:
        build(sc)
    msg = str(err.value)
    assert msg.startswith("tts failed for 'C1': exit 3:") and "engine line 7" in msg


def test_build_tts_timeout_is_a_build_error(tmp_path, narrated, monkeypatch):
    import annai.audio as audio_mod
    monkeypatch.setattr(audio_mod, "TTS_TIMEOUT", 1)
    monkeypatch.setenv("FAKE_TTS_MODE", "sleep")
    sc = captioned(tmp_path, [0.0], scene_extra={"voice": "captions"})
    with pytest.raises(BuildError, match=r"tts failed for 'C1': timed out after 1 s"):
        build(sc)


def audio_onsets(path, level=0.05):
    """Times (s) where the mp4's audio goes from silence to sound (48 kHz mono decode)."""
    raw = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", "48000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    loud = np.abs(np.frombuffer(raw, "<f4")) > level
    # sound within 10 ms counts as one run
    idx = np.flatnonzero(loud)
    starts = idx[np.concatenate(([True], np.diff(idx) > 480))]
    return [float(i) / 48000 for i in starts]


def test_build_narrated_end_to_end(tmp_path, monkeypatch, tts_log):
    sc = make(tmp_path, {"a": {"steps": [{"go": "/a"}, {"caption": "Hello"},
                                         {"caption": "World"}], "voice": "captions"}},
              viewport="64x48", audio={"tts": TTS})
    grey_webm(clip_path(sc, "a"), duration=3.0)
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))
    timeline_with(sc, "a", 3.0, tail=0.5, steps=[(1, 0.0), (2, 0.0), (3, 1.5)])
    render_dir(sc).mkdir(parents=True)
    for text in ("Hello", "World"):  # cached captions: no Chromium
        job = RenderJob(caption_html(text, sc.style, VP), None, VP, "#wrap", True)
        Image.new("RGBA", (VP[0], 20), (0, 0, 0, 255)).save(render_dir(sc) / f"{job.key}.png")
    monkeypatch.setattr(render, "sync_playwright", lambda: (_ for _ in ()).throw(AssertionError))
    placed = []
    real_track = builder.voice_track

    def track(path, start, volume):
        placed.append(start)
        return real_track(path, start, volume)

    monkeypatch.setattr(builder, "voice_track", track)
    out = build(sc)
    info = probe(out)
    assert re.search(r"Audio: aac.*48000 Hz", info), info
    assert placed == [pytest.approx(0.4), pytest.approx(1.5)]
    onsets = audio_onsets(out)
    assert len(onsets) == 2
    for heard, want in zip(onsets, placed):
        assert heard == pytest.approx(want, abs=1 / 25)  # within one frame
    assert status(sc) == {"a": "ok"}
    build(sc)  # unchanged: no TTS, no Chromium
    assert len(tts_log()) == 2


# --- devices: geometry per scene, device frames, touch stills (Task 6) ----------------------

from dataclasses import replace as _replace  # noqa: E402

from annai.builder import scene_geometry  # noqa: E402
from annai.settings import effective_settings  # noqa: E402
from annai.stage import device_html, frame_html, layout, url_segments  # noqa: E402

PHONE_WEB = (("status", 28), ("address", 44))  # the phone web scene's top strips
PHONE_PAGE = (390, 772)  # the 390x844 screen less them
from annai.timeline import load_timeline  # noqa: E402

REC = {"start": "/", "steps": [{"go": "/"}]}
_loads = iter(range(10_000))


def load(tmp_path, data):
    """Load ``data`` (base_url added) from a fresh folder under ``tmp_path``."""
    root = tmp_path / f"d{next(_loads)}"
    root.mkdir()
    touch_stills(root, data.get("scenes"))
    path = root / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", **data}, sort_keys=False))
    return load_scenario(path)


def record_touch(sc, scene, viewport, device="phone", scale=1, end=2.0, clicks=()):
    """A recorded touch scene: clip, sidecar and a timeline filmed at ``viewport``."""
    p = clip_path(sc, scene)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    write_sidecar(sc, scene, fingerprint=record_fingerprint(sc, scene))
    save_timeline(Timeline(viewport=viewport, start=0.0, end=end, steps=[], captions=[],
                           cursor=[], clicks=list(clicks), highlights=[], scale=scale,
                           device=device), timeline_path(sc, scene))


@pytest.fixture
def device_frames(monkeypatch, fakes):
    """Fake renders keyed by the job (one path per distinct job) and frame PNGs read as black
    canvases, so a build with frame jobs runs without Chromium."""
    def fake_render(jobs, cache, executable):
        fakes["render"] += 1
        fakes["jobs"] = list(jobs)
        return {j: cache / f"{j.key}.png" for j in jobs}

    monkeypatch.setattr(builder, "render_all", fake_render)
    monkeypatch.setattr(builder, "_canvas_array",
                        lambda png, size: np.zeros((size[1], size[0], 3), np.uint8))
    return fakes


def test_scene_geometry_desktop_and_cards_use_the_video_geometry(tmp_path):
    sc = load(tmp_path, {"device": "phone", "intro": {"card": "Hi"},
                         "scenes": {"d": {**REC, "device": "desktop"}, "p": REC}})
    video = layout(effective_settings(sc), sc.viewport, 1)
    assert scene_geometry(sc, "d", effective_settings(sc, "d"), video) is video
    assert scene_geometry(sc, "_intro", effective_settings(sc, "_intro"), video) is video
    assert scene_geometry(sc, "p", effective_settings(sc, "p"), video).device == "phone"


def test_scene_geometry_touch_recorded_scene_frames_the_device_viewport(tmp_path):
    sc = load(tmp_path, {"viewport": "640x360", "output": {"size": "720p"},
                         "scenes": {"p": {**REC, "device": "phone"}}})
    look = effective_settings(sc, "p")
    video = layout(effective_settings(sc), sc.viewport, 1)
    geo = scene_geometry(sc, "p", look, video)
    assert geo == layout(look, sc.viewport, 1, screen=(390, 844), strips=PHONE_WEB)
    assert geo.canvas == video.canvas and geo.u == video.u and geo.page == PHONE_PAGE


@pytest.mark.parametrize("device", ["phone", "tablet"])
def test_unreadable_touch_raster_still_names_the_scene(tmp_path, fakes, device):
    sc = load(tmp_path, {"scenes": {"s": {"still": "still.png", "device": device}}})
    (sc.path.parent / "still.png").write_bytes(b"not a png")
    with pytest.raises(BuildError, match=r"^scene s: "):
        build(sc)


def test_scene_geometry_touch_stills(tmp_path):
    root = tmp_path / "imgs"
    root.mkdir()
    sc = load(tmp_path, {"viewport": "640x360", "output": {"size": "720p", "scale": 2},
                         "scenes": {"s": {"still": "still.png", "device": "phone"},
                                    "h": {"still": "still.html", "device": "tablet"}}})
    Image.new("RGB", (1080, 2400), (0, 200, 0)).save(sc.path.parent / "still.png")
    video = layout(effective_settings(sc), sc.viewport, 2)
    still = scene_geometry(sc, "s", effective_settings(sc, "s"), video)
    x, y, w, h = still.content
    assert still.device == "phone" and still.page == (w, h)  # filled to the content exactly
    assert w / h == pytest.approx(1080 / 2400, abs=0.01)
    assert still == _replace(layout(effective_settings(sc, "s"), sc.viewport, 2,
                                    screen=(1080, 2400)), page=(w, h))
    html = scene_geometry(sc, "h", effective_settings(sc, "h"), video)
    assert html.device == "tablet" and html.page == (1640, 2312)  # less the status bar
    assert [k for k, _ in html.strips] == ["status"] and still.strips == () and still.bar == 0


def test_touch_scene_wrong_size_names_its_device_viewport(tmp_path, fakes):
    sc = load(tmp_path, {"viewport": "640x360",
                         "scenes": {"d": REC, "p": {**REC, "device": "phone"}}})
    record(sc, "d")
    record_touch(sc, "p", (640, 360))
    with pytest.raises(BuildError, match=re.escape("p (640x360; phone page 390x772)")) as e:
        build(sc)
    assert fakes["render"] == 0
    assert str(e.value) == (
        "scenes recorded at another size than their device page viewport: p (640x360; "
        "phone page 390x772). Re-record them: annai record t.yaml p")
    record_touch(sc, "p", (390, 844))  # the screen size is not the page size
    with pytest.raises(BuildError, match=re.escape("p (390x844; phone page 390x772)")):
        build(sc)


def test_mixed_wrong_sizes_keep_the_desktop_wording(tmp_path, fakes):
    sc = load(tmp_path, {"viewport": "640x360",
                         "scenes": {"d": REC, "p": {**REC, "device": "phone"}}})
    record(sc, "d")
    make_timeline(sc, "d")
    save_timeline(Timeline(viewport=(320, 180), start=0.0, end=2.0, steps=[], captions=[],
                           cursor=[], clicks=[], highlights=[]), timeline_path(sc, "d"))
    record_touch(sc, "p", (400, 800))
    with pytest.raises(BuildError) as e:
        build(sc)
    assert str(e.value) == (
        "scenes recorded at another size than the scenario viewport 640x360: d (320x180), "
        "p (400x800; phone page 390x772). Re-record them: annai record t.yaml d p")


@pytest.mark.parametrize("filmed, now, extra", [
    ("desktop", "tablet", {"viewport": "820x1112"}),  # a tablet web page: 1180 - 24 - 44
    ("tablet", "desktop", {"viewport": "820x1112"}),
    ("tablet", "phone", {"devices": {"phone": {"viewport": "820x1184"}}}),  # 1184 - 28 - 44
])
def test_scene_filmed_on_another_device_at_the_same_size_is_not_reused(tmp_path, fakes,
                                                                       filmed, now, extra):
    """A clip filmed on another device at the same viewport passes the size check, but its
    marker (pointer or taps) is the old device's: the build refuses it, --strict or not."""
    sc = load(tmp_path, {**extra, "scenes": {"t": {**REC, "device": now}}})
    record_touch(sc, "t", (820, 1112), device=filmed)
    with pytest.raises(BuildError) as e:
        build(sc)
    assert fakes["render"] == 0
    assert str(e.value) == (f"scenes recorded on another device: t ({filmed}; now {now}). "
                            f"Re-record them: annai record t.yaml t")


def test_touch_scene_at_its_device_viewport_passes_the_size_check(tmp_path, fakes, device_frames):
    sc = load(tmp_path, {"viewport": "640x360",
                         "scenes": {"p": {**REC, "device": "phone"}}})
    record_touch(sc, "p", PHONE_PAGE)
    build(sc)
    (stage,) = fakes["stages"]
    assert stage.geo.device == "phone" and stage.geo.page == PHONE_PAGE


def test_staged_touch_clip_of_another_size_names_its_device_viewport(tmp_path, monkeypatch,
                                                                    fakes, device_frames):
    from annai.compose import FrameSizeError

    def wrong(video, tl, captions, style, look=None, stage=None):
        raise FrameSizeError((32, 24), stage.geo.page)

    monkeypatch.setattr(builder, "scene_clip", wrong)
    sc = load(tmp_path, {"viewport": "640x360", "scenes": {"p": {**REC, "device": "phone"}}})
    record_touch(sc, "p", PHONE_PAGE)
    with pytest.raises(BuildError, match=r"^scene p: clip frames are 32x24, phone page viewport "
                                         r"is 390x772\. Re-record it: annai record t\.yaml p$"):
        build(sc)
    sc = load(tmp_path, {"viewport": "640x360", "output": {"scale": 2},
                         "scenes": {"p": {**REC, "device": "phone"}}})
    record_touch(sc, "p", PHONE_PAGE, scale=2)
    with pytest.raises(BuildError, match=r"^scene p: clip frames are 32x24, expected 780x1544 "
                                         r"\(phone page 390x772 at scale 2\)\. Re-record it"):
        build(sc)


def test_touch_scenes_are_always_staged_and_stage_every_clip(tmp_path, monkeypatch, fakes,
                                                             stills, device_frames):
    """A touch scene never takes the pass-through graph (which would draw a pointer), and it
    stages the desktop clips and cards too (one layer order, as with a zoom)."""
    from annai.compose import _passthrough

    seen = []

    def fake_image_clip(image, duration, captions, frame, look=DEFAULT_SETTINGS, stage=None,
                        scale=1.0):
        seen.append(("image", stage))
        return FakeClip(duration, stage.geo.canvas)

    monkeypatch.setattr(builder, "image_clip", fake_image_clip)
    sc = load(tmp_path, {"viewport": "640x360", "intro": {"card": "Hi"},
                         "scenes": {"d": REC, "p": {**REC, "device": "phone"}}})
    record(sc, "d")
    record_touch(sc, "p", PHONE_PAGE)
    build(sc)
    desk, phone = fakes["stages"]
    assert desk.geo.passthrough and desk.force_staged and not _passthrough(desk)
    assert not phone.geo.passthrough and not _passthrough(phone)
    ((_, card),) = seen
    assert card.force_staged


def test_without_touch_scenes_nothing_is_forced(tmp_path, fakes):
    sc = load(tmp_path, {"viewport": "64x48", "device": "desktop", "scenes": {"d": REC}})
    record(sc, "d")
    build(sc)
    (desk,) = fakes["stages"]
    assert not desk.force_staged and desk.backgrounds == ()


def test_one_device_frame_per_device_geometry(tmp_path, fakes, stills, device_frames):
    sc = load(tmp_path, {"viewport": "640x360",
                         "style": {"frame": {"window": "browser"}},
                         "scenes": {"d": REC, "p1": {**REC, "device": "phone"},
                                    "p2": {**REC, "device": "phone"},
                                    "t": {**REC, "device": "tablet"}}})
    record(sc, "d")
    record_touch(sc, "p1", PHONE_PAGE)
    record_touch(sc, "p2", PHONE_PAGE)
    record_touch(sc, "t", (820, 1112), device="tablet")
    build(sc)
    frames = [j for j in fakes["jobs"] if j.html and "<html" in j.html and not j.transparent]
    video = layout(effective_settings(sc), sc.viewport, 1)
    phone = scene_geometry(sc, "p1", effective_settings(sc, "p1"), video)
    tablet = scene_geometry(sc, "t", effective_settings(sc, "t"), video)
    htmls = {j.html for j in frames}
    assert device_html(phone, effective_settings(sc, "p1").frame, host="x") in htmls
    assert device_html(tablet, effective_settings(sc, "t").frame, host="x") in htmls
    ((_, text),) = url_segments(sc, "d", load_timeline(timeline_path(sc, "d")))
    assert frame_html(video, effective_settings(sc).frame, text) in htmls
    assert len(frames) == 3
    desk, p1, p2, t = fakes["stages"]
    assert len(p1.backgrounds) == 1 and p1.backgrounds[0][0] == 0.0
    assert p1.backgrounds[0][1] is p2.backgrounds[0][1]  # one PNG, one array
    assert p1.geo == p2.geo != t.geo and t.geo.device == "tablet"


def test_touch_stills_render_at_the_device_viewport_or_fill_the_screen(tmp_path, monkeypatch,
                                                                       fakes, stills,
                                                                       device_frames):
    filled = []

    def fake_fill(path, size):
        filled.append((path, size))
        return np.zeros((size[1], size[0], 3), np.uint8)

    monkeypatch.setattr(builder, "fill_image", fake_fill)
    sc = load(tmp_path, {"viewport": "640x360", "output": {"scale": 2},
                         "scenes": {"h": {"still": "s.html", "device": "phone"},
                                    "v": {"still": "s.svg", "device": "tablet"},
                                    "r": {"still": "s.png", "device": "phone"},
                                    "dr": {"still": "s.png"}}})
    Image.new("RGB", (300, 640)).save(sc.path.parent / "s.png")
    (sc.path.parent / "s.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>')
    build(sc)
    stills_jobs = [j for j in fakes["jobs"] if j.scale == 2 and j.viewport in
                   ((390, 816), (820, 1156))]  # the screens less their status bars
    assert sorted(j.viewport for j in stills_jobs) == [(390, 816), (820, 1156)]
    video = layout(effective_settings(sc), sc.viewport, 2)
    r = scene_geometry(sc, "r", effective_settings(sc, "r"), video)
    assert filled == [(sc.scenes["r"].still, r.page)]
    assert stills["fit"] == [(sc.scenes["dr"].still, (1280, 720))]  # desktop: as before
    frames = [frame for _, _, _, frame in stills["image"]]
    assert frames == [(780, 1632), (1640, 2312), r.page, (1280, 720)]


def test_touch_geometry_upscale_warned_once(tmp_path, fakes, device_frames):
    sc = load(tmp_path, {"viewport": "640x360", "output": {"size": "1080p", "aspect": "9:16"},
                         "scenes": {"p1": {**REC, "device": "phone"},
                                    "p2": {**REC, "device": "phone"}}})
    record_touch(sc, "p1", PHONE_PAGE)
    record_touch(sc, "p2", PHONE_PAGE)
    with pytest.warns(UserWarning) as caught:
        build(sc)
    texts = [str(w.message) for w in caught]
    video = layout(effective_settings(sc), sc.viewport, 1)
    phone = scene_geometry(sc, "p1", effective_settings(sc, "p1"), video)
    assert phone.content[3] > 772  # the phone page is shown larger than filmed
    assert texts.count("output 1080x1920 upscales the 390x772 recording; "
                       "set output.scale: 2") == 1
    assert texts.count("output 1080x1920 upscales the 640x360 recording; "
                       "set output.scale: 2") == 1  # the video's own, as before


def test_phone_address_bar_shows_the_aliased_host(tmp_path, fakes, device_frames):
    sc = load(tmp_path, {"viewport": "640x360",
                         "style": {"frame": {"host": "taskboard.app"}},
                         "scenes": {"p": {"start": "/tasks.html?x=1", "device": "phone",
                                          "steps": [{"go": "/b"}]}}})
    record_touch(sc, "p", PHONE_PAGE)
    build(sc)
    (stage,) = fakes["stages"]
    look = effective_settings(sc, "p")
    page = device_html(stage.geo, look.frame, host="taskboard.app")
    assert any(j.html == page for j in fakes["jobs"])
    assert "taskboard.app<" in page and "tasks.html" not in page and ">x<" not in page
    assert len(stage.backgrounds) == 1  # one host: one frame


def test_url_false_drops_the_phone_address_bar_and_grows_the_page(tmp_path, fakes,
                                                                 device_frames):
    sc = load(tmp_path, {"viewport": "640x360", "style": {"frame": {"url": False}},
                         "scenes": {"p": {**REC, "device": "phone"}}})
    record_touch(sc, "p", (390, 816))
    build(sc)
    (stage,) = fakes["stages"]
    assert stage.geo.page == (390, 816) and [k for k, _ in stage.geo.strips] == ["status"]
    pages = [j.html for j in fakes["jobs"] if j.html and 'id="status"' in j.html]
    assert pages and not any('id="address"' in page for page in pages)


def test_phone_address_bar_follows_go_to_another_host(tmp_path, fakes, device_frames):
    sc = load(tmp_path, {"viewport": "640x360",
                         "scenes": {"p": {"start": "/", "device": "phone",
                                          "steps": [{"go": "http://other.test/a"}]}}})
    p = clip_path(sc, "p")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    write_sidecar(sc, "p", fingerprint=record_fingerprint(sc, "p"))
    save_timeline(Timeline(viewport=PHONE_PAGE, start=0.0, end=2.0, steps=[(1, 1.0)],
                           captions=[], cursor=[], clicks=[], highlights=[], device="phone"),
                  timeline_path(sc, "p"))
    build(sc)
    (stage,) = fakes["stages"]
    assert [t for t, _ in stage.backgrounds] == [0.0, 1.0]
    look = effective_settings(sc, "p").frame
    for host in ("x", "other.test"):
        assert any(j.html == device_html(stage.geo, look, host=host) for j in fakes["jobs"])


# --- email scenes (Task 7) -----------------------------------------------------------------

from annai.stage import BAR, MAIL_HEADER, TOUCH_MAIL_HEADER, mail_header_height, mail_html  # noqa: E402
from annai.mail import email_view  # noqa: E402

_EML = (b"From: Taskboard <n@t.app>\r\nSubject: Overdue\r\nDate: Mon 8:02 AM\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n\r\n<p style='color:red'>Body</p>\r\n")


def test_desktop_email_still_renders_offline_in_a_mail_window(tmp_path, fakes, stills,
                                                              device_frames):
    sc = load(tmp_path, {"viewport": "640x360", "output": {"scale": 2}, "blur": [".k"],
                         "scenes": {"m": {"still": "m.html", "hold": "1s", "email": {
                             "from": "A <a@x.org>", "subject": "Hi <b>", "date": "Mon"}}}})
    build(sc)
    (body,) = [j for j in fakes["jobs"] if j.offline]
    assert body == RenderJob(html=None, file=sc.scenes["m"].still, viewport=(640, 360),
                             element=None, transparent=False, blur=(".k",), scale=2,
                             offline=True)
    assert body.label == "scene m"  # named in an offline render's errors
    look = effective_settings(sc, "m")
    assert look.frame.window == "mail"
    # the header block fits its two lines (From, Date): shorter than the three-line block
    assert mail_header_height({"from": "A", "date": "Mon"}) < MAIL_HEADER
    geo = layout(look, sc.viewport, 2,
                 mail_header=mail_header_height({"from": "A", "date": "Mon"}))
    assert geo.bar == round((BAR + mail_header_height({"from": "x", "date": "y"})) * geo.u)
    assert scene_geometry(sc, "m", look, layout(effective_settings(sc), sc.viewport, 2),
                          email_view(sc, "m")[0]) == geo
    page = mail_html(geo, look.frame, {"from": "A <a@x.org>", "subject": "Hi <b>",
                                       "date": "Mon"})
    assert [j.html for j in fakes["jobs"] if j.html == page] == [page]
    assert "Hi &lt;b&gt;" in page
    (image, _, _, frame) = stills["image"][0]
    assert frame == geo.page == (1280, 720) and stills["fit"] == []


def test_touch_eml_still_renders_its_body_under_the_header_strip(tmp_path, fakes, stills,
                                                                 device_frames):
    sc = load(tmp_path, {"viewport": "640x360",
                         "scenes": {"m": {"still": "m.eml", "device": "phone",
                                          "email": {"subject": "Mine"}}}})
    sc.scenes["m"].still.write_bytes(_EML)
    build(sc)
    (body,) = [j for j in fakes["jobs"] if j.offline]
    assert body.file is None and "<p style='color:red'>Body</p>" in body.html
    assert body.viewport == (390, 844 - 28 - TOUCH_MAIL_HEADER) and body.scale == 1
    look = effective_settings(sc, "m")
    geo = layout(look, sc.viewport, 1, screen=(390, 844),
                 strips=(("status", 28), ("mail", TOUCH_MAIL_HEADER)))
    assert scene_geometry(sc, "m", look, layout(effective_settings(sc), sc.viewport, 1)) == geo
    assert geo.page == (390, 844 - 28 - TOUCH_MAIL_HEADER) and geo.bar > 0
    header = {"from": "Taskboard <n@t.app>", "subject": "Mine", "date": "Mon 8:02 AM"}
    page = device_html(geo, look.frame, header)
    assert any(j.html == page for j in fakes["jobs"])
    (_, _, _, frame) = stills["image"][0]
    assert frame == geo.page


def test_desktop_eml_still_body_is_an_html_job(tmp_path, fakes, stills, device_frames):
    sc = load(tmp_path, {"viewport": "640x360", "scenes": {"m": {"still": "m.eml"}}})
    sc.scenes["m"].still.write_bytes(_EML)
    build(sc)
    (body,) = [j for j in fakes["jobs"] if j.offline]
    assert body.file is None and body.viewport == (640, 360) and "Body" in body.html
    look = effective_settings(sc, "m")
    header = {"from": "Taskboard <n@t.app>", "subject": "Overdue", "date": "Mon 8:02 AM"}
    page = mail_html(layout(look, sc.viewport, 1, mail_header=mail_header_height(header)),
                     look.frame, header)
    assert any(j.html == page for j in fakes["jobs"])


def test_eml_without_a_body_is_a_build_error(tmp_path, fakes, stills):
    sc = load(tmp_path, {"viewport": "640x360", "scenes": {"m": {"still": "m.eml"}}})
    sc.scenes["m"].still.write_bytes(
        b"Content-Type: application/pdf\r\nContent-Disposition: attachment\r\n\r\nxx\r\n")
    with pytest.raises(BuildError, match=r"^scene m: m\.eml: no text/html or text/plain part$"):
        build(sc)
    assert fakes["render"] == 0


def test_email_frames_one_per_distinct_header(tmp_path, fakes, stills, device_frames):
    same = {"still": "m.html", "email": {"subject": "A"}}
    sc = load(tmp_path, {"viewport": "640x360",
                         "scenes": {"m1": same, "m2": same,
                                    "m3": {"still": "m.html", "email": {"subject": "B"}}}})
    build(sc)
    look = effective_settings(sc, "m1")
    geo = layout(look, sc.viewport, 1, mail_header=0)  # a subject only: no header lines
    want = {mail_html(geo, look.frame, {"subject": s}) for s in ("A", "B")}
    pages = [j.html for j in fakes["jobs"] if j.html in want]
    assert sorted(pages) == sorted(want)  # each once
    assert len({j for j in fakes["jobs"] if j.offline}) == 1  # one equal job: one render


def test_without_email_scenes_no_job_is_offline(tmp_path, fakes, stills):
    (tmp_path / "page.html").write_text("<h1>x</h1>")
    sc = make(tmp_path, {"s": {"still": "page.html"}})
    build(sc)
    assert fakes["jobs"] and not any(j.offline for j in fakes["jobs"])


# --- the caption band: captioned framed scenes are fitted clear of the caption -------------

def test_scene_geometry_captioned_framed_scenes_reserve_the_caption_band(tmp_path):
    sc = load(tmp_path, {"output": {"size": "1080p"}, "style": {"frame": {"window": "browser"}},
                         "intro": {"card": "Hi"},
                         "scenes": {"d": {**REC, "caption": "Hello"}, "e": REC,
                                    "p": {**REC, "device": "phone", "caption": "Hi"},
                                    "q": {**REC, "device": "phone"},
                                    "m": {"still": "m.html", "email": {"subject": "S"},
                                          "caption": "Mail"}}})
    video = layout(effective_settings(sc), sc.viewport, 1)
    d = scene_geometry(sc, "d", effective_settings(sc, "d"), video)
    assert d == layout(effective_settings(sc, "d"), sc.viewport, 1, captioned=True) != video
    assert d.page == video.page and d.canvas == video.canvas  # the page is not refilmed
    assert d.window[1] + d.window[3] < video.window[1] + video.window[3]
    assert scene_geometry(sc, "e", effective_settings(sc, "e"), video) is video
    assert scene_geometry(sc, "_intro", effective_settings(sc, "_intro"), video) is video
    p, q = (scene_geometry(sc, n, effective_settings(sc, n), video) for n in "pq")
    assert p.page == q.page == PHONE_PAGE
    assert p == layout(effective_settings(sc, "p"), sc.viewport, 1, screen=(390, 844),
                       strips=PHONE_WEB, captioned=True)
    assert q == layout(effective_settings(sc, "q"), sc.viewport, 1, screen=(390, 844),
                       strips=PHONE_WEB)
    # the captioned phone keeps its size and place; its caption goes beside it
    assert p.window == q.window and p.caption_side > 0 == q.caption_side
    m = scene_geometry(sc, "m", effective_settings(sc, "m"), video, {"subject": "S"})
    assert m == layout(effective_settings(sc, "m"), sc.viewport, 1, mail_header=0,
                       captioned=True)


def test_scene_geometry_unframed_captioned_scene_keeps_the_video_geometry(tmp_path):
    sc = load(tmp_path, {"output": {"size": "1080p"}, "scenes": {"d": {**REC, "caption": "Hi"}}})
    video = layout(effective_settings(sc), sc.viewport, 1)
    assert scene_geometry(sc, "d", effective_settings(sc, "d"), video) is video



def test_build_renders_a_phone_caption_narrow_and_left_aligned(tmp_path, device_frames):
    sc = load(tmp_path, {"output": {"size": "1080p"},
                         "scenes": {"p": {"device": "phone", "still": "s.html", "hold": 1,
                                          "caption": "Beside the phone"},
                                    "d": {"still": "s.html", "hold": 1, "caption": "Centred"}}})
    # the fake renderer writes no PNGs: the build stops reading the first one, after
    # every job (the caption pages included) has been planned
    with pytest.raises(BuildError, match=r"FileNotFoundError: .*\.png"):
        build(sc)
    pages = {j.html for j in device_frames["jobs"] if j.element == "#wrap"}
    side = [p for p in pages if "Beside the phone" in p]
    centred = [p for p in pages if "Centred" in p]
    geo = scene_geometry(sc, "p", effective_settings(sc, "p"),
                         layout(effective_settings(sc), sc.viewport, 1))
    assert len(side) == 1 and "text-align:start" in side[0]
    assert f"max-width:{int(geo.caption_side / geo.u)}px" in side[0]
    assert len(centred) == 1 and "text-align:start" not in centred[0]


def test_scene_geometry_counts_hook_captions(tmp_path):
    sc = load(tmp_path, {"output": {"size": "1080p"},
                         "style": {"frame": {"window": "browser"}},
                         "scenes": {"p": {**REC, "device": "phone"},
                                    "t": {**REC, "device": "tablet"},
                                    "d": REC}})
    video = layout(effective_settings(sc), sc.viewport, 1)
    before = {n: scene_geometry(sc, n, effective_settings(sc, n), video) for n in "ptd"}
    assert before["p"].caption_side == 0 and before["d"] is video
    record_touch(sc, "p", PHONE_PAGE)
    record_touch(sc, "t", (820, 1112), device="tablet")
    record(sc, "d", captions=[(0.5, "From a hook")])
    for name in "pt":
        tl = load_timeline(timeline_path(sc, name))
        save_timeline(tl.model_copy(update={"captions": [(0.5, "From a hook")]}),
                      timeline_path(sc, name))
    after = {n: scene_geometry(sc, n, effective_settings(sc, n), video) for n in "ptd"}
    assert after["p"].window == before["p"].window and after["p"].caption_side > 0
    assert after["t"].window[3] < before["t"].window[3]  # clear of the band
    assert after["d"] == layout(effective_settings(sc, "d"), sc.viewport, 1, captioned=True)


def test_build_turns_a_failed_migration_into_a_build_error(tmp_path, monkeypatch):
    from annai.cache import MigrationError
    sc = make(tmp_path)
    monkeypatch.setattr(builder, "migrate", lambda sc: (_ for _ in ()).throw(MigrationError("cannot move x")))
    with pytest.raises(BuildError, match="cannot move x"):
        build(sc)

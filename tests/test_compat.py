"""Compatibility guards: today's fingerprints, render keys, frames, write kwargs and status.

The fixture project and the GOLDEN_* values live in compat_fixture.py. They were computed on
the code before any customization work. A task that changes one of them is wrong: new features
must leave the default path byte for byte alone.

The frame goldens are exact hashes. A mismatch reports whether every pixel is still within
1 LSB of the reference frames in fixtures/compat/frames.npz (a rounding change in a dependency).
To regenerate deliberately (a dependency bump, never a feature task): run frame_arrays(),
np.savez_compressed the result to frames.npz, and paste frame_hashes() over GOLDEN_FRAMES."""

import hashlib
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from moviepy import ColorClip
from moviepy.video.VideoClip import VideoClip
from PIL import Image, ImageDraw

from annai import compose
from annai.cache import (
    compose_fingerprint,
    manifest_entry,
    record_fingerprint,
    status,
)
from annai.compose import image_clip, scene_clip, write_video
from annai.models import effective_style, load_scenario
from annai.render import RenderJob, caption_html, card_look, render_card
from annai.timeline import Highlight, Timeline, load_timeline
from compat_fixture import (
    FIXTURE, GOLDEN_COMPOSE, GOLDEN_FRAMES, GOLDEN_RECORD, GOLDEN_RENDER, GOLDEN_WRITE_KWARGS, NAMES,
    TIMES, VP, project,
)


def render_jobs(sc) -> dict[str, RenderJob]:
    """One caption job and the intro card job, the way the builder makes them."""
    style, viewport = effective_style(sc), sc.viewport
    return {
        "caption": RenderJob(html=caption_html("Unread mail", style, viewport), file=None,
                             viewport=viewport, element="#wrap", transparent=True),
        "intro": RenderJob(html=render_card(sc.intro, card_look(sc, sc.intro), viewport), file=None,
                           viewport=viewport, element=None, transparent=False),
    }


def sha(arr: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()


def caption_png(path: Path) -> Path:
    img = Image.new("RGBA", (40, 12), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle((1, 1, 38, 10), fill=(20, 20, 20, 200))
    d.line((4, 6, 35, 6), fill=(255, 255, 255, 255))
    img.save(path)
    return path


def card_png(path: Path) -> Path:
    x = np.arange(64)[None, :]
    y = np.arange(48)[:, None]
    shape = (48, 64)
    arr = np.stack([np.broadcast_to((x * 4 + y) % 256, shape), np.broadcast_to((y * 5) % 256, shape),
                    np.full(shape, 90)], axis=2)
    Image.fromarray(arr.astype(np.uint8)).save(path)
    return path


def still_png(path: Path) -> Path:
    img = Image.new("RGB", (32, 48), (200, 80, 40))  # narrower than the viewport: letterboxed
    ImageDraw.Draw(img).rectangle((4, 4, 27, 43), outline=(255, 255, 255))
    img.save(path)
    return path


def timeline() -> Timeline:
    cursor = [(round(0.1 + 0.04 * i, 3), 6.0 + 1.2 * i, 8.0 + 0.8 * i) for i in range(30)]
    return Timeline(
        viewport=VP, start=0.1, end=1.9, steps=[], captions=[],
        cursor=cursor, clicks=[(0.9, 30.0, 20.0)],
        highlights=[Highlight(boxes=[(0.3, 10.0, 12.0, 20.0, 14.0)], until=1.5)])


def frame_hashes() -> dict[str, list[str]]:
    return {k: [sha(f) for f in v] for k, v in frame_arrays().items()}


def frame_arrays() -> dict[str, list[np.ndarray]]:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        cap = caption_png(tmp / "cap.png")
        out = {}
        clip = scene_clip(FIXTURE / "clip.mp4", timeline(), [(0.2, 1.4, cap)], effective_style_default())
        out["scene"] = [np.array(clip.get_frame(t)) for t in TIMES]
        clip.close()
        clip = image_clip(card_png(tmp / "card.png"), 2.0, [], VP)
        out["card"] = [np.array(clip.get_frame(t)) for t in TIMES]
        clip.close()
        clip = image_clip(still_png(tmp / "still.png"), 2.0, [(0.0, 2.0, cap)], VP)
        out["still"] = [np.array(clip.get_frame(t)) for t in TIMES]
        clip.close()
        return out


def effective_style_default():
    from annai.models import Style
    return Style(accent="#e8590c")


def captured_write_kwargs(monkeypatch, tmp_path: Path, bitrate: int | None) -> dict:
    seen: dict = {}

    def fake(self, filename, *args, **kwargs):
        seen["args"] = list(args)
        seen["kwargs"] = kwargs
        Path(filename).write_bytes(b"x")

    monkeypatch.setattr(VideoClip, "write_videofile", fake)
    write_video([ColorClip(VP, color=(1, 2, 3), duration=0.2)], tmp_path / "o.mp4", bitrate=bitrate)
    return json.loads(json.dumps(seen))


def test_record_fingerprints_pinned(tmp_path):
    sc = load_scenario(project(tmp_path))
    assert {n: record_fingerprint(sc, n) for n in NAMES} == GOLDEN_RECORD


def test_compose_fingerprints_pinned(tmp_path):
    sc = load_scenario(project(tmp_path))
    assert {n: compose_fingerprint(sc, n) for n in NAMES} == GOLDEN_COMPOSE


def test_render_keys_pinned(tmp_path):
    sc = load_scenario(project(tmp_path))
    assert {k: job.key for k, job in render_jobs(sc).items()} == GOLDEN_RENDER


def test_default_frames_pinned():
    frames = frame_arrays()
    got = {k: [sha(f) for f in v] for k, v in frames.items()}
    if got != GOLDEN_FRAMES:
        ref = np.load(FIXTURE / "frames.npz")
        worst = max(
            float(np.abs(f.astype(np.float64) - ref[f"{k}{i}"].astype(np.float64)).max())
            for k, v in frames.items() for i, f in enumerate(v))
        verdict = ("every pixel is within 1 LSB (a rounding change)" if worst <= 1
                   else f"pixels differ by up to {worst:g}")
        pytest.fail(f"default frames changed: {verdict}\n{got}")


def test_write_video_kwargs_pinned(monkeypatch, tmp_path):
    assert {
        "default": captured_write_kwargs(monkeypatch, tmp_path, None),
        "bitrate": captured_write_kwargs(monkeypatch, tmp_path, 123456),
    } == GOLDEN_WRITE_KWARGS


def test_upgrade_status_ok(tmp_path):
    """A project built by the code before customization is still ``ok``."""
    sc = load_scenario(project(tmp_path, state=True))
    for scene in ("inbox", "compose"):
        clip = sc.root / "clips" / "compat" / f"{scene}.webm"
        clip.write_bytes(b"x")
    (sc.root / "out" / "compat.mp4").write_bytes(b"x")
    assert status(sc) == {n: "ok" for n in NAMES}  # the legacy layout is moved on first use
    assert not (sc.root / "clips").exists() and not (sc.root / "out" / "compat.json").exists()
    for scene in ("inbox", "compose"):  # written before focus boxes: they load with none
        tl = load_timeline(sc.root / ".build" / "compat" / "clips" / f"{scene}.timeline.json")
        assert tl is not None and tl.focus == []
    for n in NAMES:  # and the manifest on disk is exactly what a build would write today
        assert json.loads((sc.root / ".build" / "compat" / "manifest.json").read_text())["scenes"][n] == manifest_entry(sc, n)


def test_extra_asset_changes_nothing(monkeypatch, tmp_path):
    """A new built-in page template (annai/assets/zz.html) must not perturb any existing key."""
    from annai import cache, render
    assets = tmp_path / "assets"
    shutil.copytree(Path(render.__file__).parent / "assets", assets)
    (assets / "zz.html").write_text("<p>new</p>")
    monkeypatch.setattr(cache, "_ASSETS", assets)
    monkeypatch.setattr(render, "ASSETS", assets)
    sc = load_scenario(project(tmp_path))
    assert {n: record_fingerprint(sc, n) for n in NAMES} == GOLDEN_RECORD
    assert {n: compose_fingerprint(sc, n) for n in NAMES} == GOLDEN_COMPOSE
    assert {k: job.key for k, job in render_jobs(sc).items()} == GOLDEN_RENDER


V1 = re.compile(
    r"\.(set_(duration|start|end|position|audio|mask|fps|opacity|layer|make_frame|pos|memoize)"
    r"|subclip|fl|fl_image|fl_time|volumex)\(|make_frame=")


def test_v1_pattern_self_test():
    assert V1.search("clip.set_position((0, 0))")
    assert V1.search("x.subclip(1, 2)")
    assert V1.search("VideoClip(make_frame=f)")
    assert not V1.search("page.set_content(html)")
    assert not V1.search("page.set_default_timeout(5)")
    assert not V1.search("clip.subclipped(1, 2)")


def test_no_moviepy_v1_api():
    hits = [f"{p.relative_to(Path(compose.__file__).parent)}:{n}: {line.strip()}"
            for p in sorted(Path(compose.__file__).parent.rglob("*.py"))
            for n, line in enumerate(p.read_text().splitlines(), 1) if V1.search(line)]
    assert hits == []

"""Compatibility guards: today's fingerprints, render keys, frames, write kwargs and status.

The GOLDEN_* values were computed on the code before any customization work. A task that
changes one of them is wrong: new features must leave the default path byte for byte alone.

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
    compose_fingerprint, manifest_entry, record_fingerprint, status,
)
from annai.compose import image_clip, scene_clip, write_video
from annai.models import effective_style, load_scenario
from annai.render import RenderJob, caption_html, card_look, render_card
from annai.timeline import Highlight, Timeline

# The state/ files are force-added (git add -f): clips/ and out/ are git-ignored.
FIXTURE = Path(__file__).parent / "fixtures" / "compat"
VP = (64, 48)
NAMES = ["_intro", "inbox", "compose", "email", "_outro"]
TIMES = (0.2, 0.8, 1.6)

GOLDEN_RECORD: dict[str, str | None] = {'_intro': None,
 'inbox': '47c27ef59db3fd1547c71d55c3d292f857303e684c7fa7167d51b6d4411446be',
 'compose': '780e749808bda7726c2b744e13e21d4ec4f7faadbbada3f0d3f5e1e22aff0112',
 'email': None,
 '_outro': None}
GOLDEN_COMPOSE: dict[str, str] = {'_intro': '7e8e8d61ef6dbb624a729adad1d6b1c0a2bcf33f6189682ae1450d07cdcd5ea2',
 'inbox': '747f916d9028c27043a6a51244e71f882828d5139977a3b906aca50f30981fea',
 'compose': '6f22e82376b096d9c3833de8e835d0a90e013173d4fc7a823caad4393d75d34f',
 'email': '836917b7c2e962c2770ff345c7245d5b90c443d9e89b920196567a0e2bf44f09',
 '_outro': 'bc3acbf3bc6df6bed5fead62962142cbaca29f5fb0aad556c04908775d11e3d8'}
GOLDEN_RENDER: dict[str, str] = {'caption': '5cc981883166f8a230281b49eebb88b0ed12dd88a98518e8fcaf4747428c6d99',
 'intro': '8f1c8dc14b873fe276e8b8b0c4f3e23b70527150584833d140ad614a85d730f2'}
GOLDEN_FRAMES: dict[str, list[str]] = {'scene': ['afb6a4a54b6e392a0de1b9a111916585be1ab44832ec5988152f23dc313e36bb',
           '356f57ad22f446fe59827abcdf7de96a70f0660b864fd36049f3b97fa4e6fcef',
           '3f33b4deb76082df7025f747280e47be9173be5b4ba6058e77a64fb06dfad324'],
 'card': ['7756182b59fbbaed42faaee214b872e3586195ef37c273f650d1210e387b90fb',
          '9ffae0011b5828959cd7500f23f9b1ebc6645a63eb223e5e7d7019cd064977e7',
          '8c3560e60a9097e2d3cbbd356b96181cba9787ee3930580886358d7ac7900ffb'],
 'still': ['ee82bcf8a62d1279a94c4a62e66fed8fd409b6e117bdabc8fd6c140ff0196f36',
           '2a8f3534de9f5ac7921ba6cdcd86c76aaf14472f32f6072ae06e80dfee3b7c2b',
           '081d5ff1cb6eee91a4fb143f0789e3bf412ca5bb657df48ad9590f5e4ccf3676']}
GOLDEN_WRITE_KWARGS: dict = {'default': {'args': [],
             'kwargs': {'fps': 25,
                        'codec': 'libx264',
                        'audio': False,
                        'preset': 'medium',
                        'bitrate': None,
                        'ffmpeg_params': ['-crf',
                                          '23',
                                          '-pix_fmt',
                                          'yuv420p',
                                          '-movflags',
                                          '+faststart'],
                        'logger': None}},
 'bitrate': {'args': [],
             'kwargs': {'fps': 25,
                        'codec': 'libx264',
                        'audio': False,
                        'preset': 'medium',
                        'bitrate': '123456',
                        'ffmpeg_params': ['-pix_fmt', 'yuv420p', '-movflags', '+faststart'],
                        'logger': None}}}


def project(tmp_path: Path, *, state: bool = False) -> Path:
    """A copy of the fixture scenario (without or with the built state); returns its yaml."""
    root = tmp_path / "proj"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("state", "clip.mp4"))
    if state:
        shutil.copytree(FIXTURE / "state", root, dirs_exist_ok=True)
    return root / "compat.yaml"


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
    assert status(sc) == {n: "ok" for n in NAMES}
    for n in NAMES:  # and the manifest on disk is exactly what a build would write today
        assert json.loads((sc.root / "out" / "compat.json").read_text())["scenes"][n] == manifest_entry(sc, n)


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

"""Build-time gates (run with ``-m perf`` on the dev machine; excluded by default).

``perf_fixture`` makes a 10 s recorded-style clip with a timeline, and pre-seeds the render
cache, so ``build()`` runs no browser: it measures MoviePy compositing and the encode."""

import time
from pathlib import Path

import numpy as np
import pytest
import yaml
from moviepy import VideoClip
from PIL import Image, ImageDraw

from annai import builder
from annai.builder import build
from annai.cache import clip_path, record_fingerprint, timeline_path, write_sidecar
from annai.models import Scenario, load_scenario
from annai.timeline import Highlight, Timeline, save_timeline

pytestmark = pytest.mark.perf

DURATION = 10.0
CAPTIONS = [(0.5, "Open the inbox"), (3.0, "Find the unread mail"),
            (5.5, "Write a reply"), (8.0, "Send it")]

# Fastest of 5 build() runs of perf_fixture(tmp_path) on the unmodified code (Task 1), measured
# on BASELINE_MACHINE. The minimum, not the median: load only ever makes a run slower.
BASELINE_MACHINE = "AMD Ryzen AI 9 HX 370, 24 threads, Linux, Python 3.13"
BASELINE_SECONDS = 3.8  # fastest of 5 runs, in each of three sessions: 3.80, 3.85, 3.84 s


def _write_clip(path: Path, size: tuple[int, int]) -> None:
    """A VP9 webm (like a recording) of a gradient that moves, so every frame differs."""
    w, h = size
    base = (np.arange(w * 2)[None, :, None] * 255 // (w * 2) * np.ones((h, 1, 3))).astype(np.uint8)
    base[:, :, 1] = (np.arange(h)[:, None] * 255 // h)

    def frame(t: float) -> np.ndarray:
        shift = int(t * w / DURATION)
        return base[:, shift:shift + w]

    clip = VideoClip(frame_function=frame, duration=DURATION)
    path.parent.mkdir(parents=True, exist_ok=True)
    clip.write_videofile(str(path), fps=25, codec="libvpx-vp9", audio=False, logger=None,
                         ffmpeg_params=["-deadline", "realtime", "-cpu-used", "8", "-b:v", "3M"])
    clip.close()


# The scene's steps and when the timeline says each started: clicks and a highlight, so an
# automatic zoom has targets (verbs in style.zoom.on). The default build ignores them (no
# step captions, no zoom, no frame: no layer or per-frame work depends on them), so
# BASELINE_SECONDS, measured with a single `go` step, still holds.
STEPS = [{"go": "/"}, {"click": "#inbox"}, {"highlight": ".unread"}, {"click": "#reply"},
         {"click": "#send"}]
STEP_TIMES = [(1, 0.0), (2, 2.0), (3, 3.0), (4, 4.5), (5, 7.0)]


def _timeline(viewport: tuple[int, int], scale: int = 1) -> Timeline:
    w, h = viewport
    stops = [(0.5, 0.2, 0.3), (2.5, 0.6, 0.4), (5.0, 0.5, 0.7), (7.5, 0.8, 0.6), (9.5, 0.3, 0.5)]
    cursor = []
    for (t0, x0, y0), (t1, x1, y1) in zip(stops, stops[1:]):
        for i in range(int((t1 - t0) / 0.04)):
            f = i / int((t1 - t0) / 0.04)
            cursor.append((round(t0 + i * 0.04, 3), (x0 + (x1 - x0) * f) * w, (y0 + (y1 - y0) * f) * h))
    clicks = [(2.5, 0.6 * w, 0.4 * h), (5.0, 0.5 * w, 0.7 * h), (7.5, 0.8 * w, 0.6 * h)]
    ring = Highlight(boxes=[(3.0, 0.4 * w, 0.35 * h, 0.2 * w, 0.1 * h)], until=6.0)
    return Timeline(viewport=viewport, start=0.0, end=DURATION, steps=STEP_TIMES,
                    captions=CAPTIONS, cursor=cursor, clicks=clicks, highlights=[ring],
                    scale=scale)


def perf_fixture(tmp_path: Path, scale: int = 1, settings: dict | None = None) -> Scenario:
    """A scenario of one recorded scene (10 s, CSS viewport 1280x720 recorded at device scale
    ``scale``: a 1280*scale x 720*scale clip, ``output: {scale}``) between an intro and outro
    card. ``settings``: more top-level scenario keys (``output`` merges into the scale).

    The timeline (CSS px, ``scale`` logged) has glides, three clicks, a ring and four
    captions. Run ``seed_renders`` (an autouse fixture here) before the first build so the
    caption and card PNGs exist."""
    viewport = (1280, 720)
    page = (viewport[0] * scale, viewport[1] * scale)
    tmp_path.mkdir(parents=True, exist_ok=True)
    doc = {
        "base_url": "http://x", "viewport": f"{viewport[0]}x{viewport[1]}",
        "intro": {"card": "Perf", "subtitle": "A recorded scene", "hold": 2},
        "outro": {"card": "Done", "hold": 2},
        "scenes": {"main": {"steps": STEPS}},
    }
    settings = dict(settings or {})
    output = {**({"scale": scale} if scale != 1 else {}), **settings.pop("output", {})}
    if output:
        doc["output"] = output
    doc.update(settings)
    (tmp_path / "perf.yaml").write_text(yaml.safe_dump(doc))
    sc = load_scenario(tmp_path / "perf.yaml")
    _write_clip(clip_path(sc, "main"), page)
    save_timeline(_timeline(viewport, scale), timeline_path(sc, "main"))
    write_sidecar(sc, "main", fingerprint=record_fingerprint(sc, "main"))
    return sc


@pytest.fixture(autouse=True)
def seed_renders(monkeypatch):
    """Stand in for Chromium: write a PNG at each job's cache path, at the job's viewport
    times its device scale as Chromium would, then run the real ``render_all``, which finds
    every PNG present and starts no browser."""
    real = builder.render_all

    def seeded(jobs, cache, executable):
        jobs = list(jobs)
        cache.mkdir(parents=True, exist_ok=True)
        for job in jobs:
            path = cache / f"{job.key}.png"
            if path.exists():
                continue
            w, h = round(job.viewport[0] * job.scale), round(job.viewport[1] * job.scale)
            if job.transparent:  # a caption box
                img = Image.new("RGBA", (w // 2, h // 10), (0, 0, 0, 0))
                ImageDraw.Draw(img).rounded_rectangle(
                    (0, 0, w // 2 - 1, h // 10 - 1), radius=h // 40, fill=(20, 20, 20, 210))
            else:  # a card
                img = Image.new("RGB", (w, h), (11, 114, 133))
            img.save(path)
        return real(jobs, cache, executable)

    monkeypatch.setattr(builder, "render_all", seeded)


def time_builds(sc: Scenario, runs: int = 5) -> list[float]:
    """Seconds per ``build(sc)``; one untimed build first seeds the render cache and warms ffmpeg."""
    build(sc)
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        build(sc)
        times.append(time.perf_counter() - start)
    return times


def test_default_build_gate(tmp_path):
    """Best of 5 builds <= 1.5x the baseline; on a miss the timed builds run once more and
    the gate fails only if both attempts miss (a loaded machine slows a whole attempt)."""
    sc = perf_fixture(tmp_path)
    limit = 1.5 * BASELINE_SECONDS
    attempts = []
    for _ in range(2):
        times = time_builds(sc)
        attempts.append(times)
        if min(times) <= limit:
            return
    raise AssertionError(f"best of both attempts over {limit:.2f}s (baseline "
                         f"{BASELINE_SECONDS}s): {attempts}")


def median_ms(fn, runs: int = 50) -> float:
    fn()  # warm the caches (LUT, mask)
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return sorted(times)[runs // 2] * 1000


def test_spotlight_gate():
    from annai.spotlight import SPOT_RADIUS, apply_spotlight
    rng = np.random.default_rng(0)
    frame = rng.integers(0, 256, (1440, 2560, 3), dtype=np.uint8)
    buf = np.empty_like(frame)
    ms = median_ms(lambda: apply_spotlight(frame, (900, 500, 700, 300), 0.55, 16, SPOT_RADIUS,
                                                    out_buf=buf))
    assert ms <= 8.0, f"spotlight median {ms:.2f} ms per 2560x1440 frame"


@pytest.mark.parametrize("frame", [{}, {"window": "browser"}, {"window": "plain"}])
def test_stage_frame_gate(frame):
    """A 2560x1440 page into a 1920x1080 canvas with the spotlight, three sprites (ring, ripple,
    cursor) and a caption, with and without a window (its rounded corners blended): the staged
    per-frame cost."""
    from annai.compose import scaled
    from annai.settings import resolve
    from annai.stage import Stage, layout, scene_plan

    look = resolve({"output": {"scale": 2, "size": "1080p"},
                    "style.highlight": {"spotlight": True}, "style.frame": frame})
    geo = layout(look, (1280, 720), 2)
    assert geo.page == (2560, 1440) and geo.canvas == (1920, 1080) and not geo.passthrough
    tl = Timeline(viewport=(1280, 720), start=0.0, end=4.0, steps=[], captions=[], scale=2,
                  cursor=[(round(0.04 * i, 3), 300.0 + 4 * i, 200.0 + 2 * i) for i in range(60)],
                  clicks=[(1.0, 500.0, 300.0)],
                  highlights=[Highlight(boxes=[(0.5, 450.0, 250.0, 300.0, 120.0)], until=3.5)])
    caption = np.zeros((150, 1400, 4), np.uint8)
    caption[24:-24, 24:-24] = (20, 16, 24, 220)
    plan, rects = scene_plan(tl, None, [(0.0, 4.0, caption)], look, (37, 99, 235), geo)
    t = 1.05
    assert len(plan.page_blits(t)) == 3 and plan.spot(t) and plan.caption_blits(t)
    assert (geo.radius > 0) == bool(frame)
    stage = Stage(geo, [(0.0, np.zeros((1080, 1920, 3), np.uint8))], plan, rects)
    rng = np.random.default_rng(0)
    page = rng.integers(0, 256, (1440, 2560, 3), dtype=np.uint8)
    ms = median_ms(lambda: stage.frame(page, t))
    assert ms <= 25.0, f"Stage.frame median {ms:.2f} ms (2560x1440 -> 1920x1080)"


def test_stage_frame_device_gate():
    """A 780x1688 phone page (390x844 at scale 2) into a 1920x1080 canvas through the phone
    window (all four screen corners blended) with the spotlight, a ring, a ripple, a tap and a
    caption: the staged per-frame cost of a touch scene."""
    from annai.settings import resolve
    from annai.stage import Stage, layout, scene_plan

    look = resolve({"output": {"scale": 2, "size": "1080p"},
                    "style.highlight": {"spotlight": True}, "style.frame": {"window": "phone"}})
    geo = layout(look, (1280, 720), 2, screen=(390, 844))
    assert geo.page == (780, 1688) and geo.canvas == (1920, 1080) and geo.device == "phone"
    tl = Timeline(viewport=(390, 844), start=0.0, end=4.0, steps=[], captions=[], scale=2,
                  device="phone",
                  cursor=[(round(0.04 * i, 3), 100.0 + 2 * i, 300.0 + 3 * i) for i in range(60)],
                  clicks=[(1.0, 200.0, 400.0)],
                  highlights=[Highlight(boxes=[(0.5, 120.0, 350.0, 160.0, 90.0)], until=3.5)])
    caption = np.zeros((150, 1400, 4), np.uint8)
    caption[24:-24, 24:-24] = (20, 16, 24, 220)
    plan, rects = scene_plan(tl, None, [(0.0, 4.0, caption)], look, (37, 99, 235), geo)
    t = 1.05
    assert len(plan.page_blits(t)) == 3 and plan.taps and plan.spot(t) and plan.caption_blits(t)
    assert len(Stage._corner_patches(geo)) == 4
    stage = Stage(geo, [(0.0, np.zeros((1080, 1920, 3), np.uint8))], plan, rects)
    rng = np.random.default_rng(0)
    page = rng.integers(0, 256, (1688, 780, 3), dtype=np.uint8)
    ms = median_ms(lambda: stage.frame(page, t))
    assert ms <= 25.0, f"Stage.frame median {ms:.2f} ms (780x1688 phone -> 1920x1080)"


def _zoom_rects(n: int = 10) -> np.ndarray:
    """A camera mid-way through a zoom on a 2560x1440 page: a fractional box at ~1.6x."""
    return np.array([(731.37, 402.81, 1600.5, 900.28)] * n)


def test_stage_frame_zoom_gate():
    """``Stage.frame`` with a zoom crop: a 2560x1440 page with the overlay into a 1920x1080
    canvas, the camera box fractional. The resize alone (one float-box resize in strips)
    has its own budget."""
    from PIL import Image

    from annai.compose import scaled
    from annai.settings import resolve
    from annai.spotlight import _raw_bytes
    from annai.stage import Stage, layout, resize_into, scene_plan

    look = resolve({"output": {"scale": 2, "size": "1080p"},
                    "style.highlight": {"spotlight": True}, "style.frame": {"window": "browser"}})
    geo = layout(look, (1280, 720), 2)
    tl = Timeline(viewport=(1280, 720), start=0.0, end=4.0, steps=[], captions=[], scale=2,
                  cursor=[(round(0.04 * i, 3), 300.0 + 4 * i, 200.0 + 2 * i) for i in range(60)],
                  clicks=[(1.0, 500.0, 300.0)],
                  highlights=[Highlight(boxes=[(0.5, 450.0, 250.0, 300.0, 120.0)], until=3.5)])
    caption = np.zeros((150, 1400, 4), np.uint8)
    caption[24:-24, 24:-24] = (20, 16, 24, 220)
    plan, _ = scene_plan(tl, None, [(0.0, 4.0, caption)], look, (37, 99, 235), geo)
    t = 1.05
    stage = Stage(geo, [(0.0, np.zeros((1080, 1920, 3), np.uint8))], plan, _zoom_rects(200))
    rng = np.random.default_rng(0)
    page = rng.integers(0, 256, (1440, 2560, 3), dtype=np.uint8)
    ms = median_ms(lambda: stage.frame(page, t))
    x0, y0, w, h = _zoom_rects(1)[0]
    img = Image.fromarray(page)
    dst = np.empty((geo.content[3], geo.content[2], 3), np.uint8)
    resize = median_ms(lambda: resize_into(img, (x0, y0, x0 + w, y0 + h), dst, _raw_bytes))
    print(f"\nStage.frame with zoom: {ms:.2f} ms; resize {resize:.2f} ms")
    assert resize <= 15.0, f"zoom resize median {resize:.2f} ms"
    assert ms <= 25.0, f"Stage.frame with zoom median {ms:.2f} ms (2560x1440 -> 1920x1080)"


ALL_FEATURES = {
    "output": {"size": "1080p"},
    "style": {"zoom": {"auto": True}, "frame": {"window": "browser"},
              "highlight": {"spotlight": True}, "cursor": {"style": "hand"},
              "caption": {"position": "top"}},
}


def test_all_features_gate(tmp_path):
    """Scale 2 + 1080p + zoom + frame + spotlight + hand cursor + top captions (mp4 only):
    median of 3 builds <= 4x the median default build of the scale-1 fixture, both measured
    here (spec 11.3)."""
    import statistics

    default = statistics.median(time_builds(perf_fixture(tmp_path / "default"), runs=3))
    sc = perf_fixture(tmp_path / "all", scale=2, settings=ALL_FEATURES)
    from annai.cache import timeline_path as tl_path
    from annai.settings import effective_settings
    from annai.stage import layout, scene_plan
    from annai.timeline import load_timeline
    look = effective_settings(sc, "main")
    _, rects = scene_plan(load_timeline(tl_path(sc, "main")), sc.scenes["main"], [], look,
                          (0, 0, 255), layout(look, sc.viewport, 2))
    assert rects is not None and rects[:, 2].min() < 2560 / 1.5  # the zoom fires
    full_times = time_builds(sc, runs=3)
    full = statistics.median(full_times)
    print(f"\ndefault {default:.2f}s, all features {full:.2f}s ({full / default:.2f}x): "
          f"{full_times}")
    assert full <= 4 * default, f"all features {full:.2f}s > 4 x default {default:.2f}s"

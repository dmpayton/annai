import functools
import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
import yaml
from PIL import Image

from annai import recorder
from annai.cache import (
    clip_dir, clip_path, fail_path, read_sidecar, record_fingerprint, sidecar_path, timeline_path,
)
from annai.models import load_scenario
from annai.recorder import RecordError, record_scene
from annai.timeline import load_timeline

pytestmark = pytest.mark.browser
SITE = Path(__file__).parent / "fixtures" / "site"


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _serve():
    handler = functools.partial(_Quiet, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture(scope="module")
def base_url():
    server, url = _serve()
    yield url
    server.shutdown()


@pytest.fixture(scope="module")
def other_origin():
    server, url = _serve()  # another port = another origin
    yield url
    server.shutdown()


# A `run` hook asserting the page is clean: no annai globals, no annai elements
# besides the blur <style>, and `.secret` (if present) blurred. ORIGIN: the page's origin.
CHECK_CLEAN = """
def step(page, ctx):
    state = page.evaluate('''() => {
        const s = document.querySelector('.secret');
        return {
            annai: typeof window.annai,
            ids: [...document.querySelectorAll('[id^=annai]')].map(e => e.id),
            secret: s ? getComputedStyle(s).filter : null,
            modal: s ? !!s.closest('dialog:modal') : null,
            url: location.href,
        };
    }''')
    assert state['annai'] == 'undefined', state
    assert state['ids'] == ['annai-blur'], state
    assert state['url'].startswith(ORIGIN), state
    if SECRET:
        assert 'blur' in (state['secret'] or ''), state
        assert state['modal'], state
"""


def check_clean(origin, secret=False):
    return f"ORIGIN = {origin!r}\nSECRET = {secret!r}\n{CHECK_CLEAN}"


def mean_luma(png):
    # Pillow, not a system ffprobe: annai needs no system ffmpeg, nor do its tests.
    with Image.open(png) as im:
        return float(np.asarray(im.convert("L")).mean())


@pytest.fixture(autouse=True)
def short_timeout(monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)


def make(tmp_path, base_url, scenes, base_extra="", **extra):
    (tmp_path / "base.yaml").write_text(f"base_url: {base_url}\n{base_extra}")
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"extends": "base.yaml", "viewport": "640x360", "scenes": scenes,
                                    **extra}))
    return load_scenario(path)


def probe_frames(path):
    """Decoded video frames, via the ffmpeg binary MoviePy bundles (imageio-ffmpeg)."""
    frames, _ = imageio_ffmpeg.count_frames_and_secs(str(path))
    return frames


def test_two_step_scene_records_clip_and_sidecar(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"home": {"start": "/index.html", "steps": [
        {"hover": {"css": ".item", "nth": "50%"}, "caption": "Hover"},
        {"click": ".button", "hold": "0.3s"},
    ]}})
    out = record_scene(sc, "home")
    assert out == clip_path(sc, "home")
    assert out.stat().st_size > 0
    assert probe_frames(out) > 0
    side = read_sidecar(sc, "home")
    assert side["record_fingerprint"] == record_fingerprint(sc, "home")
    assert not fail_path(sc, "home").exists()
    tl = load_timeline(timeline_path(sc, "home"))
    assert tl.start > 0
    assert tl.end > tl.start


def test_timeline_logs_steps_cursor_and_click(tmp_path, base_url):
    (tmp_path / "box.py").write_text(
        "import json\nfrom pathlib import Path\n"
        "def step(page, ctx):\n"
        "    b = page.locator('.button').bounding_box()\n"
        "    Path(__file__).with_name('box.json').write_text(json.dumps(b))\n")
    sc = make(tmp_path, base_url, {"home": {"start": "/index.html", "steps": [
        {"hover": {"css": ".item", "nth": "50%"}},
        {"click": ".button"},
        {"run": "box.py"},
    ]}})
    record_scene(sc, "home")
    tl = load_timeline(timeline_path(sc, "home"))
    assert [i for i, _ in tl.steps] == [1, 2, 3]
    assert tl.start <= tl.steps[0][1] < tl.steps[1][1] < tl.steps[2][1] < tl.end
    box = json.loads((tmp_path / "box.json").read_text())
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    assert len(tl.clicks) == 1
    t, x, y = tl.clicks[0]
    assert abs(x - cx) <= 2 and abs(y - cy) <= 2
    _, x, y = tl.cursor[-1]
    assert abs(x - cx) <= 2 and abs(y - cy) <= 2
    assert tl.steps[1][1] < t < tl.steps[2][1]
    # the first glide starts from the viewport centre
    assert tl.cursor[0][1:] == (320, 180)


def test_highlight_follows_scroll_and_clear_ends_it(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"x": {"start": "/long.html", "steps": [
        {"highlight": "#target"},
        {"scroll": 400},
        {"highlight": ""},
        {"hold": "0.5s"},
    ]}})
    record_scene(sc, "x")
    tl = load_timeline(timeline_path(sc, "x"))
    assert len(tl.highlights) == 1
    ring = tl.highlights[0]
    ys = [b[2] for b in ring.boxes]
    assert abs((ys[0] - ys[-1]) - 400) <= 5, ys
    assert len(ring.boxes) > 10  # sampled during the smooth scroll
    t3 = dict(tl.steps)[3]
    assert abs(ring.until - t3) <= 0.05, (ring.until, t3)


def test_calibration_click_matches_video(tmp_path, base_url):
    """Review Focus 3: a page-side change caused by a logged click shows in the
    video within two frames (80 ms) of the logged time."""
    from moviepy import VideoFileClip
    sc = make(tmp_path, base_url, {"x": {"start": "/flash.html", "steps": [
        {"click": "#b"}, {"hold": "0.5s"},
    ]}})
    record_scene(sc, "x")
    tl = load_timeline(timeline_path(sc, "x"))
    (t, _, _), = tl.clicks
    clip = VideoFileClip(str(clip_path(sc, "x")), audio=False)
    try:
        assert clip.get_frame(t - 0.3).mean() > 200  # white before the click
        dark = next(ft for ft, frame in clip.iter_frames(with_times=True) if frame.mean() < 50)
    finally:
        clip.close()
    print(f"calibration: click logged {t:.3f}, first dark frame {dark:.3f}, diff {dark - t:+.3f}")
    assert abs(dark - t) <= 0.08, (t, dark)


def test_failing_step_keeps_previous_clip(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"bad": {"start": "/index.html", "steps": [
        {"hover": ".button"},
        {"click": "#does-not-exist"},
    ]}})
    clip = clip_path(sc, "bad")
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"previous good clip")
    sidecar_path(sc, "bad").write_text('{"fingerprint": "old"}')
    timeline_path(sc, "bad").write_text('{"version": 1}')
    with pytest.raises(RecordError) as info:
        record_scene(sc, "bad")
    err = info.value
    assert err.scene == "bad" and err.step_index == 2
    assert str(err).startswith("step 2: ")
    assert fail_path(sc, "bad").stat().st_size > 0
    assert clip.read_bytes() == b"previous good clip"
    assert sidecar_path(sc, "bad").read_text() == '{"fingerprint": "old"}'
    assert timeline_path(sc, "bad").read_text() == '{"version": 1}'
    assert sorted(p.name for p in clip_dir(sc).iterdir()) == [
        "bad.fail.png", "bad.json", "bad.timeline.json", "bad.webm"]


def test_setup_failure_is_step_zero(tmp_path, base_url):
    (tmp_path / "setup.py").write_text("def setup(ctx):\n    raise RuntimeError('boom')\n")
    sc = make(tmp_path, base_url, {"x": {"start": "/index.html", "setup": "setup.py",
                                         "steps": [{"hold": "0.1s"}]}})
    with pytest.raises(RecordError, match=r"^setup: .*boom") as info:
        record_scene(sc, "x")
    assert info.value.step_index == 0
    assert not clip_path(sc, "x").exists()
    # The fail screenshot shows the page as it is (blank, so white).
    assert mean_luma(fail_path(sc, "x")) > 200


def test_first_go_marks_start_without_start_page(tmp_path, base_url):
    (tmp_path / "check.py").write_text(check_clean(base_url))
    sc = make(tmp_path, base_url, {"x": {"steps": [
        {"go": "/index.html", "caption": "First"},
        {"run": "check.py"},
    ]}}, blur=[".item"])
    record_scene(sc, "x")
    tl = load_timeline(timeline_path(sc, "x"))
    assert tl.start > 0 and tl.start >= tl.steps[0][1]
    assert tl.captions == []  # step captions come from the scenario at build time


def test_blur_on_second_origin_inside_modal_dialog(tmp_path, base_url, other_origin):
    (tmp_path / "link.py").write_text(
        "def step(page, ctx):\n"
        "    page.evaluate('''u => { const a = document.createElement('a');\n"
        "        a.id = 'xo'; a.href = u; a.textContent = 'elsewhere';\n"
        f"        document.body.prepend(a); }}''', {other_origin + '/dialog.html'!r})\n")
    (tmp_path / "check.py").write_text(check_clean(other_origin, secret=True))
    sc = make(tmp_path, base_url, {"x": {"start": "/index.html", "steps": [
        {"run": "link.py"},
        {"click": "#xo"},
        {"wait_for": ".secret"},
        {"run": "check.py"},
    ]}}, base_extra="blur: ['.secret']\n")
    record_scene(sc, "x")


def test_drag_within(tmp_path, base_url):
    # `to` (#labelB) sits far right of the lane; only within's x lands in #slotB.
    sc = make(tmp_path, base_url, {"x": {"start": "/form.html", "steps": [
        {"drag": {"from": "#card2", "to": "#labelB", "within": "#slotA"}},
        {"wait_for": "#slotB #card2"},
    ]}})
    record_scene(sc, "x")


def test_all_verbs_still_and_cards(tmp_path, base_url):
    (tmp_path / "setup.py").write_text(
        "from pathlib import Path\n"
        "def setup(ctx):\n"
        "    assert ctx.page.url == 'about:blank'  # runs before navigation\n"
        "    Path(__file__).with_name('setup-ran').write_text('1')\n")
    (tmp_path / "auth.py").write_text(  # next to base.yaml, which names it
        "def cookies(ctx):\n"
        "    return [{'name': 'sid', 'value': 'v', 'url': ctx.base_url}]\n")
    (tmp_path / "run.py").write_text(
        "def step(page, ctx):\n"
        "    ctx.caption('from run')\n"
        "    ctx.click(page.locator('#name'))\n"
        "    assert page.input_value('#name') == 'Ada'\n"
        "    assert ctx.base_url.startswith('http')\n"
        "    assert page.evaluate('document.cookie') == 'sid=v'\n"
        )
    (tmp_path / "still.html").write_text("<h1>Email</h1>")
    sc = make(tmp_path, base_url, {
        "tour": {"start": "/index.html", "setup": "setup.py", "steps": [
            {"scroll": 200},
            {"highlight": {"text": "Item 3"}},
            {"click": {"role": "button", "name": "Press me"}},
            {"wait_for": {"text": "clicked"}},
            {"go": "/form.html", "caption": "Form"},
            {"fill": {"css": "#name", "value": "Ada"}},
            {"select": {"css": "#colour", "value": "blue"}},
            {"drag": {"from": "#card", "to": "#to"}},
            {"wait_for": "#to #card"},
            {"screenshot": "form"},
            {"run": "run.py"},
            {"caption": ""},
        ]},
        "email": {"still": "still.html", "caption": "An email", "hold": "0.5s"},
    }, base_extra="auth:\n  hook: ./auth.py\n", intro={"card": "Hello", "subtitle": "Sub"})
    assert record_scene(sc, "tour").stat().st_size > 0
    assert record_scene(sc, "_intro") is None and record_scene(sc, "email") is None
    assert not clip_path(sc, "_intro").exists() and not clip_path(sc, "email").exists()
    assert (clip_dir(sc) / "tour-form.png").stat().st_size > 0
    assert (tmp_path / "setup-ran").exists()


ITEM_10_RECT = (
    "() => [...document.querySelectorAll('.item')]"
    ".find(e => e.textContent === 'Item 10').getBoundingClientRect()"
)


def test_highlight_scrolls_target_clear_of_caption_bar(tmp_path, base_url):
    # Park Item 10 at the very bottom of the viewport: Playwright counts it as
    # visible, but it is under the caption bar. After highlight it must sit
    # fully above the caption area.
    (tmp_path / "park.py").write_text(
        f"RECT = {ITEM_10_RECT!r}\n"
        "def step(page, ctx):\n"
        "    bottom = page.evaluate('(' + RECT + ')().bottom')\n"
        "    page.evaluate('d => scrollBy(0, d)', bottom - (ctx.page.viewport_size['height'] - 5))\n"
        "    assert page.evaluate('(' + RECT + ')().top') < page.viewport_size['height']\n")
    (tmp_path / "check.py").write_text(
        "from annai.recorder import CAPTION_CLEARANCE\n"
        f"RECT = {ITEM_10_RECT!r}\n"
        "def step(page, ctx):\n"
        "    r = page.evaluate('() => { const r = (' + RECT + ')(); "
        "return {top: r.top, bottom: r.bottom, vh: innerHeight}; }')\n"
        "    assert r['top'] >= 0 and r['bottom'] <= r['vh'] - CAPTION_CLEARANCE, r\n"
        "    assert ctx.log.highlight_open\n")
    sc = make(tmp_path, base_url, {"x": {"start": "/index.html", "steps": [
        {"caption": "A caption"},
        {"run": "park.py"},
        {"highlight": {"text": "Item 10"}},
        {"run": "check.py"},
    ]}})
    record_scene(sc, "x")


def test_setup_is_not_filmed(tmp_path, base_url):
    (tmp_path / "setup.py").write_text(
        "from pathlib import Path\n"
        "def setup(ctx):\n"
        "    ctx.go('/form.html')\n"
        # On the saved timeline's clock: log time minus where the video starts.
        "    Path(__file__).with_name('nav.txt').write_text(\n"
        "        str(ctx.log.now() - ctx._video_origin.offset))\n"
        "    ctx.caption('setup caption')\n"
        "    ctx.highlight('#card2')\n"
        "    ctx.click('#card2')\n"
        "    ctx.hold(1)\n")
    sc = make(tmp_path, base_url, {"x": {"start": "/index.html", "setup": "setup.py", "steps": [
        {"caption": "Real"}, {"hover": ".button"}]}})
    record_scene(sc, "x")
    tl = load_timeline(timeline_path(sc, "x"))
    nav = float((tmp_path / "nav.txt").read_text())
    assert not tl.start <= nav <= tl.end
    assert tl.start >= nav + 1.0
    assert tl.captions == [] and tl.highlights == []
    assert [t < tl.start for t, _, _ in tl.clicks] == [True]
    # the pointer carries over from setup
    assert any(t < tl.start for t, _, _ in tl.cursor)


def test_highlight_can_be_cleared(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"x": {"start": "/index.html", "steps": [
        {"highlight": ".item"},
        {"highlight": ""},
        {"highlight": ".button"},
        {"highlight": None},
    ]}})
    assert record_scene(sc, "x").stat().st_size > 0


def test_scene_hold_pauses_after_last_step(tmp_path, base_url):
    scenes = {name: {"start": "/index.html", "steps": [{"hover": ".button"}], **extra}
              for name, extra in (("plain", {}), ("held", {"hold": "1s"}))}
    sc = make(tmp_path, base_url, scenes)
    for name in scenes:
        record_scene(sc, name)
    plain, held = (tl.end - tl.start for tl in (load_timeline(timeline_path(sc, n)) for n in ("plain", "held")))
    assert held - plain >= 0.8, (plain, held)


def test_timing_click_pause_and_recorded_tail(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"home": {"start": "/index.html", "steps": [{"click": ".button"}]}},
              timing={"click_pause": "1s"})
    record_scene(sc, "home")
    tl = load_timeline(timeline_path(sc, "home"))
    (click_t, x, y), = tl.clicks
    glide_end = max(t for t, *_ in tl.cursor if t <= click_t)
    assert click_t - glide_end >= 1.0, (glide_end, click_t)
    assert tl.tail == 0.9
    assert tl.end - click_t >= 0.9


def _ring_y(tmp_path, base_url, position):
    tmp_path.mkdir()
    sc = make(tmp_path, base_url, {"x": {"start": "/top.html", "steps": [
        {"scroll": 300},
        {"highlight": "#target"},
        {"hold": "0.3s"},
    ]}}, style={"caption": {"position": position}})
    record_scene(sc, "x")
    return load_timeline(timeline_path(sc, "x")).highlights[0].boxes[0][2]


def test_top_caption_highlight_scrolls_target_below_the_caption_bar(tmp_path, base_url):
    # After `scroll: 300` the target sits 60 px below the top: clear for a bottom caption,
    # under the bar for a top one, which centres it.
    assert _ring_y(tmp_path / "bottom", base_url, "bottom") == pytest.approx(60, abs=2)
    assert _ring_y(tmp_path / "top", base_url, "top") >= recorder.CAPTION_CLEARANCE


# --- output.scale: the device-pixel spike (spec 5.1, D17) ---------------------------------
# text.html (12 px text filling the viewport) is filmed at scale 1 and 2 with one 1 s glide to
# the button; a frame after the glide is compared. Measured on Playwright 1.66 / Chromium 1228.

def _laplacian(gray: np.ndarray) -> float:
    """Mean absolute 4-neighbour Laplacian (no per-pixel Python)."""
    g = gray.astype(np.int32)
    lap = g[1:-1, :-2] + g[1:-1, 2:] + g[:-2, 1:-1] + g[2:, 1:-1] - 4 * g[1:-1, 1:-1]
    return float(np.abs(lap).mean())


def _gray(rgb: np.ndarray) -> np.ndarray:
    return np.asarray(Image.fromarray(rgb).convert("L"))


@pytest.fixture(scope="module")
def spike(tmp_path_factory, base_url):
    """Per scale: (still frame after the glide, distinct frames during the glide, timeline,
    screenshot size)."""
    from moviepy import VideoFileClip
    out = {}
    for scale in (1, 2):
        root = tmp_path_factory.mktemp(f"spike{scale}")
        sc = make(root, base_url, {"t": {"start": "/text.html", "steps": [
            {"hover": "#go"}, {"hold": "0.6s"}, {"screenshot": "shot"}]}},
            output={"scale": scale}, timing={"glide_min": "1s", "glide_max": "1s"})
        record_scene(sc, "t")
        tl = load_timeline(timeline_path(sc, "t"))
        glide = [t for t, _, _ in tl.cursor]
        clip = VideoFileClip(str(clip_path(sc, "t")), audio=False)
        try:
            assert tuple(clip.size) == (640 * scale, 360 * scale)
            still = clip.get_frame(glide[-1] + 0.4)
            frames = [f for t, f in clip.iter_frames(with_times=True) if glide[1] <= t <= glide[-1]]
        finally:
            clip.close()
        distinct = sum(1 for a, b in zip(frames, frames[1:])
                       if np.abs(a.astype(np.int16) - b).max() > 40)
        with Image.open(clip_dir(sc) / "t-shot.png") as shot:
            out[scale] = (still, distinct, tl, shot.size)
    return out


def test_scale_two_timeline_and_screenshot(spike):
    _, _, tl, shot = spike[2]
    assert tl.scale == 2 and tl.viewport == (640, 360)
    assert max(x for _, x, _ in tl.cursor) <= 640  # logged in CSS px
    assert shot == (1280, 720)
    assert spike[1][2].scale == 1 and spike[1][3] == (640, 360)


def test_scale_two_geometry(spike):
    """reduce(2) of the 2x frame is the 1x frame (layout, position), and the 2x frame is not
    a 1x capture padded grey up to the video size."""
    one, two = spike[1][0], spike[2][0]
    reduced = np.asarray(Image.fromarray(two).reduce(2)).astype(np.int16)
    mae = float(np.abs(reduced - one).mean())
    # Low-pass (8x8 blocks): what the layout is, without glyph rasterisation (hinted 1x text
    # vs 2x text averaged down differ in every stem: ~15 per channel over dense 12 px text).
    blocks = lambda a: a.reshape(45, 8, 80, 8, 3).mean(axis=(1, 3))  # noqa: E731
    low = float(np.abs(blocks(reduced.astype(float)) - blocks(one.astype(float))).mean())
    quadrant = two[360:, 640:]
    print(f"spike geometry: full-frame MAE {mae:.2f}, 8x8 low-pass MAE {low:.2f}, "
          f"bottom-right std {quadrant.std():.1f}")
    assert quadrant.std() > 5  # not uniform padding grey
    assert low <= 6
    assert mae <= 24  # a padded 1x capture scores ~98


def test_scale_two_gain(spike):
    """Over the text, the 2x frame has >= 1.3x the Laplacian energy of the 1x frame upscaled
    2x bilinear (what the output would show otherwise)."""
    one, two = spike[1][0], spike[2][0]
    up = np.asarray(Image.fromarray(one).resize((1280, 720), Image.BILINEAR))
    rows, cols = slice(80, 600), slice(16, 1120)
    gain = _laplacian(_gray(two)[rows, cols]) / _laplacian(_gray(up)[rows, cols])
    print(f"spike gain: {gain:.2f}")
    assert gain >= 1.3


def test_scale_two_smoothness(spike):
    """Distinct frames during the 1 s glide: 2x should keep >= 90 % of 1x. Fewer is a finding
    to document (Playwright repeats frames: timing holds, motion stutters), not a failure."""
    one, two = spike[1][1], spike[2][1]
    print(f"spike smoothness: distinct frames during the glide 1x {one}, 2x {two} "
          f"({two / max(one, 1):.0%})")
    assert one >= 10 and two >= 10


def test_click_logs_a_focus_box_matching_the_element(tmp_path, base_url):
    page = tmp_path / "button.html"
    page.write_text("<!doctype html><body style='margin:0'>"
                    "<button id='b' style='position:absolute;left:100px;top:150px;width:200px;"
                    "height:40px;border:0;padding:0'>Go</button></body>")
    sc = make(tmp_path, base_url, {"home": {"start": page.as_uri(), "steps": [
        {"click": "#b", "zoom": 2},
        {"zoom": "out"},
    ]}})
    record_scene(sc, "home")
    tl = load_timeline(timeline_path(sc, "home"))
    (t, x, y, w, h), = tl.focus
    assert max(abs(x - 100), abs(y - 150), abs(w - 200), abs(h - 40)) <= 1, tl.focus
    (click_t, _, _), = tl.clicks
    assert tl.steps[0][1] <= t < click_t
    assert [i for i, _ in tl.steps] == [1, 2]


class _EchoLanguage(SimpleHTTPRequestHandler):
    def do_GET(self):
        body = f"<p id=al>{self.headers.get('Accept-Language', '')}</p>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_locale_reaches_the_page_and_the_server(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoLanguage)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        (tmp_path / "echo.py").write_text(
            "import os\n"
            "from pathlib import Path\n"
            "def step(page, ctx):\n"
            "    Path(__file__).with_name('seen.txt').write_text('|'.join([\n"
            "        page.evaluate('navigator.language'), page.inner_text('#al'),\n"
            "        ctx.lang, os.environ['ANNAI_LANG']]))\n")
        path = tmp_path / "s.yaml"
        path.write_text(yaml.safe_dump({
            "base_url": f"http://127.0.0.1:{server.server_address[1]}",
            "viewport": "640x360", "languages": ["en-us", "es-us"],
            "scenes": {"a": {"start": "/", "steps": [{"run": "echo.py"}]}}}))
        seen = tmp_path / "seen.txt"
        for tag, slug in (("es-US", "es-us"), ("en-US", "en-us")):
            sc = load_scenario(path, lang=tag)
            record_scene(sc, "a")
            fields = seen.read_text().split("|")
            assert len(fields) == 4, fields
            assert fields[1].startswith(tag), fields
            assert [fields[0], fields[2], fields[3]] == [tag] * 3
            assert clip_path(sc, "a") == tmp_path / ".build" / "s" / slug / "clips" / "a.webm"
            assert clip_path(sc, "a").is_file()
            seen.unlink()
    finally:
        server.shutdown()


# --- devices: phone and tablet scenes film with touch emulation ---------------------------

TOUCH_CHECK = """
def step(page, ctx):
    state = page.evaluate('''() => ({
        touch: navigator.maxTouchPoints,
        ua: navigator.userAgent,
        width: innerWidth,
        height: innerHeight,
        screen: screen.height,
        touched: document.body.dataset.touched || null,
        clicked: document.body.dataset.clicked || null,
        name: document.getElementById('name').value,
    })''')
    assert ctx.touch and ctx.device == DEVICE, (ctx.device, ctx.touch)
    assert state['touch'] > 0, state
    assert ('Mobile' in state['ua']) == MOBILE and 'Android' in state['ua'], state
    assert state['width'] == WIDTH, state
    assert state['height'] == HEIGHT and state['screen'] == SCREEN, state
    if TAPPED:
        assert state['touched'] == '1' and state['clicked'] == '1', state
        assert state['name'] == 'Ann', state
"""


def touch_check(device, mobile, width, tapped=True, height=772, screen=844):
    """The page sees the screen less its status and address bars; ``screen`` the screen."""
    return (f"DEVICE = {device!r}\nMOBILE = {mobile!r}\nWIDTH = {width!r}\nTAPPED = {tapped!r}\n"
            f"HEIGHT = {height!r}\nSCREEN = {screen!r}\n{TOUCH_CHECK}")


def test_phone_scene_records_with_touch_emulation(tmp_path, base_url):
    from moviepy import VideoFileClip
    (tmp_path / "check.py").write_text(touch_check("phone", True, 390))
    sc = make(tmp_path, base_url, {"p": {"device": "phone", "start": "/touch.html", "steps": [
        {"click": "#b"}, {"fill": {"css": "#name", "value": "Ann"}}, {"run": "check.py"}]}})
    record_scene(sc, "p")
    tl = load_timeline(timeline_path(sc, "p"))
    assert tl.device == "phone" and tl.viewport == (390, 772) and tl.scale == 1
    assert tl.cursor == [] and len(tl.clicks) == 2
    assert json.loads(timeline_path(sc, "p").read_text())["device"] == "phone"
    clip = VideoFileClip(str(clip_path(sc, "p")), audio=False)
    try:
        assert list(clip.size) == [390, 772]
    finally:
        clip.close()


def test_phone_scene_at_scale_two(tmp_path, base_url):
    """is_mobile with --force-device-scale-factor and a 2x record_video_size (F4)."""
    from moviepy import VideoFileClip
    (tmp_path / "check.py").write_text(touch_check("phone", True, 390))
    sc = make(tmp_path, base_url, {"p": {"device": "phone", "start": "/touch.html", "steps": [
        {"click": "#b"}, {"fill": {"css": "#name", "value": "Ann"}}, {"run": "check.py"},
        {"screenshot": "shot"}]}}, output={"scale": 2})
    record_scene(sc, "p")
    tl = load_timeline(timeline_path(sc, "p"))
    assert tl.scale == 2 and tl.viewport == (390, 772) and tl.device == "phone"
    clip = VideoFileClip(str(clip_path(sc, "p")), audio=False)
    try:
        assert list(clip.size) == [780, 1544]
        frame = clip.get_frame(tl.end - 0.1)
    finally:
        clip.close()
    # the page fills the frame: no grey padding at the right or bottom edge
    assert frame[:, -4:].mean() > 200 and frame[-4:, :].mean() > 200
    with Image.open(clip_dir(sc) / "p-shot.png") as shot:
        assert shot.size == (780, 1544)


def test_tablet_user_agent_has_no_mobile_token(tmp_path, base_url):
    (tmp_path / "check.py").write_text(touch_check("tablet", False, 820, tapped=False,
                                                   height=1112, screen=1180))
    sc = make(tmp_path, base_url, {"t": {"device": "tablet", "start": "/touch.html", "steps": [
        {"run": "check.py"}]}})
    record_scene(sc, "t")
    tl = load_timeline(timeline_path(sc, "t"))
    assert tl.device == "tablet" and tl.viewport == (820, 1112)


def test_desktop_timeline_file_has_no_device(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"d": {"start": "/touch.html", "steps": [{"click": "#b"}]}})
    record_scene(sc, "d")
    data = json.loads(timeline_path(sc, "d").read_text())
    assert "device" not in data and data["cursor"] and data["viewport"] == [640, 360]


@pytest.mark.parametrize("sel, want", [
    ("#px", 8.0),        # px as is
    ("#pct", 10.0),      # 25% of the short side (40)
    ("#ellipse", 12.0),  # elliptical: the first value of the larger corner
    ("#clamp", 20.0),    # clamped to half the short side
    ("#mixed", 14.0),    # the largest of the four corners
    ("#square", 0.0),
])
def test_highlight_logs_the_element_corner_radius(tmp_path, base_url, sel, want):
    sc = make(tmp_path, base_url, {"x": {"start": "/radius.html", "steps": [
        {"highlight": sel}, {"hold": "0.3s"},
    ]}})
    record_scene(sc, "x")
    tl = load_timeline(timeline_path(sc, "x"))
    assert tl.highlights[0].radius == pytest.approx(want, abs=0.01)


def test_int_nth_waits_for_a_late_filling_list(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"late": {"start": "/late.html", "steps": [
        {"wait_for": {"css": "li", "nth": 3}},
        {"hover": {"css": "li", "nth": -1}},
    ]}})
    record_scene(sc, "late")


def test_int_nth_out_of_range_names_nth_and_count(tmp_path, base_url, monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 1500)
    sc = make(tmp_path, base_url, {"late": {"start": "/late.html", "steps": [
        {"hover": {"css": "li", "nth": 9}},
    ]}})
    with pytest.raises(RecordError, match=r"nth: 9 but only 4 elements match css 'li'"):
        record_scene(sc, "late")

"""End-to-end: record a page with a top-layer dialog, build it, check the overlay is on top."""

import functools
import os
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
import yaml
from PIL import Image

from annai import recorder
from annai.builder import build
from annai.cache import timeline_path
from annai.models import load_scenario
from annai.recorder import record_scene
from annai.render import caption_position, render_dir
from annai.sprites import CURSOR_HOTSPOT, cursor_sprite
from annai.timeline import load_timeline

pytestmark = pytest.mark.browser
SITE = Path(__file__).parent / "fixtures" / "site"
VIEWPORT = (640, 360)


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(SITE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def decode_frame(path, t):
    w, h = VIEWPORT
    proc = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True)
    return np.frombuffer(proc.stdout, np.uint8).reshape(h, w, 3)


def test_caption_and_cursor_draw_over_top_layer_dialog(tmp_path, base_url, monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    (tmp_path / "sites").mkdir()
    (tmp_path / "sites" / "demo.yaml").write_text(f"base_url: {base_url}\n")
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "viewport": "640x360", "scenes": {"over": {
        "start": "/dialog.html", "hold": "1s",
        "steps": [{"click": "#ok", "caption": "Over the dialog"}],
    }}}))
    sc = load_scenario(path)
    record_scene(sc, "over")
    out = build(sc)

    tl = load_timeline(timeline_path(sc, "over"))
    t = (tl.end - tl.start) - 0.8  # inside the final hold, before the fade-out
    frame = decode_frame(out, t)

    # Caption: box background (rgba(20,16,24,.86) over the white dialog page) bottom-centre.
    shadow = 24
    pngs = sorted(render_dir(sc).glob("*.png"))
    assert len(pngs) == 1
    with Image.open(pngs[0]) as png:
        cw, ch = png.size
    x, y = caption_position((cw, ch), VIEWPORT)
    px = frame[y + ch // 2, x + shadow + 6]  # left padding of the box, clear of the text
    assert all(int(c) < 90 for c in px), px

    # Cursor: a white pixel of the sprite sits at the hotspot offset from the last pointer sample.
    cx, cy = tl.cursor[-1][1:]
    sprite = cursor_sprite()
    hx, hy = CURSOR_HOTSPOT
    whites = [(sx, sy) for sy in range(sprite.shape[0]) for sx in range(sprite.shape[1])
              if tuple(sprite[sy, sx]) == (255, 255, 255, 255)]
    assert whites
    sx, sy = min(whites, key=lambda p: (p[1] - 10) ** 2 + (p[0] - 5) ** 2)
    vx, vy = round(cx) - hx + sx, round(cy) - hy + sy
    assert all(int(c) > 225 for c in frame[vy, vx]), (frame[vy, vx], (vx, vy))


def test_cards_and_html_stills_render_at_build(tmp_path, base_url):
    (tmp_path / "sites").mkdir()
    (tmp_path / "sites" / "demo.yaml").write_text(
        f"base_url: {base_url}\nstyle:\n  accent: '#e11d48'\n")
    (tmp_path / "still.html").write_text(
        "<body style='margin:0;background:#00ff00'><h1 style='color:#0000ff'>Hello</h1></body>")
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({
        "site": "demo", "viewport": "640x360", "intro": {"card": "Welcome"},
        "scenes": {"page": {"still": "still.html", "hold": "1s"}}}))
    sc = load_scenario(path)
    out = build(sc)  # nothing recorded: no clips needed
    assert not (tmp_path / "clips" / "s" / "_intro.webm").exists()

    def close(a, b, tol=40):
        return all(abs(int(x) - y) <= tol for x, y in zip(a, b))

    # Intro (3 s): the accent shows in the card's rule, away from the fades.
    intro = decode_frame(out, 1.5).reshape(-1, 3)
    assert any(close(px, (0xE1, 0x1D, 0x48), 25) for px in intro[::7]), "accent colour missing from the intro"
    # HTML still starts at 3 s and lasts 1 s: its green background fills the frame mid-hold.
    still = decode_frame(out, 3.5)
    assert close(still[300, 600], (0, 255, 0), 40), still[300, 600]


def _card_png(tmp_path, intro, name):
    """Load a scenario whose intro is ``intro``, render it as the build does, return RGB array."""
    from annai.browser import executable
    from annai.render import RenderJob, card_look, render_all, render_card

    (tmp_path / "sites").mkdir(exist_ok=True)
    (tmp_path / "sites" / "demo.yaml").write_text("base_url: http://x\n")
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump({
        "site": "demo", "viewport": "640x360", "intro": intro,
        "scenes": {"s": {"steps": [{"go": "/"}]}}}))
    sc = load_scenario(path)
    if sc.intro.html is not None:
        job = RenderJob(html=None, file=sc.intro.html, viewport=sc.viewport, element=None, transparent=False)
    else:
        job = RenderJob(html=render_card(sc.intro, card_look(sc, sc.intro), sc.viewport), file=None,
                        viewport=sc.viewport, element=None, transparent=False)
    png = render_all([job], render_dir(sc), executable(sc.site))[job]
    out = Path(os.environ.get("ANNAI_CARD_SAMPLES", tmp_path)) / f"{name}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out != png:
        out.write_bytes(png.read_bytes())
    with Image.open(png) as img:
        assert img.size == VIEWPORT
        assert img.mode in ("RGB", "RGBA")
        rgba = np.asarray(img.convert("RGBA"))
    assert (rgba[..., 3] == 255).all()  # opaque
    return rgba[..., :3].astype(int)


def test_styled_cards_render(tmp_path):
    w, h = 64, 48
    grad = np.zeros((h, w, 3), np.uint8)
    grad[..., 0] = np.linspace(0, 255, w)[None, :]
    grad[..., 2] = np.linspace(255, 0, h)[:, None]
    Image.fromarray(grad).save(tmp_path / "bg.png")
    (tmp_path / "page.html").write_text("<body style='margin:0;background:#00ff00'></body>")

    (tmp_path / "logo.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg' width='40' height='40'>"
        "<circle cx='20' cy='20' r='18' fill='#facc15'/></svg>")

    # 1. Image background, custom accent and a logo: the image covers the card, the title is white.
    a = _card_png(tmp_path, {"card": "Hello", "subtitle": "Styled card", "accent": "#e11d48",
                             "background": "bg.png", "logo": "logo.svg"}, "image")
    assert a.reshape(-1, 3).var(axis=0).sum() > 100  # the gradient, not a flat colour
    assert not all(abs(a[2, 2] - (0xE1, 0x1D, 0x48)) <= 3)
    assert a[2, 2, 2] > a[-3, 2, 2] and a[2, -3, 0] > a[2, 2, 0]  # blue top, red right as in bg.png
    yellow = (a[..., 0] > 200) & (a[..., 1] > 170) & (a[..., 2] < 80)
    assert yellow.any(), "logo missing"
    centre = a[150:210, 240:400].reshape(-1, 3)
    assert (centre.min(axis=1) > 225).any(), "no near-white title text at the centre"

    # 2. Colour background: the accent colour fills the corner.
    b = _card_png(tmp_path, {"card": "Hello", "background": "#e11d48"}, "colour")
    assert all(abs(b[2, 2] - (0xE1, 0x1D, 0x48)) <= 3), b[2, 2]

    # 3. html: card shows the page as is.
    c = _card_png(tmp_path, {"html": "page.html"}, "html")
    assert all(abs(c[180, 320] - (0, 255, 0)) <= 3), c[180, 320]


def test_vertical_output_letterboxes_the_page(tmp_path, base_url, monkeypatch):
    """Two recorded scenes into ``output: {size: 720p, aspect: "9:16"}``: a 720x1280 mp4 with
    the 640x360 page contained (720x404), centred, black above and below, the caption on the
    bottom bar."""
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    (tmp_path / "sites").mkdir()
    (tmp_path / "sites" / "demo.yaml").write_text(f"base_url: {base_url}\n")
    path = tmp_path / "v.yaml"
    path.write_text(yaml.safe_dump({
        "site": "demo", "viewport": "640x360", "output": {"size": "720p", "aspect": "9:16"},
        "scenes": {
            "home": {"start": "/index.html", "hold": "1s",
                     "steps": [{"click": ".button", "caption": "Press the button"}]},
            "form": {"start": "/form.html", "hold": "1s", "steps": [{"hold": "1s"}]},
        }}, sort_keys=False))
    sc = load_scenario(path)
    for name in ("home", "form"):
        record_scene(sc, name)
    with pytest.warns(UserWarning, match=r"output 720x1280 upscales the 640x360 recording; "
                                         r"set output\.scale: 2"):
        out = build(sc)

    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(out)],
                          capture_output=True, text=True).stderr
    assert "720x1280" in info
    tl = load_timeline(timeline_path(sc, "home"))
    t = (tl.end - tl.start) - 0.8  # the first scene's final hold, before its fade-out
    proc = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(out),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True)
    frame = np.frombuffer(proc.stdout, np.uint8).reshape(1280, 720, 3)
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path)) / "vertical.png"
    keep.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame).save(keep)

    top, bottom = (1280 - 404) // 2, (1280 - 404) // 2 + 404  # 438 and 842
    assert frame[: top - 4].max() < 24  # black above the page
    assert frame[bottom + 4: bottom + 150].max() < 24  # black below it, above the caption
    page = frame[top + 4: bottom - 4]
    assert np.median(page) > 200  # the white page, centred and full width
    assert frame[640, 4].min() > 200 and frame[640, 715].min() > 200
    caption = frame[bottom + 150:]
    assert (caption.max(axis=2) > 200).any() and (caption.reshape(-1, 3) < 60).all(axis=1).any()


def test_framed_scene_puts_the_page_in_a_window(tmp_path, base_url, monkeypatch):
    """A recorded scene with ``style.frame.window: browser``: mid-scene the white page fills
    ``geo.content`` and the dark default background surrounds the window."""
    from annai.settings import effective_settings
    from annai.stage import layout

    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    (tmp_path / "sites").mkdir()
    (tmp_path / "sites" / "demo.yaml").write_text(f"base_url: {base_url}\n")
    path = tmp_path / "f.yaml"
    path.write_text(yaml.safe_dump({
        "site": "demo", "viewport": "640x360",
        "style": {"frame": {"window": "browser", "title": "Fixture", "theme": "dark"}},
        "scenes": {"home": {"start": "/index.html", "hold": "1s", "steps": [{"hold": "1s"}]},
                   "shot": {"still": "shot.png", "hold": "1s"}},
    }, sort_keys=False))
    Image.new("RGB", (640, 360), (0, 200, 0)).save(tmp_path / "shot.png")
    sc = load_scenario(path)
    record_scene(sc, "home")
    out = build(sc)
    geo = layout(effective_settings(sc), sc.viewport, 1)
    tl = load_timeline(timeline_path(sc, "home"))
    frame = decode_frame(out, (tl.end - tl.start) / 2)
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path)) / "framed.png"
    keep.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame).save(keep)
    x, y, w, h = geo.content
    wx, wy, ww, wh = geo.window
    assert np.median(frame[y + 30:y + h - 10, x + 10:x + w - 10]) > 200  # the white page
    assert abs(frame[4, 4].astype(int) - (0x1E, 0x29, 0x3B)).max() <= 12  # the background
    assert abs(frame[wy + wh // 2, 4].astype(int) - (0x1E, 0x29, 0x3B)).max() <= 12
    assert frame[wy + 3:wy + geo.bar - 3, wx + ww - 12].mean() < 70  # the dark title bar
    # one frame PNG per URL text: the page's URL and the still's file name
    assert len(list((tmp_path / "clips" / "f" / "render").glob("*.png"))) == 2
    still = decode_frame(out, (tl.end - tl.start) + 0.5)  # the still, mid-hold
    assert abs(still[y + h // 2, x + w // 2].astype(int) - (0, 200, 0)).max() <= 12
    assert abs(still[4, 4].astype(int) - (0x1E, 0x29, 0x3B)).max() <= 12

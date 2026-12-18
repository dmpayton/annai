"""End-to-end: record a page with a top-layer dialog, build it, check the overlay is on top."""

import base64
import functools
import json
import os
import subprocess
import sys
import threading
import time
from io import BytesIO
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
import yaml
from PIL import Image

from typer.testing import CliRunner

from annai import cli, recorder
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
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"base_url": base_url, "viewport": "640x360", "scenes": {"over": {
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
    (tmp_path / "still.html").write_text(
        "<body style='margin:0;background:#00ff00'><h1 style='color:#0000ff'>Hello</h1></body>")
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": base_url, "style": {"accent": "#e11d48"},
        "viewport": "640x360", "intro": {"card": "Welcome"},
        "scenes": {"page": {"still": "still.html", "hold": "1s"}}}))
    sc = load_scenario(path)
    out = build(sc)  # nothing recorded: no clips needed
    assert not (tmp_path / ".build" / "s" / "clips" / "_intro.webm").exists()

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

    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://x", "viewport": "640x360", "intro": intro,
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
    path = tmp_path / "v.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": base_url, "viewport": "640x360", "output": {"size": "720p", "aspect": "9:16"},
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
    path = tmp_path / "f.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": base_url, "viewport": "640x360",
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
    assert abs(frame[4, 4].astype(int) - (0x64, 0x74, 0x8B)).max() <= 12  # the background
    assert abs(frame[wy + wh // 2, 4].astype(int) - (0x64, 0x74, 0x8B)).max() <= 12
    assert frame[wy + 3:wy + geo.bar - 3, wx + ww - 12].mean() < 70  # the dark title bar
    # one frame PNG per URL text: the page's URL and the still's file name
    assert len(list((tmp_path / ".build" / "f" / "clips" / "render").glob("*.png"))) == 2
    still = decode_frame(out, (tl.end - tl.start) + 0.5)  # the still, mid-hold
    assert abs(still[y + h // 2, x + w // 2].astype(int) - (0, 200, 0)).max() <= 12
    assert abs(still[4, 4].astype(int) - (0x64, 0x74, 0x8B)).max() <= 12


def test_captioned_framed_still_stays_clear_of_the_caption(tmp_path):
    """A captioned still in a browser window: the window ends above the caption band, with the
    background showing between the window's bottom edge and the caption box."""
    from annai.render import CAPTION_SHADOW
    from annai.settings import effective_settings
    from annai.stage import layout

    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "640x360",
        "style": {"frame": {"window": "browser", "theme": "dark"}},
        "scenes": {"shot": {"still": "shot.png", "hold": "1s", "caption": "Clear of the frame"}},
    }, sort_keys=False))
    Image.new("RGB", (640, 360), (0, 200, 0)).save(tmp_path / "shot.png")
    sc = load_scenario(path)
    out = build(sc)
    look = effective_settings(sc, "shot")
    geo = layout(look, sc.viewport, 1, captioned=True)
    assert geo.window != layout(look, sc.viewport, 1).window  # the band moved the window
    frame = decode_frame(out, 0.5)
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path)) / "caption-band.png"
    keep.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame).save(keep)
    x, y, w, h = geo.content
    wx, wy, ww, wh = geo.window
    cx = wx + ww // 2
    assert abs(frame[y + h - 6, cx].astype(int) - (0, 200, 0)).max() <= 12  # the page's foot
    # the caption box: dark rows near the bottom, under the window's centre
    pngs = [p for p in render_dir(sc).glob("*.png")
            if Image.open(p).mode == "RGBA"]
    assert len(pngs) == 1
    cw, ch = Image.open(pngs[0]).size
    _, top = caption_position((cw, ch), geo.canvas, margin=look.caption.margin, u=geo.u)
    box_top = top + CAPTION_SHADOW
    assert frame[box_top + 4, cx].max() < 70  # inside the caption box
    assert wy + wh < box_top  # the window ends above the box
    # between them: the slate background (darkened by the window's shadow), neither the
    # green page nor the near-black caption box
    gap = frame[wy + wh + 3:box_top - 3, cx].astype(int)
    assert len(gap) >= 10
    assert (gap[:, 2] > 80).all() and (gap[:, 2] > gap[:, 1]).all()


def test_wrapped_caption_gets_a_taller_band_clear_of_the_frame(tmp_path):
    """A caption that wraps to several lines on a portrait canvas: the band is measured from
    the rendered caption, so the window ends above the box; a one-line caption keeps the
    old band."""
    from annai.render import CAPTION_SHADOW
    from annai.settings import effective_settings
    from annai.stage import caption_line_box, layout

    path = tmp_path / "w.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "640x360",
        "output": {"size": "1080p", "aspect": "9:16"},
        "style": {"frame": {"window": "browser", "theme": "dark"}, "caption": {"size": 44}},
        "scenes": {
            "long": {"still": "shot.png", "hold": "1s",
                     "caption": "Right there on the board, wrapped over a good few lines of text"},
            "short": {"still": "shot.png", "hold": "1s", "caption": "Short"}},
    }, sort_keys=False))
    Image.new("RGB", (640, 360), (0, 200, 0)).save(tmp_path / "shot.png")
    sc = load_scenario(path)
    out = build(sc)
    look = effective_settings(sc, "long")
    one = layout(look, sc.viewport, 1, captioned=True)
    boxes = {}
    for p in render_dir(sc).glob("*.png"):
        with Image.open(p) as img:
            if img.mode == "RGBA":
                boxes[p] = img.height
    tall = max(boxes.values()) / one.u - 2 * CAPTION_SHADOW
    assert tall > caption_line_box(look.caption) + 1
    geo = layout(look, sc.viewport, 1, captioned=True, caption_height=tall)
    assert geo.window[1] + geo.window[3] < one.window[1] + one.window[3]
    frame = decode_at(out, 0.5, geo.canvas)
    wx, wy, ww, wh = geo.window
    cx = wx + ww // 2
    from annai.render import caption_position
    _, top = caption_position((geo.canvas[0], round((tall + 2 * CAPTION_SHADOW) * geo.u)),
                              geo.canvas, margin=look.caption.margin, u=geo.u)
    box_top = top + round(CAPTION_SHADOW * geo.u)
    assert wy + wh < box_top
    assert frame[box_top + 6, cx].max() < 70  # inside the caption box, not the window
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path)) / "caption-band-wrapped.png"
    keep.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame).save(keep)


def _banded_build(tmp_path, monkeypatch, template_css, captions, size=31):
    """Build still scenes in a browser window on a portrait canvas with the built-in caption
    page's box CSS swapped for ``template_css``; returns {scene: caption_height the build
    passed to scene_geometry} and the geometry of each scene it laid out last."""
    import annai.builder as builder
    from annai.render import CAPTION_SHADOW  # noqa: F401
    page = (Path(builder.__file__).parent / "assets" / "caption.html").read_text()
    start = page.index("#box {")
    page = page[:start] + "#box {" + template_css + "}\n</style>" + page[page.index("</style>") + 8:]
    (tmp_path / "cap.html").write_text(page)
    seen: dict[str, float | None] = {}
    geos = {}
    real = builder.scene_geometry

    def spy(sc, name, look, video_geo, header=None, caption_height=None):
        geo = real(sc, name, look, video_geo, header, caption_height)
        seen[name], geos[name] = caption_height, geo
        return geo

    monkeypatch.setattr(builder, "scene_geometry", spy)
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "640x360",
        "output": {"size": "1080p", "aspect": "9:16"},
        "style": {"frame": {"window": "browser", "theme": "dark"}, "caption_template": "cap.html",
                  "caption": {"size": size}},
        "scenes": {name: {"still": "shot.png", "hold": "1s", "caption": text}
                   for name, text in captions.items()},
    }, sort_keys=False))
    Image.new("RGB", (640, 360), (0, 200, 0)).save(tmp_path / "shot.png")
    sc = load_scenario(path)
    out = builder.build(sc)
    return sc, out, seen, geos


def _assert_band_clears_box(sc, out, geo, height, look_margin):
    from annai.render import CAPTION_SHADOW
    frame = decode_at(out, 0.5, geo.canvas)
    _, top = caption_position((geo.canvas[0], round((height + 2 * CAPTION_SHADOW) * geo.u)),
                              geo.canvas, margin=look_margin, u=geo.u)
    box_top = top + round(CAPTION_SHADOW * geo.u)
    wx, wy, ww, wh = geo.window
    assert wy + wh < box_top


def test_compact_custom_template_two_lines_still_gets_the_measured_band(tmp_path, monkeypatch):
    """A 2-line caption in a template with tight padding and line height (an 88 px box at
    size 40: under 1.5 built-in lines, so the old line-count gate missed it) is taller than the one-line box, so the band is measured: the window no longer
    runs under the caption. Built-in one-line captions keep the old band."""
    sc, out, seen, geos = _banded_build(
        tmp_path, monkeypatch,
        "box-sizing: border-box; max-width: min(1500px, 90vw); padding: 4px 30px; "
        "border-radius: 14px; background: rgba(20,16,24,.86); color: #fff; font-weight: 600; "
        "font-size: 40px; line-height: 1.0; text-align: center;",
        {"two": "Right there today", "one": "Hi"}, size=40)
    assert seen["two"] is not None and 80 < seen["two"] < 100  # two lines at 40 px, 1.0
    assert seen["one"] is None  # 4 + 40 + 4 is below the built-in one-line box (74)
    _assert_band_clears_box(sc, out, geos["two"], seen["two"], 22)


def test_padded_one_line_template_gets_a_band_that_fits_its_real_box(tmp_path, monkeypatch):
    """A one-line caption in a template with large padding (taller than the built-in
    one-line box) gets the band of its real box, no more: it is laid out clear of the box
    rather than under it. The chosen rule is that the band always fits the measured box."""
    sc, out, seen, geos = _banded_build(
        tmp_path, monkeypatch,
        "box-sizing: border-box; padding: 40px 30px; border-radius: 14px; "
        "background: rgba(20,16,24,.86); color: #fff; font-weight: 600; font-size: 31px; "
        "line-height: 1.25; text-align: center;",
        {"one": "Hi"})
    assert seen["one"] is not None and 115 < seen["one"] < 125  # 80 + 38.75
    _assert_band_clears_box(sc, out, geos["one"], seen["one"], 22)


def decode_at(path, t, size):
    w, h = size
    proc = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True)
    return np.frombuffer(proc.stdout, np.uint8).reshape(h, w, 3)


def test_auto_zoom_on_a_click_at_scale_two(tmp_path, base_url, monkeypatch):
    """``zoom: {auto: true}`` with ``output: {scale: 2}``: the canvas is the 1280x720
    recording, so the scene is staged for its camera alone. Before the click the whole page
    shows; during it the camera is zoomed on the Go button (top right) with the cursor on it;
    after the linger the whole page shows again. The intro card goes through the stage too
    (every clip does once one scene has a camera)."""
    from annai.camera import rect_at
    from annai.compose import scaled
    from annai.settings import effective_settings
    from annai.stage import layout, map_point, scene_plan

    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    path = tmp_path / "z.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": base_url, "viewport": "640x360", "output": {"scale": 2},
        "style": {"zoom": {"auto": True}},
        "intro": {"card": "Zoom", "hold": 1},
        "scenes": {"zoom": {"start": "/text.html",
                            "steps": [{"hold": "1s"}, {"click": "#go"}, {"hold": "3s"}]}},
    }, sort_keys=False))
    sc = load_scenario(path)
    record_scene(sc, "zoom")
    out = build(sc)
    size = (1280, 720)
    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(out)],
                          capture_output=True, text=True).stderr
    assert "1280x720" in info

    tl = load_timeline(timeline_path(sc, "zoom"))
    assert tl.scale == 2 and tl.focus  # the button's box was logged
    look = effective_settings(sc, "zoom")
    geo = layout(look, sc.viewport, 2)
    assert geo.passthrough  # staged for the camera alone
    _, rects = scene_plan(tl, sc.scenes["zoom"], [], look, (0, 0, 255), geo)
    starts = dict(tl.steps)
    click_t = tl.clicks[0][0] - tl.start
    times = {"before": starts[1] - tl.start + 0.5,
             "during": max(click_t, starts[2] - tl.start + look.zoom.ease) + 0.15,
             "after": (tl.end - tl.start) - 0.6}
    assert times["after"] > starts[3] - tl.start + look.zoom.linger + look.zoom.ease
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    frames = {}
    card = decode_at(out, 0.5, size)  # the intro card, mid-hold
    assert card.std() > 5 and card.shape == (720, 1280, 3)
    for name, t in times.items():
        frames[name] = decode_at(out, 1.0 + t, size)  # after the 1 s intro
        Image.fromarray(frames[name]).save(keep / f"zoom-{name}.png")

    # The button's logged box, mapped through the camera: in every frame it holds the button
    # face (Chromium's #efefef, #e5e5e5 while hovered), and it is ~z^2 larger while zoomed.
    bx, by, bw, bh = scaled(tl).focus[0][1:]

    def button(name):
        rect = rect_at(rects, times[name])
        x0, y0 = map_point(rect, geo, bx, by)
        x1, y1 = map_point(rect, geo, bx + bw, by + bh)
        inner = frames[name][int(y0) + 4:int(y1) - 4, int(x0) + 4:int(x1) - 4].astype(int)
        face = (inner.min(axis=2) >= 220) & (inner.max(axis=2) <= 245) \
            & (np.ptp(inner, axis=2) <= 6)
        return (x1 - x0) * (y1 - y0), face.mean()

    for name in ("before", "after"):
        assert rect_at(rects, times[name])[2] == pytest.approx(1280)  # the whole page
    z = 1280 / rect_at(rects, times["during"])[2]
    assert z == pytest.approx(look.zoom.scale, rel=0.02)
    (area_b, face_b), (area_d, face_d), (area_a, face_a) = map(button, times)
    assert area_d == pytest.approx(z * z * area_b, rel=0.01) and area_a == pytest.approx(area_b)
    assert face_b > 0.5 and face_a > 0.5, (face_b, face_a)
    assert face_d > 0.3, face_d  # the zoomed cursor and the ripple cover part of it
    # the cursor on the button: its white fill near the click, mapped through the camera
    cx, cy = scaled(tl).clicks[0][1:]
    ox, oy = map_point(rect_at(rects, times["during"]), geo, cx, cy)
    win = frames["during"][int(oy):int(oy) + 60, int(ox):int(ox) + 40].astype(int)
    assert (win.min(axis=2) > 248).sum() > 50, (ox, oy)  # the arrow's white body
    rect = rect_at(rects, times["during"])
    (x0, y0), (x1, y1) = map_point(rect, geo, bx, by), map_point(rect, geo, bx + bw, by + bh)
    assert x0 < ox < x1 and y0 < oy < y1  # the hotspot is on the button


# ---- two languages from one scenario ----

FAKE_TTS = str(Path(__file__).parent / "fixtures" / "tts" / "fake_tts.py")


def _lang_scenario(tmp_path, base_url, *, es_caption="Escribe el nombre", es_click="#name",
                   en_click="#name"):
    tts = lambda v: [sys.executable, FAKE_TTS, "--out", "{out}", "--text", "{text}", "--voice", v]
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": base_url, "viewport": "640x360", "languages": ["en-us", "es-us"],
        "audio": {"voice": "captions", "tts": {"en-us": tts("en"), "es-us": tts("es")}},
        "scenes": {"form": {"start": "/form.html", "hold": "1s", "steps": [
            {"click": {"en-us": en_click, "es-us": es_click},
             "caption": {"en-us": "Type the name", "es-us": es_caption}}]}},
    }, allow_unicode=True, sort_keys=False))
    return path


def _calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _status(path, *args):
    """{lang: {scene: state}} parsed from `annai status`."""
    result = CliRunner().invoke(cli.app, ["status", str(path), *args])
    assert result.exit_code == 0, result.output
    blocks, lang = {}, None
    for line in result.output.splitlines():
        if line and not line.startswith(" "):
            lang = blocks.setdefault(line, {})
        elif line.strip():
            name, state = line.split()[:2]
            lang[name] = state
    return blocks


def test_two_languages_record_and_build_separately(tmp_path, base_url, monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    log = tmp_path / "tts.log"
    monkeypatch.setenv("FAKE_TTS_LOG", str(log))
    monkeypatch.delenv("FAKE_TTS_MODE", raising=False)
    path = _lang_scenario(tmp_path, base_url)
    runner = CliRunner()

    result = runner.invoke(cli.app, ["record", str(path)])
    assert result.exit_code == 0, result.output
    result = runner.invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 0, result.output

    assert (tmp_path / "out" / "s.en-us.mp4").is_file()
    assert (tmp_path / "out" / "s.es-us.mp4").is_file()
    assert not (tmp_path / "out" / "s.mp4").exists()
    spoken = [(c["text"], c["argv"][c["argv"].index("--voice") + 1]) for c in _calls(log)]
    assert ("Escribe el nombre", "es") in spoken and ("Type the name", "en") in spoken
    assert not any(v == "en" and t == "Escribe el nombre" for t, v in spoken)
    assert not any(v == "es" and t == "Type the name" for t, v in spoken)
    for lang in ("en-us", "es-us"):
        assert len(list((tmp_path / ".build" / "s" / lang / "voice").glob("*.wav"))) == 1

    # Editing only the Spanish caption makes only Spanish rebuild.
    before = len(_calls(log))
    _lang_scenario(tmp_path, base_url, es_caption="Escribe tu nombre")
    st = _status(path)
    assert set(st["en-us"].values()) == {"ok"}
    assert st["es-us"]["form"] == "rebuild"
    result = runner.invoke(cli.app, ["build", str(path), "--lang", "es-us"])
    assert result.exit_code == 0, result.output
    new = _calls(log)[before:]
    assert [c["text"] for c in new] == ["Escribe tu nombre"]
    assert (tmp_path / "out" / "s.en-us.mp4").is_file()  # the earlier language's film is kept

    # Editing only the Spanish click selector makes only the Spanish recording stale.
    _lang_scenario(tmp_path, base_url, es_caption="Escribe tu nombre", es_click="#colour")
    st = _status(path)
    assert st["es-us"]["form"] == "stale"
    assert "stale" not in st["en-us"].values()


def test_first_language_failing_stops_the_rest(tmp_path, base_url, monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 800)
    monkeypatch.delenv("FAKE_TTS_LOG", raising=False)
    path = _lang_scenario(tmp_path, base_url, en_click="#nope")
    result = CliRunner().invoke(cli.app, ["record", str(path)])
    assert result.exit_code == 1
    assert not (tmp_path / ".build" / "s" / "es-us").exists()

    # Build: only es-us is recorded, so en-us (first) fails and es-us is never built.
    path = _lang_scenario(tmp_path, base_url)
    result = CliRunner().invoke(cli.app, ["record", str(path), "--lang", "es-us"])
    assert result.exit_code == 0, result.output
    result = CliRunner().invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 1
    assert not (tmp_path / "out" / "s.es-us.mp4").exists()
    assert not (tmp_path / "out" / "s.en-us.mp4").exists()


def test_lang_in_reverse_order_still_runs_in_scenario_order(tmp_path, base_url, monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    monkeypatch.delenv("FAKE_TTS_LOG", raising=False)
    path = _lang_scenario(tmp_path, base_url)
    args = ["--lang", "es-us", "--lang", "en-us"]
    result = CliRunner().invoke(cli.app, ["record", str(path), *args])
    assert result.exit_code == 0, result.output
    assert result.output.index("en-us\n") < result.output.index("es-us\n")
    result = CliRunner().invoke(cli.app, ["build", str(path), *args])
    assert result.exit_code == 0, result.output
    assert result.output.index("s.en-us.mp4") < result.output.index("s.es-us.mp4")


def test_mixed_devices_build_end_to_end(tmp_path, base_url, monkeypatch):
    """One video of a desktop scene, a phone scene with a tap, a tablet scene, a phone
    image still and a phone email, at ``output.scale: 2`` into 720p: the desktop page fills
    the canvas; the touch scenes sit in their device bodies on the window background, the
    phone with the tap dot on the button; web scenes have a status bar and an address bar
    over the page, the email a status bar over its header strip; the image fills the phone's
    whole screen with no bars; one device frame per geometry."""
    from annai.compose import clip_duration
    from annai.cache import clip_path
    from annai.settings import effective_settings
    from annai.stage import layout, map_point

    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)
    path = tmp_path / "m.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": base_url, "viewport": "640x360", "output": {"size": "720p", "scale": 2},
        "style": {"frame": {"host": "taskboard.app"}},
        "scenes": {
            "desk": {"start": "/index.html", "hold": "1s", "steps": [{"hold": "1s"}]},
            "phone": {"device": "phone", "start": "/touch.html", "steps": [{"click": "#b"}]},
            "tab": {"device": "tablet", "start": "/index.html", "hold": "1s",
                    "steps": [{"hold": "1s"}]},
            "sms": {"device": "phone", "still": "sms.png", "hold": "1s"},
            "mail": {"device": "phone", "still": "mail.html", "hold": "1s",
                     "email": {"subject": "3 tasks are overdue", "from": "Taskboard <n@t.app>"}},
        }}, sort_keys=False))
    Image.new("RGB", (300, 640), (0, 200, 0)).save(tmp_path / "sms.png")
    (tmp_path / "mail.html").write_text("<body style='margin:0;background:#00c800'></body>")
    sc = load_scenario(path)
    for name in ("desk", "phone", "tab"):
        record_scene(sc, name)
    out = build(sc)
    size = (1280, 720)
    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(out)],
                          capture_output=True, text=True).stderr
    assert "1280x720" in info

    video = layout(effective_settings(sc), sc.viewport, 2)
    geos = {n: _geometry(sc, n, video) for n in sc.scenes}
    lengths = {}
    for name in ("desk", "phone", "tab"):
        tl = load_timeline(timeline_path(sc, name))
        assert tl.scale == 2
        lengths[name] = min(tl.end, clip_duration(clip_path(sc, name))) - tl.start
    offsets = {"desk": 0.0, "phone": lengths["desk"], "tab": lengths["desk"] + lengths["phone"],
               "sms": lengths["desk"] + lengths["phone"] + lengths["tab"]}
    lengths["sms"] = lengths["mail"] = 1.0
    offsets["mail"] = offsets["sms"] + 1.0
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)

    def near(px, rgb, tol=12):
        return abs(px.astype(int) - rgb).max() <= tol

    background = (0x64, 0x74, 0x8B)
    frames = {}
    for name in ("desk", "tab", "sms", "mail"):
        frames[name] = decode_at(out, offsets[name] + lengths[name] / 2, size)
        Image.fromarray(frames[name]).save(keep / f"devices-{name}.png")

    # the phone at its tap: the click mapped from CSS px to the canvas through the screen
    phone = load_timeline(timeline_path(sc, "phone"))
    assert phone.device == "phone" and phone.viewport == (390, 772) and phone.clicks
    t, cx, cy = phone.clicks[0]
    frames["phone"] = decode_at(out, offsets["phone"] + (t - phone.start) + 0.04, size)
    Image.fromarray(frames["phone"]).save(keep / "devices-phone.png")

    # desktop: the page fills the canvas, no window
    desk = frames["desk"]
    assert video.passthrough and np.median(desk) > 200
    assert desk[4, 4].min() > 200 and desk[715, 1275].min() > 200

    # phone: white page in the screen, light body in the bezel, window background around it
    g = geos["phone"]
    x, y, w, h = g.content
    f = frames["phone"]
    assert g.device == "phone" and g.page == (780, 1544)  # the screen less 28 + 44
    assert f[y + h // 2, x + w // 2].min() > 240  # the white page
    bezel = x - g.window[0]
    assert near(f[y + h // 2, x - bezel // 2], (0xE4, 0xE5, 0xEA))  # the body
    assert near(f[4, 4], background)  # the canvas corner
    tx, ty = map_point((0, 0, *g.page), g, cx * 2, cy * 2)
    before = decode_at(out, offsets["phone"] + (t - phone.start) - 0.3, size)

    def bright(frame):  # near-white pixels around the click: the dot is whiter than the button
        box = frame[int(ty) - 8:int(ty) + 9, int(tx) - 8:int(tx) + 9].astype(int)
        return int((box.min(axis=2) > 248).sum())

    assert bright(f) > bright(before) + 20, (bright(f), bright(before), (tx, ty))
    assert g.content[0] < tx < g.content[0] + w and y < ty < y + h // 4  # on the button

    # tablet: wider than the phone, the page showing across it
    t_geo = geos["tab"]
    assert t_geo.device == "tablet" and t_geo.content[2] > g.content[2]
    tx0, ty0, tw, th = t_geo.content
    tab = frames["tab"]
    assert np.median(tab[ty0 + 10:ty0 + th - 10, tx0 + 10:tx0 + tw - 10]) > 200
    assert near(tab[4, 4], background)

    # the image still fills the phone screen
    s_geo = geos["sms"]
    sx, sy, sw, sh = s_geo.content
    assert s_geo.page == (sw, sh) and sw / sh == pytest.approx(300 / 640, abs=0.01)
    assert near(frames["sms"][sy + sh // 2, sx + sw // 2], (0, 200, 0))
    for px in (frames["sms"][sy + sh // 2, sx + 3], frames["sms"][sy + 3, sx + sw // 2]):
        assert near(px, (0, 200, 0))  # to the screen's edges (its corners are rounded)
    assert s_geo.bar == 0 and s_geo.strips == ()  # a raster still: no bars

    # the bars, where the geometry puts them: the status bar (light, dark ink at both
    # ends), then the address bar (the grey pill, the host's ink in its middle)
    def status_bar(frame, geo, name):
        x, y, w, _ = geo.content
        top, status = y - geo.bar, geo.strips[0][1]
        assert geo.strips[0][0] == "status", name
        bar = frame[top + 2:top + status - 2, x + 6:x + w - 6].astype(int)
        assert near(frame[top + status // 2, x + w // 2], (0xE9, 0xE9, 0xEE), 16), name
        # 9:41 at the left, the glyphs at the right: small on the 720p tablet, so ink is
        # anything well off the bar's colour
        ink = abs(bar - (0xE9, 0xE9, 0xEE)).max(axis=2) > 60
        assert ink[:, :w // 4].sum() >= 3 and ink[:, -w // 4:].sum() >= 3, name
        # ...and both ends sit past the rounded corner, as on a real phone
        cols = np.flatnonzero(ink.any(axis=0)) + 6
        assert cols.min() >= geo.radius - 1 and (w - 1 - cols.max()) >= geo.radius - 1, name
        return top + status

    for name, frame in (("phone", f), ("tab", tab)):
        geo = geos[name]
        x, y, w, _ = geo.content
        assert [k for k, _ in geo.strips] == ["status", "address"], name
        below = status_bar(frame, geo, name)
        address = geo.strips[1][1]
        assert below + address == y, name  # the page starts right under the address bar
        row = frame[below + address // 2].astype(int)
        assert abs(row[x + w // 4] - row[x + 2]).max() >= 8, name  # pill vs. bar colour
        text = frame[below + address // 4:below + 3 * address // 4, x + w // 3:x + 2 * w // 3]
        assert (abs(text.astype(int) - row[x + w // 4]).max(axis=2) > 60).sum() > 5, name  # host
        assert frame[y + 6, x + w // 2].min() > 200, name  # the white page under the bars
    m_geo = geos["mail"]
    mx, my, mw, mh = m_geo.content
    assert [k for k, _ in m_geo.strips] == ["status", "mail"]
    below = status_bar(frames["mail"], m_geo, "mail")
    assert below + m_geo.strips[1][1] == my
    assert not near(frames["mail"][below + 4, mx + mw // 2], (0, 200, 0))  # the header strip
    assert near(frames["mail"][my + mh // 2, mx + mw // 2], (0, 200, 0))  # the body
    # one device frame per geometry (phone, tablet, the image's phone); desktop draws none
    assert len(list(render_dir(sc).glob("*.png"))) >= 3


# --- email scenes: offline renders and the mail and device frames (Task 7) -----------------

class _Counting(SimpleHTTPRequestHandler):
    """Counts every request (and the server every connection): an offline render makes none."""

    def do_GET(self):
        self.server.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.end_headers()

    def log_message(self, *args):
        pass


class _CountingServer(ThreadingHTTPServer):
    def __init__(self, *args):
        super().__init__(*args)
        self.hits, self.connections = [], 0

    def get_request(self):
        request = super().get_request()
        self.connections += 1
        return request


@pytest.fixture
def server():
    srv = _CountingServer(("127.0.0.1", 0), _Counting)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    srv.url = f"http://127.0.0.1:{srv.server_address[1]}"
    yield srv
    srv.shutdown()


def _geometry(sc, name, video):
    from annai.builder import scene_geometry
    from annai.devices import is_email
    from annai.mail import email_view
    from annai.settings import effective_settings
    header = email_view(sc, name)[0] if is_email(sc.scenes[name]) else None
    return scene_geometry(sc, name, effective_settings(sc, name), video, header)


def executable_for_tests():
    return os.environ.get("ANNAI_CHROMIUM") or None


def pixel(png, x, y):
    with Image.open(png) as img:
        return img.convert("RGB").getpixel((x, y))


def _offline(tmp_path, html=None, file=None, viewport=(320, 240), blur=(), label=None):
    from annai.render import RenderJob, render_all
    job = RenderJob(html=html, file=file, viewport=viewport, element=None, transparent=False,
                    blur=blur, offline=True, label=label)
    return render_all([job], tmp_path / "cache", executable_for_tests())[job]


def test_offline_render_runs_nothing_and_fetches_nothing(tmp_path, server):
    url = server.url
    html = ("<body style='margin:0;background:#00c800'>"
            "<script>document.body.style.background='red'</script>"
            f"<img src='{url}/x.png'><link rel=stylesheet href='{url}/s.css'>"
            f"<link rel=preconnect href='{url}'><link rel=dns-prefetch href='{url}'>"
            f"<link rel=prefetch href='{url}/p'><iframe src='{url}/frame'></iframe>"
            f"<div style=\"background:url('{url}/bg.png')\">x</div>"
            "<img src=x onerror=\"document.body.style.background='red'\">"
            f"<meta http-equiv=refresh content='0;url={url}/away'></body>")
    png = _offline(tmp_path, html=html)
    time.sleep(0.3)  # a late request or connection would show by now
    assert pixel(png, 160, 120) == pytest.approx((0, 200, 0), abs=12)
    assert server.hits == [] and server.connections == 0


def test_offline_html_still_reads_files_in_its_own_folder_only(tmp_path):
    mail, secret = tmp_path / "mail", tmp_path / "secret"
    mail.mkdir()
    secret.mkdir()
    Image.new("RGB", (8, 8), (0, 200, 0)).save(mail / "ok.png")
    Image.new("RGB", (8, 8), (220, 0, 0)).save(secret / "red.png")
    (mail / "link.png").symlink_to(secret / "red.png")  # in the folder, but names a file outside
    box = "display:block;width:100px;height:100px;margin:0;border:0"
    page = mail / "m.html"
    page.write_text(
        f"<body style='margin:0;background:#fff;display:flex'>"
        f"<img style='{box}' src='ok.png'><img style='{box}' src='../secret/red.png'>"
        f"<img style='{box}' src='{(secret / 'red.png').as_uri()}'>"
        f"<img style='{box}' src='link.png'></body>")
    png = _offline(tmp_path, file=page, viewport=(400, 100))
    assert pixel(png, 50, 50) == pytest.approx((0, 200, 0), abs=12)
    for x in (150, 250, 350):  # broken images: never the red file
        r, g, b = pixel(png, x, 50)
        assert not (r > 150 and g < 60 and b < 60), (x, (r, g, b))


def test_offline_eml_body_reads_no_file(tmp_path):
    Image.new("RGB", (8, 8), (220, 0, 0)).save(tmp_path / "red.png")
    box = "display:block;width:100px;height:100px"
    png = _offline(tmp_path, viewport=(200, 100), html=(
        f"<body style='margin:0;background:#fff;display:flex'>"
        f"<img style='{box}' src='{(tmp_path / 'red.png').as_uri()}'>"
        f"<img style='{box}' src='red.png'></body>"))
    for x in (50, 150):
        r, g, b = pixel(png, x, 50)
        assert not (r > 150 and g < 60 and b < 60), (x, (r, g, b))


def _variance(path):
    with Image.open(path) as img:
        return np.asarray(img.convert("L"), dtype=float).var()


_SECRET = ("<body style='margin:0;background:#fff'><div class='s' style='font:700 40px monospace;"
           "padding:20px'>SECRET 12345</div>")
# Unclosed endings that turn whatever follows them into text or inert content: a style
# appended to the document would be swallowed. The blur must not depend on the document.
_TAILS = ("", "<!--", "<template>", "<textarea>", "<title>", "<xmp>", "<plaintext>",
          "<noembed>", "<script>",
          "<meta http-equiv='Content-Security-Policy' content=\"style-src 'none'\">")


@pytest.mark.parametrize("tail", _TAILS)
def test_offline_render_still_blurs(tmp_path, tail):
    """Blur applies to an email body (an HTML job) and an .html still (a file job) whatever
    the document ends with; a selector cannot close a style element and inject markup."""
    page = tmp_path / "p.html"
    page.write_text(_SECRET + tail)
    for kind, src in (("html", {"html": _SECRET + tail}), ("file", {"file": page})):
        plain, blurred = (_offline(tmp_path / f"{kind}{n}", blur=b, viewport=(400, 100), **src)
                          for n, b in (("a", ()), ("b", (".s", "</style><p>x"))))
        assert _variance(blurred) < _variance(plain) * 0.6, (kind, tail)


def test_offline_html_still_stays_on_its_page(tmp_path):
    """A meta refresh to a sibling page (JavaScript is not needed for it) does not replace
    the email: the top frame loads the still and nothing else."""
    (tmp_path / "other.html").write_text(
        "<body style='margin:0;background:#c80000'><div class=s>OTHER 12345</div></body>")
    page = tmp_path / "p.html"
    page.write_text("<meta http-equiv=refresh content='0;url=other.html'>"
                    "<body style='margin:0;background:#00c800'></body>")
    png = _offline(tmp_path, file=page, viewport=(200, 100))
    time.sleep(0.3)
    assert pixel(png, 100, 50) == pytest.approx((0, 200, 0), abs=12)


@pytest.mark.parametrize("embed", [
    "<iframe src='secret.txt' style='border:0;width:380px;height:80px'></iframe>",
    "<iframe src='other.html' style='border:0;width:380px;height:80px'></iframe>",
    "<object data='secret.txt' style='width:380px;height:80px'></object>",
    "<object data='other.html' type='text/html' style='width:380px;height:80px'></object>",
    "<iframe src='./' style='border:0;width:380px;height:80px'></iframe>",
    "<embed src='secret.txt' style='width:380px;height:80px'>",
])
def test_offline_html_still_shows_no_sibling_file(tmp_path, embed):
    """An .html still loads images, stylesheets and fonts from its folder, never a sibling
    file as a document (a frame, object or embed) or a directory listing."""
    (tmp_path / "secret.txt").write_text("TOKEN=" + "#" * 200)
    (tmp_path / "other.html").write_text(
        "<body style='margin:0;background:#000;color:#000'>OTHER</body>")
    page = tmp_path / "p.html"
    page.write_text(f"<body style='margin:0;background:#fff'>{embed}</body>")
    png = _offline(tmp_path / "c", file=page, viewport=(400, 100))
    with Image.open(png) as img:
        grey = np.asarray(img.convert("L"))
    assert grey.min() > 200, embed  # nothing drawn: the white page only


def test_offline_timeouts_name_the_scene(tmp_path, monkeypatch):
    """A render that does not finish in time is a RenderError naming the job (the scene),
    whether it stalls loading or taking the screenshot."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    from annai import render
    monkeypatch.setattr(render, "OFFLINE_TIMEOUT_MS", 500)
    monkeypatch.setattr(render, "_offline_route", lambda document: lambda route: None)  # silent
    with pytest.raises(render.RenderError, match=r"^scene m: the offline render did not "
                                                 r"finish within 0\.5 s$"):
        _offline(tmp_path / "a", html="<img src='http://127.0.0.1:9/x.png'>", label="scene m")
    monkeypatch.undo()

    def stall(page, job, target):
        raise PlaywrightTimeoutError("Timeout 15000ms exceeded.")

    monkeypatch.setattr(render, "_capture", stall)
    with pytest.raises(render.RenderError, match=r"^scene n: the offline render did not finish"):
        _offline(tmp_path / "b", html="<p>x</p>", label="scene n")
    page = tmp_path / "p.html"
    page.write_text("<p>x</p>")
    with pytest.raises(render.RenderError, match=r"^p\.html: the offline render did not"):
        _offline(tmp_path / "c", file=page)


@pytest.mark.parametrize("delay", ["0", "0.2", "0;url=p.html?x", "0.2;url=p.html#y"])
def test_offline_html_still_that_reloads_itself_stays_blurred(tmp_path, monkeypatch, delay):
    """A still that refreshes itself is not loaded again (the reload would drop the blur
    sheet): the top frame loads the still once. The screenshot waits until the refresh has
    long fired, so a reload would show; the render finishes, blurred."""
    from annai import render
    capture = render._capture

    def late(page, job, target):
        page.wait_for_timeout(600)
        capture(page, job, target)

    monkeypatch.setattr(render, "_capture", late)
    page = tmp_path / "p.html"
    page.write_text(f"<meta http-equiv=refresh content='{delay}'>" + _SECRET)
    plain = _offline(tmp_path / "a", file=page, viewport=(400, 100))
    blurred = _offline(tmp_path / "b", file=page, viewport=(400, 100), blur=(".s",),
                       label="scene r")
    assert _variance(blurred) < _variance(plain) * 0.6, delay


def test_offline_browser_errors_name_the_scene_and_cache_nothing(tmp_path, monkeypatch):
    """A Playwright or DevTools protocol error in an offline render is a RenderError naming
    the scene, and no PNG is written: the build fails closed."""
    from playwright.sync_api import Error as PlaywrightError

    from annai import render

    def broken(context, page, css):
        raise PlaywrightError("Protocol error (CSS.setStyleSheetText): No style sheet")

    monkeypatch.setattr(render, "_add_style", broken)
    with pytest.raises(render.RenderError, match=r"^scene q: the offline render failed: "
                                                 r".*No style sheet"):
        _offline(tmp_path, html=_SECRET, blur=(".s",), label="scene q")
    assert list((tmp_path / "cache").glob("*")) == []

    def bad_capture(page, job, target):
        raise PlaywrightError("Target page, context or browser has been closed")

    monkeypatch.undo()
    monkeypatch.setattr(render, "_capture", bad_capture)
    with pytest.raises(render.RenderError, match=r"^scene q: the offline render failed"):
        _offline(tmp_path, html=_SECRET, label="scene q")
    assert list((tmp_path / "cache").glob("*")) == []


def test_email_scenes_build_on_desktop_and_phone(tmp_path):
    """One video of a desktop email (an HTML still in the mail window), a phone email (the
    same still under the header strip) and a phone .eml with a cid: image: the body shows
    green in each, the mail window's title bar is the light theme's colour, and above the
    phone's body is the header strip."""
    from annai.settings import effective_settings
    from annai.stage import layout

    (tmp_path / "mail.html").write_text("<body style='margin:0;background:#00c800'></body>")
    buf = BytesIO()
    Image.new("RGB", (400, 800), (0, 200, 0)).save(buf, "PNG")
    logo = base64.b64encode(buf.getvalue()).decode()
    (tmp_path / "m.eml").write_bytes((
        'From: Taskboard <n@t.app>\r\nSubject: Overdue\r\nDate: Mon 8:02 AM\r\n'
        'MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary="b"\r\n\r\n'
        '--b\r\nContent-Type: text/html; charset=utf-8\r\n\r\n'
        '<body style="margin:0;background:#fff"><img src="cid:logo" '
        'style="display:block;width:100vw;height:100vh"></body>\r\n'
        '--b\r\nContent-Type: image/png\r\nContent-ID: <logo>\r\n'
        f'Content-Transfer-Encoding: base64\r\n\r\n{logo}\r\n--b--\r\n').encode())
    header = {"from": "Taskboard <noreply@taskboard.app>", "subject": "3 tasks are overdue",
              "date": "Mon 8:02 AM"}
    path = tmp_path / "e.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "640x360", "output": {"size": "720p"},
        "scenes": {
            "desk": {"still": "mail.html", "hold": "1s", "email": header},
            "phone": {"still": "mail.html", "hold": "1s", "device": "phone", "email": header},
            "eml": {"still": "m.eml", "hold": "1s", "device": "phone"},
        }}, sort_keys=False))
    sc = load_scenario(path)
    out = build(sc)
    size = (1280, 720)
    video = layout(effective_settings(sc), sc.viewport, 1)
    geos = {n: _geometry(sc, n, video) for n in sc.scenes}
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    frames = {}
    for i, name in enumerate(("desk", "phone", "eml")):
        frames[name] = decode_at(out, i + 0.5, size)
        Image.fromarray(frames[name]).save(keep / f"email-{name}.png")

    def near(px, rgb, tol=12):
        return abs(px.astype(int) - rgb).max() <= tol

    green = (0, 200, 0)
    # desktop: the mail window's title bar (light theme) above the header, the body green
    d = geos["desk"]
    assert d.device is None and d.window is not None and d.bar > 0
    wx, wy, ww, wh = d.window
    x, y, w, h = d.content
    f = frames["desk"]
    assert near(f[wy + 6, wx + ww // 4], (0xE9, 0xE9, 0xEE))  # the title bar, left of the subject
    assert near(f[y + h // 2, x + w // 2], green)
    assert not near(f[y - d.bar // 3, x + w // 2], green)  # the header block is not the body
    # phone: the strip above the body is not green, the body is
    for name in ("phone", "eml"):
        g = geos[name]
        x, y, w, h = g.content
        f = frames[name]
        assert g.device == "phone" and g.bar > 0
        assert near(f[y + h // 2, x + w // 2], green), name
        assert not near(f[y - g.bar // 2, x + w // 2], green), name


def test_sms_scene_builds_with_a_tinted_status_bar(tmp_path):
    """A phone SMS scene on a dark frame: the status bar is the darker accent, the app bar
    under it the accent."""
    from annai.cache import status
    from annai.settings import effective_settings
    from annai.stage import layout

    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "640x360", "output": {"size": "720p"},
        "style": {"frame": {"theme": "dark"}},
        "scenes": {"t": {"device": "phone", "hold": "1s", "sms": {
            "name": "Taskboard", "accent": "#0f9d76",
            "messages": [{"them": "Hi"}, {"me": "Hello"}]}}}}, sort_keys=False))
    sc = load_scenario(path)
    out = build(sc)
    g = _geometry(sc, "t", layout(effective_settings(sc), sc.viewport, 1))
    f = decode_at(out, 0.5, (1280, 720))
    x, y, w, h = g.content

    def near(px, rgb, tol=12):
        return abs(px.astype(int) - rgb).max() <= tol

    assert near(f[y - g.bar // 2, x + w // 2], (0x0D, 0x85, 0x64))  # the status bar
    assert near(f[y + 6, x + w // 2], (0x0F, 0x9D, 0x76))  # the app bar
    assert status(sc)["t"] == "ok"
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    Image.fromarray(f).save(keep / "sms-android.png")


def test_ios_sms_scene_keeps_a_light_status_bar(tmp_path):
    """A phone SMS scene with the iOS look on a dark frame: the status bar stays light; the
    outgoing bubble is the iOS blue."""
    from annai.settings import effective_settings
    from annai.stage import layout

    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "640x360", "output": {"size": "720p"},
        "style": {"frame": {"theme": "dark"}},
        "scenes": {"t": {"device": "phone", "hold": "1s", "sms": {
            "look": "ios", "name": "Taskboard",
            "messages": [{"them": "Hi"}, {"me": "Hello there, this is me"}]}}}}, sort_keys=False))
    sc = load_scenario(path)
    out = build(sc)
    g = _geometry(sc, "t", layout(effective_settings(sc), sc.viewport, 1))
    f = decode_at(out, 0.5, (1280, 720))
    x, y, w, h = g.content

    def near(px, rgb, tol=12):
        return abs(px.astype(int) - rgb).max() <= tol

    status = (0xE9, 0xE9, 0xEE)
    assert near(f[y - g.bar // 2, x + w // 2], status)  # the status bar
    assert near(f[y + 6, x + w // 4], status)  # the header under it (left of the avatar)
    # the outgoing bubble: right of centre, somewhere under the header, in the iOS blue
    region = f[y + h // 6: y + h // 2, x + w // 2: x + w - 4].reshape(-1, 3).astype(int)
    blue = (abs(region - (0x0A, 0x84, 0xFF)).max(axis=1) <= 16).sum()
    assert blue > 50  # not the status colour: the bubble's own
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    Image.fromarray(f).save(keep / "sms-ios.png")

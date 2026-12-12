"""End-to-end: record a page with a top-layer dialog, build it, check the overlay is on top."""

import functools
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

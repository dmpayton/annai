import os
from pathlib import Path

import pytest

from annai import render
from annai.models import Card, Style
from annai.render import RenderJob, caption_html, caption_position, render_all, render_card

VIEWPORT = (1280, 720)


# --- render_card (moved from test_overlay) ------------------------------------

def test_card_escapes_title():
    html = render_card(Card(card="<b>Hi</b> & bye"), Style(), VIEWPORT, None)
    assert "<b>Hi</b>" not in html
    assert "&lt;b&gt;Hi&lt;/b&gt; &amp; bye" in html


def test_card_has_accent_and_subtitle():
    html = render_card(Card(card="T", subtitle="Sub <i>x</i>"), Style(accent="#ff8800"), VIEWPORT, None)
    assert "#ff8800" in html
    assert "Sub &lt;i&gt;x&lt;/i&gt;" in html


def test_card_without_subtitle_or_logo():
    html = render_card(Card(card="T"), Style(), VIEWPORT, None)
    assert "<img" not in html
    assert 'class="subtitle"' not in html
    assert html.lstrip().lower().startswith("<!doctype html>")


def test_card_with_logo_and_viewport():
    uri = "data:image/png;base64,AAAA"
    html = render_card(Card(card="T"), Style(), (1920, 1080), uri)
    assert f'<img class="logo" src="{uri}"' in html
    assert "1920px" in html and "1080px" in html


def test_card_logo_uri_is_attribute_escaped():
    html = render_card(Card(card="T"), Style(), VIEWPORT, 'file:///x"onerror="y.png')
    assert '"onerror="' not in html


def test_card_rejects_css_injection_in_accent():
    html = render_card(Card(card="T"), Style(accent="red;}</style><script>x()</script>"), VIEWPORT, None)
    assert "<script>" not in html


def test_card_font_from_style():
    html = render_card(Card(card="T"), Style(caption_font="Inter"), VIEWPORT, None)
    assert "Inter" in html


# --- caption_html -------------------------------------------------------------

def test_caption_escapes_text():
    html = caption_html("<b>Hi</b> & bye", Style(), VIEWPORT)
    assert "<b>Hi</b>" not in html
    assert "&lt;b&gt;Hi&lt;/b&gt; &amp; bye" in html


def test_caption_is_transparent_wrap_with_shadow_padding():
    html = caption_html("Hello", Style(), VIEWPORT)
    assert 'id="wrap"' in html
    assert f"padding: {render.CAPTION_SHADOW}px" in html
    assert "background: transparent" in html
    for needle in ("31px", "600", "rgba(20,16,24,.86)", "14px", "min(1500px, 90vw)"):
        assert needle in html


def test_caption_sanitizes_accent_and_font():
    style = Style(accent="red;}</style><script>x()</script>", caption_font="a;}</style><script>y()</script>")
    html = caption_html("T", style, VIEWPORT)
    assert "<script>" not in html
    assert render.safe_accent(style) == render.DEFAULT_ACCENT
    assert render.safe_font(style) == render.DEFAULT_FONT


def test_caption_font_from_style():
    assert "Fira Sans" in caption_html("T", Style(caption_font='"Fira Sans"'), VIEWPORT)


def test_caption_position_centres_above_bottom():
    assert render.CAPTION_BOTTOM == 22
    assert caption_position((600, 80), (1280, 720)) == (340, 720 - 80 - 22 + render.CAPTION_SHADOW)


# --- RenderJob.key --------------------------------------------------------------

def job(**kw) -> RenderJob:
    base = dict(html="<p>a</p>", file=None, viewport=VIEWPORT, element="#wrap", transparent=True)
    return RenderJob(**{**base, **kw})


def test_key_is_stable_and_hex():
    assert job().key == job().key
    assert len(job().key) == 64 and int(job().key, 16) >= 0


def test_key_changes_with_inputs():
    keys = {
        job().key,
        job(html="<p>b</p>").key,
        job(viewport=(1920, 1080)).key,
        job(blur=(".secret",)).key,
        job(blur=(".other",)).key,
        job(transparent=False).key,
        job(element=None).key,
    }
    assert len(keys) == 7


def test_key_changes_with_blur_radius(monkeypatch):
    before = job(blur=(".s",)).key
    monkeypatch.setattr(render, "BLUR_PX", render.BLUR_PX + 3)
    assert job(blur=(".s",)).key != before
    # no blur: radius is irrelevant
    monkeypatch.setattr(render, "BLUR_PX", 9)
    nb = job().key
    monkeypatch.setattr(render, "BLUR_PX", 20)
    assert job().key == nb


def test_key_uses_file_bytes(tmp_path):
    f = tmp_path / "p.html"
    f.write_text("<p>1</p>")
    j = RenderJob(html=None, file=f, viewport=VIEWPORT, element=None, transparent=False)
    k1 = j.key
    f.write_text("<p>2</p>")
    assert j.key != k1


def test_key_includes_asset_bytes(monkeypatch):
    before = job().key
    real = Path.read_bytes

    def patched(self):
        data = real(self)
        return data + b"x" if self.name == "card.html" else data

    monkeypatch.setattr(Path, "read_bytes", patched)
    assert job().key != before


def test_job_requires_exactly_one_source():
    with pytest.raises(ValueError):
        RenderJob(html=None, file=None, viewport=VIEWPORT, element=None, transparent=False)
    with pytest.raises(ValueError):
        RenderJob(html="x", file=Path("a"), viewport=VIEWPORT, element=None, transparent=False)


def test_render_dir(tmp_path):
    from annai.models import Scenario
    sc = Scenario.model_construct(root=tmp_path, name="demo")
    assert render.render_dir(sc) == tmp_path / "clips" / "demo" / "render"


# --- render_all cache -------------------------------------------------------------

def test_render_all_cached_does_not_launch_browser(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("browser launched")

    monkeypatch.setattr(render, "sync_playwright", boom)
    j = job()
    (tmp_path / f"{j.key}.png").write_bytes(b"png")
    assert render_all([j], tmp_path, None) == {j: tmp_path / f"{j.key}.png"}


def test_render_error_wraps_launch_failure(tmp_path):
    with pytest.raises(render.RenderError, match="Chromium"):
        render_all([job()], tmp_path, "/nonexistent/chrome")


# --- browser ------------------------------------------------------------------------

def read_png(path: Path):
    from PIL import Image
    return Image.open(path).convert("RGBA")


@pytest.fixture
def chromium():
    return os.environ.get("ANNAI_CHROMIUM") or None


@pytest.mark.browser
def test_caption_png(tmp_path, chromium):
    j = RenderJob(html=caption_html("Hello world", Style(), VIEWPORT), file=None,
                  viewport=VIEWPORT, element="#wrap", transparent=True)
    out = render_all([j], tmp_path, chromium)[j]
    img = read_png(out)
    w, h = img.size
    assert 0 < w < VIEWPORT[0] and 0 < h < 200
    assert img.getpixel((0, 0))[3] == 0
    pixels = [img.getpixel((x, y)) for y in range(h // 2 - 12, h // 2 + 12) for x in range(w)]
    assert any(p[:3] == (255, 255, 255) and p[3] == 255 for p in pixels)
    allpx = [img.getpixel((x, y)) for y in range(h) for x in range(w)]
    assert any(p[3] not in (0, 255) and sum(p[:3]) < 200 for p in allpx)


@pytest.mark.browser
def test_card_png(tmp_path, chromium):
    html = render_card(Card(card="Title", subtitle="Sub"), Style(accent="#2563eb"), VIEWPORT, None)
    j = RenderJob(html=html, file=None, viewport=VIEWPORT, element=None, transparent=False)
    img = read_png(render_all([j], tmp_path, chromium)[j])
    assert img.size == VIEWPORT
    assert img.getchannel("A").getextrema() == (255, 255)


@pytest.mark.browser
def test_blur_reduces_variance(tmp_path, chromium):
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><body style='margin:0;background:#fff'>"
        "<div class='secret' style='position:absolute;left:100px;top:100px;width:300px;height:80px;"
        "font:700 40px monospace;color:#000'>SECRET 12345</div></body>"
    )
    plain = RenderJob(html=None, file=page, viewport=VIEWPORT, element=None, transparent=False)
    blurred = RenderJob(html=None, file=page, viewport=VIEWPORT, element=None, transparent=False,
                        blur=(".secret",))
    out = render_all([plain, blurred], tmp_path / "c", chromium)

    def variance(path):
        import numpy as np
        a = np.asarray(read_png(path).convert("L").crop((100, 100, 400, 180)), dtype=float)
        return a.var()

    assert variance(out[blurred]) < variance(out[plain]) * 0.6


@pytest.mark.browser
def test_missing_element_fails_fast(tmp_path, chromium):
    import time
    j = RenderJob(html="<p>x</p>", file=None, viewport=VIEWPORT, element="#nope", transparent=True)
    t = time.monotonic()
    with pytest.raises(render.RenderError, match="#nope") as ei:
        render_all([j], tmp_path, chromium)
    assert time.monotonic() - t < 15
    assert str(ei.value).count("Chromium render failed") == 1
    assert not list(tmp_path.glob("*.part")) and not list(tmp_path.glob("*.png"))

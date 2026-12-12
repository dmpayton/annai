import http.server
import json
import os
import threading
from functools import partial

import pytest

from annai.models import Card, Style
from annai.overlay import DEFAULT_ACCENT, DEFAULT_FONT, overlay_script, render_card

VIEWPORT = (1280, 720)


def config_of(script: str) -> dict:
    first, _, rest = script.partition("\n")
    prefix, suffix = "window.__annai = ", ";"
    assert first.startswith(prefix) and first.endswith(suffix)
    assert "window.annai" in rest
    return json.loads(first[len(prefix):-len(suffix)])


# --- render_card -------------------------------------------------------------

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


# --- overlay_script ----------------------------------------------------------

def test_overlay_script_embeds_config_as_json():
    blur = ['input[name="email"]', ".secret"]
    script = overlay_script(Style(caption_font='"Fira Sans"', accent="#123456"), blur)
    cfg = config_of(script)
    assert cfg["blur"] == blur
    assert cfg["caption_font"] == f'"Fira Sans", {DEFAULT_FONT}'
    assert cfg["accent"] == "#123456"


def test_overlay_script_defaults():
    cfg = config_of(overlay_script(Style(), []))
    assert cfg["blur"] == []
    assert cfg["caption_font"] == DEFAULT_FONT and cfg["accent"] == DEFAULT_ACCENT


def test_overlay_script_sanitizes_style():
    cfg = config_of(overlay_script(Style(caption_font="a;}b", accent="red;}x{"), []))
    assert cfg["caption_font"] == DEFAULT_FONT and cfg["accent"] == DEFAULT_ACCENT


def test_overlay_script_cannot_break_out_of_config_line():
    cfg = config_of(overlay_script(Style(caption_font="a b</script>"), ["x\ny", "</script>"]))
    assert cfg["caption_font"] == DEFAULT_FONT
    assert cfg["blur"] == ["x\ny", "</script>"]
    assert "</script>" not in overlay_script(Style(), ["</script>"]).splitlines()[0]


# --- browser -----------------------------------------------------------------

def cover_opacity(page) -> float:
    js = "getComputedStyle(document.getElementById('annai-cover')).opacity"
    return round(float(page.evaluate(js)), 3)


@pytest.fixture
def site(tmp_path):
    (tmp_path / "one.html").write_text(
        "<!doctype html><title>1</title><body><button id='b'>Go</button>"
        "<p class='secret'>hidden</p></body>"
    )
    (tmp_path / "two.html").write_text("<!doctype html><title>2</title><body><p>two</p></body>")
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = partial(Quiet, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.mark.browser
def test_overlay_in_chromium(site):
    from playwright.sync_api import sync_playwright

    script = overlay_script(Style(accent="#ff0000"), [".secret"])
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("ANNAI_CHROMIUM") or None)
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 720})
            context.add_init_script(script)
            page = context.new_page()
            page.goto(site + "/one.html")

            assert page.evaluate("typeof window.annai") == "object"
            # Starts black.
            assert cover_opacity(page) == 1
            page.evaluate("window.annai.fadeIn()")  # awaits the Promise
            assert cover_opacity(page) == 0

            page.evaluate("window.annai.caption('hi')")
            cap = page.locator("#annai-caption")
            assert cap.text_content() == "hi" and cap.is_visible()

            assert page.evaluate("window.annai.highlight('#b')") is True
            assert page.locator("#annai-ring").is_visible()
            assert page.evaluate("window.annai.highlight('#nope')") is False
            assert page.evaluate("window.annai.highlight('[[bad')") is False
            page.evaluate("window.annai.clearHighlight()")
            assert not page.locator("#annai-ring").is_visible()

            assert "blur(9px)" in page.evaluate(
                "getComputedStyle(document.querySelector('.secret')).filter"
            )
            # Overlay never intercepts clicks.
            page.mouse.move(100, 100)
            page.click("#b", timeout=2000)

            page.goto(site + "/two.html")
            cap = page.locator("#annai-caption")
            assert cap.text_content() == "hi" and cap.is_visible()
            # Cover state persists across navigation too: still revealed.
            assert cover_opacity(page) == 0

            page.evaluate("window.annai.caption('')")
            assert not cap.is_visible()
            page.evaluate("window.annai.fadeOut()")
            assert cover_opacity(page) == 1
        finally:
            browser.close()


@pytest.mark.browser
def test_cursor_follows_drag_when_page_cancels_pointerdown(site, tmp_path):
    # Cancelling pointerdown suppresses compatibility mouse events until pointerup;
    # the cursor must still track the pointer.
    (tmp_path / "drag.html").write_text(
        "<!doctype html><body style='margin:0'><div id='card' style='width:200px;height:100px'>card</div>"
        "<script>document.getElementById('card').addEventListener('pointerdown', e => e.preventDefault());"
        "window.moves = 0; addEventListener('mousemove', () => window.moves++);</script></body>"
    )
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("ANNAI_CHROMIUM") or None)
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 720})
            context.add_init_script(overlay_script(Style(), []))
            page = context.new_page()
            page.goto(site + "/drag.html")
            page.mouse.move(50, 50)
            page.mouse.down()
            before = page.evaluate("window.moves")
            page.mouse.move(400, 300, steps=5)
            # The page really did lose its mouse events during the drag...
            assert page.evaluate("window.moves") == before
            # ...but the overlay cursor kept up.
            transform = page.evaluate("document.getElementById('annai-cursor').style.transform")
            assert transform == "translate(400px, 300px)", transform
            page.mouse.up()
        finally:
            browser.close()

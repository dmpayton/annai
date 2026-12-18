import os
from pathlib import Path

import pytest
import yaml
from PIL import Image

from annai import render
from annai.models import Card, Style, load_scenario
from annai.settings import CaptionLook
from annai.render import (
    CardLook, RenderJob, caption_html, caption_position, card_look, render_all, render_card,
)

VIEWPORT = (1280, 720)


# --- render_card ---------------------------------------------------------------

def look(**kw):
    base = dict(accent="#2563eb", background_css="#2563eb", text_color="#fff",
                font=render.DEFAULT_FONT, logo_uri=None, template=None)
    base.update(kw)
    return CardLook(**base)


def test_card_escapes_title():
    html = render_card(Card(card="<b>Hi</b> & bye"), look(), VIEWPORT)
    assert "<b>Hi</b>" not in html
    assert "&lt;b&gt;Hi&lt;/b&gt; &amp; bye" in html


def test_card_has_accent_and_subtitle():
    html = render_card(Card(card="T", subtitle="Sub <i>x</i>"), look(accent="#ff8800"), VIEWPORT)
    assert "#ff8800" in html
    assert "Sub &lt;i&gt;x&lt;/i&gt;" in html


def test_card_without_subtitle_or_logo():
    html = render_card(Card(card="T"), look(), VIEWPORT)
    assert "<img" not in html
    assert 'class="subtitle"' not in html
    assert "{{" not in html
    assert html.lstrip().lower().startswith("<!doctype html>")


def test_card_with_logo_and_viewport():
    uri = "data:image/png;base64,AAAA"
    html = render_card(Card(card="T"), look(logo_uri=uri), (1920, 1080))
    assert f'<img class="logo" src="{uri}"' in html
    assert "1920px" in html and "1080px" in html


def test_card_logo_uri_is_attribute_escaped():
    html = render_card(Card(card="T"), look(logo_uri='file:///x"onerror="y.png'), VIEWPORT)
    assert '"onerror="' not in html


def test_card_background_and_text_colour_in_builtin():
    html = render_card(Card(card="T"), look(background_css="#123456", text_color="#abcdef"), VIEWPORT)
    assert "#123456" in html and "#abcdef" in html
    assert "rgba(0,0,0,.5" not in html  # the image overlay is only for image backgrounds


def test_card_image_background_gets_readability_overlay():
    css = 'url("data:image/png;base64,AAAA") center/cover no-repeat'
    html = render_card(Card(card="T"), look(background_css=css), VIEWPORT)
    assert css in html and "linear-gradient(rgba(0,0,0," in html


def test_card_custom_template_fills_every_placeholder(tmp_path):
    names = "title subtitle accent background text_color font logo width height".split()
    tpl = tmp_path / "t.html"
    tpl.write_text("|".join(f"{n}={{{{{n}}}}}" for n in names))
    lk = look(accent="#e11d48", background_css="#010203", text_color="#fefefe",
              font="Georgia, serif", logo_uri='data:x"y', template=tpl)
    html = render_card(Card(card="<b>x</b>", subtitle="a & b"), lk, (640, 360))
    assert "title=&lt;b&gt;x&lt;/b&gt;|" in html
    assert 'subtitle=<p class="subtitle">a &amp; b</p>|' in html
    assert "accent=#e11d48|" in html and "background=#010203|" in html
    assert "text_color=#fefefe|" in html and "font=Georgia, serif|" in html
    assert 'logo=<img class="logo" src="data:x&quot;y" alt="">|' in html
    assert "width=640px|" in html and html.endswith("height=360px")
    assert "{{" not in html


def test_card_custom_template_placeholders_with_spaces(tmp_path):
    tpl = tmp_path / "t.html"
    tpl.write_text("<h1>{{ title }}</h1><i>{{accent }}</i>")
    html = render_card(Card(card="Hi"), look(accent="#e11d48", template=tpl), VIEWPORT)
    assert html == "<h1>Hi</h1><i>#e11d48</i>"


def test_card_custom_template_unknown_placeholder_is_render_error(tmp_path):
    tpl = tmp_path / "t.html"
    tpl.write_text("{{nope}}")  # edited after load
    with pytest.raises(render.RenderError, match="nope"):
        render_card(Card(card="T"), look(template=tpl), VIEWPORT)


# --- card_look (precedence: card > scenario style > base style > default) --------

def scenario(tmp_path, base_style=None, style=None, **cards):
    (tmp_path / "shared").mkdir(exist_ok=True)
    (tmp_path / "shared" / "base.yaml").write_text(
        yaml.safe_dump({"base_url": "http://x", "style": base_style or {}}))
    (tmp_path / "a.png").touch()
    data = {"extends": "shared/base.yaml", "scenes": {"s": {"still": "a.png"}}, **cards}
    if style is not None:
        data["style"] = style
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(data))
    return load_scenario(path)


@pytest.mark.parametrize("card,style,base,want", [
    ({"accent": "#000001"}, {"accent": "#000002"}, {"accent": "#000003"}, "#000001"),
    ({}, {"accent": "#000002"}, {"accent": "#000003"}, "#000002"),
    ({}, {}, {"accent": "#000003"}, "#000003"),
    ({}, {}, {}, render.DEFAULT_ACCENT),
])
def test_card_look_accent_precedence(tmp_path, card, style, base, want):
    sc = scenario(tmp_path, base, style, intro={"card": "T", **card})
    lk = card_look(sc, sc.intro)
    assert lk.accent == want
    assert want in lk.background_css and "linear-gradient" in lk.background_css  # default background


@pytest.mark.parametrize("card,style,base,want", [
    ({"font": "Card"}, {"caption_font": "Scen"}, {"caption_font": "Base"}, "Card"),
    ({}, {"caption_font": "Scen"}, {"caption_font": "Base"}, "Scen"),
    ({}, {}, {"caption_font": "Base"}, "Base"),
])
def test_card_look_font_precedence(tmp_path, card, style, base, want):
    sc = scenario(tmp_path, base, style, intro={"card": "T", **card})
    assert card_look(sc, sc.intro).font.startswith(f"{want}, ")


def test_card_look_font_default(tmp_path):
    sc = scenario(tmp_path, intro={"card": "T"})
    assert card_look(sc, sc.intro).font == render.DEFAULT_FONT


def test_card_look_logo_precedence(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "base.svg").write_text("<svg id='base'/>")
    (tmp_path / "scen.svg").write_text("<svg id='scen'/>")
    (tmp_path / "card.svg").write_text("<svg id='card'/>")

    def logo(style=None, **card):
        sc = scenario(tmp_path, {"logo": "base.svg"}, style, intro={"card": "T", **card})
        return card_look(sc, sc.intro).logo_uri

    assert logo(logo="card.svg") == render.data_uri(tmp_path / "card.svg")
    assert logo({"logo": "scen.svg"}) == render.data_uri(tmp_path / "scen.svg")
    assert logo() == render.data_uri(tmp_path / "shared" / "base.svg")
    assert logo({"logo": "scen.svg"}, logo=False) is None  # false hides it even when the style has one
    assert logo({"logo": False}) is None


def test_card_look_background_colour_and_image(tmp_path):
    Image.new("RGB", (4, 4), "red").save(tmp_path / "bg.png")
    sc = scenario(tmp_path, intro={"card": "T", "background": "#112233", "text_color": "#000"},
                  outro={"card": "U", "background": "bg.png"})
    intro = card_look(sc, sc.intro)
    assert intro.background_css == "#112233" and intro.text_color == "#000"
    outro = card_look(sc, sc.outro)
    assert outro.background_css == f'url("{render.data_uri(tmp_path / "bg.png")}") center/cover no-repeat'
    assert outro.text_color == "#fff"


def test_card_look_sanitizes_unvalidated_values(tmp_path):
    """Cards built in code skip the loader: render-time sanitizing still falls back."""
    sc = scenario(tmp_path, intro={"card": "T"})
    bad = Card(card="T", accent="red;}</style><script>x()</script>", text_color="url(x)",
               background="#1;}<script>", font="a;}</style>")
    lk = card_look(sc, bad)
    assert lk.accent == render.DEFAULT_ACCENT and lk.text_color == "#fff"
    assert lk.font == render.DEFAULT_FONT and "<script>" not in lk.background_css
    assert "<script>" not in render_card(bad, lk, VIEWPORT)


def test_card_look_template_from_effective_style(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "a.html").write_text("{{title}}")
    (tmp_path / "b.html").write_text("{{title}}!")
    sc = scenario(tmp_path, {"card_template": "a.html"}, intro={"card": "T"})
    assert card_look(sc, sc.intro).template == tmp_path / "shared" / "a.html"
    sc = scenario(tmp_path, {"card_template": "a.html"}, {"card_template": "b.html"}, intro={"card": "T"})
    assert card_look(sc, sc.intro).template == tmp_path / "b.html"
    assert render_card(sc.intro, card_look(sc, sc.intro), VIEWPORT) == "T!"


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


def look_of(**kw):
    return CaptionLook(**kw)


def test_caption_html_defaults_equal_the_unstyled_template():
    sc_html = caption_html("Hello", Style(), VIEWPORT)
    assert sc_html == caption_html("Hello", Style(), VIEWPORT, CaptionLook())
    assert "<style>#box" not in sc_html
    assert sc_html == render._fill("caption.html", {
        "width": "1280px", "shadow": "24", "font": render.DEFAULT_FONT, "text": "Hello"})


def test_caption_html_inserts_only_the_differing_properties():
    base = caption_html("Hello", Style(), VIEWPORT)
    html = caption_html("Hello", Style(), VIEWPORT, look_of(size=40))
    assert "<style>#box{font-size:40px}</style></head>" in html
    assert html.replace("<style>#box{font-size:40px}</style>", "") == base
    full = caption_html("Hello", Style(), VIEWPORT, look_of(
        size=40, color="#000", background="#fff", max_width="70%"))
    assert ("<style>#box{font-size:40px;color:#000;background:#fff;max-width:70vw}</style></head>"
            in full)
    assert "max-width:900px" in caption_html("T", Style(), VIEWPORT, look_of(max_width=900))
    # position and margin move the PNG, not the page
    assert caption_html("T", Style(), VIEWPORT, look_of(position="top", margin=40)) == \
        caption_html("T", Style(), VIEWPORT)


@pytest.mark.parametrize("field", ["color", "background", "size", "max_width"])
def test_caption_html_look_values_cannot_inject(field):
    html = caption_html("T", Style(), VIEWPORT,
                        look_of(**{field: "red;}</style><script>x()</script>"}))
    assert "<script>" not in html and "</style><script" not in html


def test_caption_look_changes_the_html_and_so_the_key():
    a = caption_html("Same", Style(), VIEWPORT)
    b = caption_html("Same", Style(), VIEWPORT, look_of(color="#123456"))
    assert a != b
    assert RenderJob(html=a, file=None, viewport=VIEWPORT, element="#wrap", transparent=True).key != \
        RenderJob(html=b, file=None, viewport=VIEWPORT, element="#wrap", transparent=True).key


def _template(tmp_path, body):
    path = tmp_path / "c.html"
    path.write_text(body)
    return path


def test_caption_template_fills_every_placeholder_and_escapes_text(tmp_path):
    body = ("<style>body{width:{{width}}} #wrap{padding:{{shadow}}px;font:{{size}} {{font}};color:{{color}};"
            "background:{{background}};max-width:{{max_width}};border-color:{{accent}}}</style>"
            "<div id=wrap>{{text}}</div>")
    path = _template(tmp_path, body)
    html = caption_html("<b>Hi</b> & bye", Style(accent="#ff8800"), VIEWPORT,
                        look_of(template=path, size=40, color="#000", background="#fff"))
    assert "<b>Hi</b>" not in html and "&lt;b&gt;Hi&lt;/b&gt; &amp; bye" in html
    assert "{{" not in html
    for needle in ("padding:24px", "40px", "#000", "background:#fff", "min(1500px, 90vw)",
                   "#ff8800", "1280px", render.DEFAULT_FONT):
        assert needle in html, needle
    assert "<style>#box" not in html  # a template is not patched


def test_caption_template_sanitizes_values_set_in_code(tmp_path):
    path = _template(tmp_path, "<div id=wrap style='x:{{color}}'>{{text}}</div>")
    html = caption_html("T", Style(), VIEWPORT, look_of(template=path, color="red'><script>"))
    assert "<script>" not in html


def test_caption_position_centres_above_bottom():
    assert render.CAPTION_BOTTOM == 22
    assert caption_position((600, 80), (1280, 720)) == (340, 720 - 80 - 22 + render.CAPTION_SHADOW)


@pytest.mark.parametrize("kw,expected", [
    ({}, (340, 720 - 80 - 22 + 24)),
    ({"position": "bottom", "margin": 40}, (340, 720 - 80 - 40 + 24)),
    ({"position": "top"}, (340, 22 - 24)),
    ({"position": "top", "margin": 60}, (340, 60 - 24)),
    ({"u": 2.0}, (340, 720 - 80 - 44 + 48)),
    ({"position": "top", "margin": 30, "u": 1.5}, (340, 45 - 36)),
])
def test_caption_position_cases(kw, expected):
    assert caption_position((600, 80), (1280, 720), **kw) == expected


def test_caption_position_left_aligned():
    # beside a phone: the box's left edge at the margin, its shadow padding to the left of it
    assert caption_position((600, 80), (1280, 720), align="left") == (22 - 24, 720 - 80 - 22 + 24)
    assert caption_position((600, 80), (1920, 1080), align="left", position="top", u=1.5) == (
        33 - 36, 33 - 36)


def test_caption_html_side_width_is_left_aligned_and_narrow():
    plain = caption_html("Hi", Style(), VIEWPORT)
    assert caption_html("Hi", Style(), VIEWPORT, side=None) == plain  # default: unchanged
    side = caption_html("Hi", Style(), VIEWPORT, side=422)
    assert "max-width:422px" in side and "text-align:start" in side
    assert 'id="box" dir="auto"' in side and "text-align:left" not in side
    assert 'dir="auto"' not in plain
    styled = caption_html("Hi", Style(), VIEWPORT, CaptionLook(size=40), side=300)
    assert "font-size:40px" in styled and "max-width:300px" in styled


def test_caption_template_gets_the_side_width(tmp_path):
    tpl = tmp_path / "c.html"
    tpl.write_text("<div id=wrap style='max-width:{{max_width}}'>{{text}}</div>")
    out = caption_html("Hi", Style(), VIEWPORT, CaptionLook(template=tpl), side=300)
    assert "max-width:300px" in out


def test_side_caption_honours_a_narrower_max_width():
    narrow = caption_html("Hi", Style(), VIEWPORT, CaptionLook(max_width=300), side=422)
    assert "max-width:300px" in narrow and "422px" not in narrow
    wide = caption_html("Hi", Style(), VIEWPORT, CaptionLook(max_width=900), side=422)
    assert "max-width:422px" in wide and "900px" not in wide
    share = caption_html("Hi", Style(), VIEWPORT, CaptionLook(max_width="20%"), side=422)
    assert "max-width:min(20vw, 422px)" in share
    default = caption_html("Hi", Style(), VIEWPORT, side=422)
    assert "max-width:422px" in default


def test_side_caption_wraps_long_words_and_default_captions_do_not_change():
    side = caption_html("Hi", Style(), VIEWPORT, side=422)
    assert "overflow-wrap:anywhere" in side
    plain = caption_html("Hi", Style(), VIEWPORT)
    assert "overflow-wrap" not in plain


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


def test_key_unchanged_at_scale_one_and_different_at_two():
    assert job(scale=1.0).key == job().key == job(scale=1).key
    assert job(scale=2.0).key != job().key
    assert job().scale == 1.0


def test_offline_flag_leaves_existing_keys_alone():
    plain = RenderJob(html="<p>x</p>", file=None, viewport=(64, 48), element=None, transparent=False)
    assert plain.offline is False
    assert RenderJob(**{**vars(plain), "offline": False}).key == plain.key
    assert RenderJob(**{**vars(plain), "offline": True}).key != plain.key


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


def test_key_includes_file_path(tmp_path):
    """Byte-identical pages in different folders can load different relative assets."""
    keys = set()
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        f = tmp_path / folder / "p.html"
        f.write_text('<img src="logo.png">')
        keys.add(RenderJob(html=None, file=f, viewport=VIEWPORT, element=None,
                           transparent=False).key)
    assert len(keys) == 2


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


def test_offline_route_serves_the_still_once():
    """The top frame's first load of the still goes through; every later navigation, to the
    still too, is answered 204; a subframe's load of the still too."""
    from annai.render import _offline_route

    class Frame:
        def __init__(self, parent=None):
            self.parent_frame = parent

    class Route:
        def __init__(self, url, frame, navigation=True):
            self.request = type("R", (), {
                "url": url, "frame": frame, "resource_type": "document",
                "is_navigation_request": lambda self: navigation})()
            self.answer = None

        def continue_(self):
            self.answer = "continue"

        def fulfill(self, status, body):
            self.answer = status

        def abort(self):
            self.answer = "abort"

    doc = Path("/tmp/x/p.html")
    handle = _offline_route(doc)
    top = Frame()
    answers = []
    for url, frame in ((doc.as_uri(), Frame(top)), (doc.as_uri(), top), (doc.as_uri(), top),
                       (doc.as_uri() + "?x", top)):
        route = Route(url, frame)
        handle(route)
        answers.append(route.answer)
    assert answers == [204, "continue", 204, 204]


def test_render_dir(tmp_path):
    from annai.models import Scenario
    sc = Scenario.model_construct(root=tmp_path, name="demo")
    assert render.render_dir(sc) == tmp_path / ".build" / "demo" / "clips" / "render"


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


def test_render_error_from_a_job_is_not_wrapped_again(tmp_path, monkeypatch):
    class Browser:
        def new_page(self, **kw):
            return object()

        def close(self):
            pass

    class PW:
        chromium = type("C", (), {"launch": staticmethod(lambda **kw: Browser())})()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def shoot(page, job, target):
        raise render.RenderError("element '#wrap' not found or not visible")

    monkeypatch.setattr(render, "sync_playwright", PW)
    monkeypatch.setattr(render, "_shoot", shoot)
    with pytest.raises(render.RenderError) as ei:
        render_all([job()], tmp_path, None)
    assert str(ei.value) == "element '#wrap' not found or not visible"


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
def test_long_side_caption_wraps_inside_its_width(tmp_path, chromium):
    text = ("A long caption beside a phone wraps onto several lines and never grows wider "
            "than the room the phone leaves it on the left of the canvas.")
    j = RenderJob(html=caption_html(text, Style(), (1280, 720), side=420), file=None,
                  viewport=(1280, 720), element="#wrap", transparent=True, scale=1.5)
    img = read_png(render_all([j], tmp_path, chromium)[j])
    w, h = img.size
    shadow = round(render.CAPTION_SHADOW * 1.5)
    assert w - 2 * shadow <= round(420 * 1.5)  # the box fits its width
    one_line = (24 + 31 * 1.25) * 1.5
    assert h - 2 * shadow > 3 * one_line * 0.8  # several lines


@pytest.mark.browser
def test_side_caption_wraps_a_long_url_and_honours_max_width(tmp_path, chromium):
    shadow = round(render.CAPTION_SHADOW * 1.5)
    url = "Open https://taskboard.example/reminders/settings/notifications/daily-digest-preferences"
    j = RenderJob(html=caption_html(url, Style(), (1280, 720), side=300), file=None,
                  viewport=(1280, 720), element="#wrap", transparent=True, scale=1.5)
    img = read_png(render_all([j], tmp_path, chromium)[j])
    w, h = img.size
    assert w - 2 * shadow <= round(300 * 1.5)  # nothing sticks out of the box
    # the text stays inside the box: the column right of its padding has no white text
    box = img.crop((shadow, shadow, w - shadow, h - shadow))
    right_pad = box.crop((box.width - round(26 * 1.5), 0, box.width, box.height))
    assert not any(p[:3] == (255, 255, 255) and p[3] == 255 for p in right_pad.getdata())
    assert h - 2 * shadow > 2 * (24 + 31 * 1.25) * 1.5 * 0.8  # wrapped onto lines
    text = "A caption beside the phone, narrower than the room because max_width says so."
    k = RenderJob(html=caption_html(text, Style(), (1280, 720), CaptionLook(max_width=250),
                                    side=420), file=None, viewport=(1280, 720),
                  element="#wrap", transparent=True, scale=1.5)
    img = read_png(render_all([k], tmp_path, chromium)[k])
    assert img.size[0] - 2 * shadow <= round(250 * 1.5)


@pytest.mark.browser
def test_card_png(tmp_path, chromium):
    html = render_card(Card(card="Title", subtitle="Sub"), look(), VIEWPORT)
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
    assert "Chromium render failed" not in str(ei.value)
    assert not list(tmp_path.glob("*.part")) and not list(tmp_path.glob("*.png"))


@pytest.mark.browser
def test_styled_caption_png_is_taller_and_uses_the_colours(tmp_path, chromium):
    def shoot(look):
        j = RenderJob(html=caption_html("Hello world", Style(), VIEWPORT, look), file=None,
                      viewport=VIEWPORT, element="#wrap", transparent=True)
        return read_png(render_all([j], tmp_path, chromium)[j])

    default = shoot(CaptionLook())
    styled = shoot(CaptionLook(background="#ffffff", color="#000000", size=48))
    styled.save(tmp_path / "styled.png")
    assert styled.size[1] > default.size[1]
    w, h = styled.size
    centre = [styled.getpixel((x, y)) for y in range(h // 2 - 10, h // 2 + 10) for x in range(w)]
    assert any(p == (255, 255, 255, 255) for p in centre)  # the white box
    assert any(p[3] == 255 and sum(p[:3]) < 120 for p in centre)  # dark text


@pytest.mark.browser
def test_template_caption_renders_its_own_look(tmp_path, chromium):
    template = tmp_path / "c.html"
    template.write_text(
        "<!doctype html><html><head><style>html,body{margin:0;background:transparent}"
        "#wrap{display:inline-block;padding:{{shadow}}px}"
        "#inner{background:#00ff00;color:#000;font:700 {{size}} {{font}};padding:10px 24px}"
        "</style></head><body><div id=\"wrap\"><div id=\"inner\">{{text}}</div></div></body></html>")
    j = RenderJob(html=caption_html("<i>Green</i>", Style(), VIEWPORT, CaptionLook(template=template)),
                  file=None, viewport=VIEWPORT, element="#wrap", transparent=True)
    img = read_png(render_all([j], tmp_path / "r", chromium)[j])
    img.save(tmp_path / "template.png")
    w, h = img.size
    assert img.getpixel((0, 0))[3] == 0
    assert img.getpixel((w // 2, 24 + 3)) == (0, 255, 0, 255)


@pytest.mark.browser
def test_render_at_scale_two_is_twice_the_pixels(tmp_path, chromium):
    html = caption_html("Hello world", Style(), VIEWPORT)
    one = RenderJob(html=html, file=None, viewport=VIEWPORT, element="#wrap", transparent=True)
    two = RenderJob(html=html, file=None, viewport=VIEWPORT, element="#wrap", transparent=True, scale=2.0)
    card = RenderJob(html=render_card(Card(card="T"), look(), VIEWPORT), file=None, viewport=VIEWPORT,
                     element=None, transparent=False, scale=2.0)
    out = render_all([one, two, card], tmp_path, chromium)
    w, h = read_png(out[one]).size
    assert read_png(out[two]).size == (2 * w, 2 * h)
    assert read_png(out[card]).size == (2 * VIEWPORT[0], 2 * VIEWPORT[1])


@pytest.mark.browser
def test_frame_png_dark_light_and_image_background(tmp_path, chromium):
    """The window frame at 1920x1080 (u = 1.5): dots, title and URL in the bar, the content
    rect black, the shadow darkening the background under the window."""
    import numpy as np

    from annai.settings import resolve
    from annai.stage import frame_html, layout

    grad = np.zeros((90, 160, 3), np.uint8)
    grad[..., 0] = np.linspace(20, 230, 160)[None, :]
    grad[..., 2] = np.linspace(230, 60, 90)[:, None]
    Image.fromarray(grad).save(tmp_path / "grad.png")
    keep = Path(os.environ.get("ANNAI_FRAME_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    variants = {
        "dark": {"window": "browser", "theme": "dark", "title": "Taskboard"},
        "light": {"window": "browser", "theme": "light", "title": "Taskboard"},
        "gradient": {"window": "browser", "theme": "light", "title": "Taskboard",
                     "background": tmp_path / "grad.png"},
    }
    out = {}
    for name, frame in variants.items():
        look = resolve({"output": {"size": "1080p"}, "style.frame": frame})
        geo = layout(look, VIEWPORT, 1)
        job = RenderJob(html=frame_html(geo, look.frame, "taskboard.app/boards/42"), file=None,
                        viewport=(1280, 720), element=None, transparent=False, scale=geo.u)
        png = render_all([job], tmp_path / "cache", chromium)[job]
        (keep / f"frame-{name}.png").write_bytes(png.read_bytes())
        out[name] = np.asarray(read_png(png))[..., :3].astype(int)
    assert out["dark"].shape == (1080, 1920, 3)
    a = out["dark"]
    x, y, w, h = geo.content
    wx, wy, ww, wh = geo.window
    r = geo.radius  # the bottom corners are rounded: the background shows there
    assert a[y + 1:y + h - r, x + 1:x + w - 1].max() <= 8  # the content rect is black
    assert a[y + h - r:y + h - 1, x + r:x + w - r].max() <= 8
    assert abs(a[10, 10] - (0x64, 0x74, 0x8B)).max() <= 3  # the default background
    below = a[wy + wh + 30, wx + ww // 2]
    assert below.sum() < a[10, 10].sum() - 15  # the shadow darkens the background
    bar = a[wy:wy + geo.bar, wx:wx + ww]
    assert ((bar[..., 0] > 200) & (bar[..., 1] < 140) & (bar[..., 2] < 140))[:, :150].any()  # red dot
    light = bar.min(axis=2) > 150  # dark theme: light text
    assert light[:, 110:400].sum() > 30, "no title text"
    assert light[:, ww // 2 - 250:ww // 2 + 250].sum() > 60, "no URL text"
    b = out["light"]
    assert b[wy + 5, wx + ww // 2].min() > 180  # light bar
    assert (b[wy:wy + geo.bar, wx:wx + ww].max(axis=2) < 110).sum() > 60  # dark text on it
    g = out["gradient"]
    assert g[5, 1900, 0] > g[5, 20, 0] + 100 and g[5, 20, 2] > g[1075, 20, 2] + 60  # the image


@pytest.mark.browser
def test_device_and_mail_frame_pngs(tmp_path, chromium):
    """The phone frame at 1080p (u = 1.5): the body in its colour, the screen in it too
    (the page is pasted there), the camera dot on the top bezel, an email strip at the screen's top;
    the mail window with its subject bar and header block over a black content rect."""
    import numpy as np

    from annai.settings import resolve
    from annai.stage import TOUCH_MAIL_HEADER, device_html, layout, mail_html

    keep = Path(os.environ.get("ANNAI_FRAME_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)

    def shot(name, page, geo):
        job = RenderJob(html=page, file=None, viewport=(1280, 720), element=None,
                        transparent=False, scale=geo.u)
        png = render_all([job], tmp_path / "cache", chromium)[job]
        (keep / f"frame-{name}.png").write_bytes(png.read_bytes())
        return np.asarray(read_png(png))[..., :3].astype(int)

    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "phone"}})
    geo = layout(look, VIEWPORT, 1, screen=(390, 844))
    a = shot("phone", device_html(geo, look.frame), geo)
    assert a.shape == (1080, 1920, 3)
    x, y, w, h = geo.content
    bx, by, bw, bh = geo.window
    bezel = x - bx
    screen = a[y + 40:y + h - 40, x + 2:x + w - 2]
    assert abs(screen - (0xE4, 0xE5, 0xEA)).max() <= 3  # the screen: body colour, no seam
    assert abs(a[y + h // 2, bx + bezel // 2] - (0xE4, 0xE5, 0xEA)).max() <= 3  # the body
    dot = a[by + bezel // 2, bx + bw // 2]
    assert abs(dot - (0x9A, 0x9C, 0xA5)).max() <= 12  # the camera dot
    assert a[by + bezel // 2, bx + bw // 2 + 40].min() > 200  # bezel beside the dot
    assert abs(a[10, 10] - (0x64, 0x74, 0x8B)).max() <= 3  # the window's default background
    assert a[by + bh + 8, bx + bw // 2].sum() < a[10, 10].sum() - 10  # the shadow

    geo = layout(look, VIEWPORT, 1, screen=(390, 844),
                 strips=(("status", 28), ("mail", TOUCH_MAIL_HEADER)))
    a = shot("phone-email", device_html(geo, look.frame, {
        "subject": "3 tasks are overdue", "from": "Taskboard <n@t.app>", "date": "Mon"}), geo)
    x, y, w, h = geo.content
    status = geo.strips[0][1]
    strip = a[y - geo.bar + status + 4:y - 2, x + 4:x + w - 4]
    bar = a[y - geo.bar + 2:y - geo.bar + status - 2, x + 4:x + w - 4]
    assert (bar.max(axis=2) < 90)[:, :w // 4].sum() > 20, "no clock at the left"
    assert (bar.max(axis=2) < 90)[:, -w // 4:].sum() > 20, "no glyphs at the right"
    assert strip.mean() > 150, "no light strip"
    assert (strip.max(axis=2) < 110).sum() > 60, "no text in the strip"
    under = a[y + 20:y + h - 40, x + 2:x + w - 2]
    assert abs(under - (0xE4, 0xE5, 0xEA)).max() <= 3  # the screen under it: body colour

    geo = layout(look, VIEWPORT, 1, screen=(390, 844), strips=(("status", 28), ("address", 44)))
    dark = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "phone",
                                                                  "theme": "dark"}})
    for name, theme in (("phone-web", look), ("phone-web-dark", dark)):
        a = shot(name, device_html(geo, theme.frame, host="taskboard.app"), geo)
        x, y, w, h = geo.content
        status, address = geo.strips[0][1], geo.strips[1][1]
        top = y - geo.bar
        bar = a[top + 2:top + status - 2, x + 4:x + w - 4]
        if theme is dark:
            assert bar.mean() < 60 and (bar.min(axis=2) > 200).sum() > 40  # white on black
        else:
            assert bar.mean() > 150 and (bar.max(axis=2) < 90).sum() > 40  # dark on light
        pill = a[top + status:y, x:x + w]
        mid = pill[address // 2]
        inset = round(8 * w / 390)
        # the pill's grey differs from the bar's colour inside its inset, not outside it
        assert abs(mid[inset + 6] - mid[2]).max() >= 8, name
        text = pill[address // 4:3 * address // 4, w // 3:2 * w // 3]
        ink = text.max(axis=2) < 110 if theme is look else text.min(axis=2) > 180
        assert ink.sum() > 30, f"{name}: no host text"

    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "mail"}})
    geo = layout(look, VIEWPORT, 1)
    m = shot("mail", mail_html(geo, look.frame, {
        "subject": "3 tasks are overdue", "from": "Taskboard <n@t.app>", "to": "sam@x.io",
        "date": "Mon 8:02 AM"}), geo)
    x, y, w, h = geo.content
    wx, wy, ww, wh = geo.window
    assert m[y + 1:y + h - geo.radius, x + 1:x + w - 1].max() <= 8  # the content rect
    head = m[wy:y, wx:wx + ww]
    assert head.mean() > 180  # light theme
    bar = round(40 * geo.u)
    title = head[:bar].max(axis=2) < 110
    assert title[:, ww // 2 - 150:ww // 2 + 150].sum() > 30, "no centred subject"
    assert title[4:-4, 24:150].sum() == 0, "a traffic light or text at the left of the bar"
    assert (head[bar:].max(axis=2) < 110).sum() > 200, "no header lines"


@pytest.mark.browser
def test_device_frame_has_no_seam_under_an_odd_px_screen(tmp_path, chromium):
    """A tablet at u = 2 whose screen starts at an odd canvas px (a half CSS px): Chromium
    snaps the screen box a device row off the content rect, so the frame must not paint the
    screen in a colour that shows there. The rows just outside the content are body, not
    black."""
    import numpy as np

    from annai.settings import resolve
    from annai.stage import device_html, layout

    look = resolve({"output": {"size": "720p", "scale": 2}, "style.frame": {"window": "tablet"}})
    geo = layout(look, (640, 360), 2, screen=(768, 1024))
    x, y, w, h = geo.content
    assert geo.u == 2 and y % 2 == 1  # the screen top is a half CSS px
    job = RenderJob(html=device_html(geo, look.frame), file=None, viewport=(640, 360),
                    element=None, transparent=False, scale=geo.u)
    a = np.asarray(read_png(render_all([job], tmp_path / "cache", chromium)[job]))[..., :3]
    a = a.astype(int)
    body = (0xE4, 0xE5, 0xEA)
    for row in (y - 1, y + h):  # just above and just under the screen
        assert abs(a[row, x + w // 2] - body).max() <= 12, (row, a[row, x + w // 2])
    for col in (x - 1, x + w):
        assert abs(a[y + h // 2, col] - body).max() <= 12, (col, a[y + h // 2, col])

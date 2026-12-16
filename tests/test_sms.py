"""SMS scenes: the sms: key, its screen and its fingerprints."""
import html
import re

import pytest
import yaml

from annai.cache import compose_fingerprint, record_fingerprint, status
from annai.devices import page_viewport, top_strips
from annai.models import ScenarioError, Sms, load_scenario
from annai.sms import darken, sms_accent, sms_html, sms_status

REC = {"start": "/", "steps": [{"go": "/"}]}
SMS = {"name": "Taskboard", "messages": [{"them": "3 tasks are overdue"}, {"me": "Snooze"}]}


def load(tmp_path, data, base=None, lang=None):
    data = {"base_url": "http://x", **data}
    if base is not None:
        (tmp_path / "base.yaml").write_text(yaml.safe_dump({"base_url": "http://x", **base}))
        data = {"extends": "base.yaml", **{k: v for k, v in data.items() if k != "base_url"}}
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return load_scenario(path, lang=lang)


def sms_scene(**sms):
    return {"device": "phone", "sms": {**SMS, **sms}}


def test_sms_scene_loads_with_defaults(tmp_path):
    scene = load(tmp_path, {"scenes": {"t": sms_scene()}}).scenes["t"]
    assert scene.sms == Sms(name="Taskboard",
                            messages=[("them", "3 tasks are overdue"), ("me", "Snooze")])
    s = scene.sms
    assert (s.look, s.time, s.accent, s.placeholder) == ("android", None, None, None)
    assert scene.still is None and scene.steps == []


def test_sms_all_keys(tmp_path):
    s = load(tmp_path, {"scenes": {"t": sms_scene(
        look="ios", time="Today 8:02 AM", accent="#0F9", placeholder="iMessage")}}).scenes["t"].sms
    assert (s.look, s.time, s.accent, s.placeholder) == (
        "ios", "Today 8:02 AM", "#0F9", "iMessage")


@pytest.mark.parametrize("key", ["still", "steps", "start", "setup", "email"])
def test_sms_cannot_be_combined(tmp_path, key):
    (tmp_path / "s.html").write_text("<p>x</p>")
    (tmp_path / "h.py").write_text("def run(page):\n    pass\n")
    values = {"still": "s.html", "steps": [{"go": "/"}], "start": "/", "setup": "h.py",
              "email": {"subject": "x"}}
    with pytest.raises(ScenarioError, match=re.escape(
            f"scene 't': 'sms' cannot be combined with '{key}'")):
        load(tmp_path, {"scenes": {"t": {**sms_scene(), key: values[key]}}})


@pytest.mark.parametrize("scenario, scene", [({}, {}), ({}, {"device": "desktop"}),
                                             ({"device": "desktop"}, {})])
def test_sms_needs_a_touch_device(tmp_path, scenario, scene):
    with pytest.raises(ScenarioError, match=re.escape(
            "scene 't': key 'sms': needs device: phone or tablet")):
        load(tmp_path, {**scenario, "scenes": {"t": {"sms": SMS, **scene}}})


def test_sms_device_from_the_scenario_or_a_base(tmp_path):
    sc = load(tmp_path, {"device": "phone", "scenes": {"t": {"sms": SMS}}})
    assert top_strips(sc, "t") == (("status", 28),) and page_viewport(sc, "t") == (390, 816)
    sc = load(tmp_path, {"scenes": {"t": {"sms": SMS}}}, base={"device": "tablet"})
    assert top_strips(sc, "t") == (("status", 24),) and page_viewport(sc, "t") == (820, 1156)


SHAPE = "must be one key, them or me, with a text"


@pytest.mark.parametrize("sms, message", [
    ("hi", "key 'sms': must be a mapping"),
    ({**SMS, "theme": "x"}, "unknown key 'sms.theme'"),
    ({"messages": SMS["messages"]}, "key 'sms.name' is required"),
    ({**SMS, "name": " "}, "key 'sms.name': must not be empty"),
    ({**SMS, "name": ["a"]}, "key 'sms.name': must be a string"),
    ({**SMS, "time": True}, "key 'sms.time': must be a string"),
    ({**SMS, "look": "windows"}, "key 'sms.look': must be android or ios, got 'windows'"),
    ({**SMS, "accent": "red"},
     "key 'sms.accent': must be a hex colour (#rgb or #rrggbb), got 'red'"),
    ({**SMS, "accent": "#12345"},
     "key 'sms.accent': must be a hex colour (#rgb or #rrggbb), got '#12345'"),
    ({**SMS, "delivered": True}, "unknown key 'sms.delivered'"),
    ({"name": "T"}, "key 'sms.messages': needs at least one message"),
    ({"name": "T", "messages": []}, "key 'sms.messages': needs at least one message"),
    ({"name": "T", "messages": "hi"}, "key 'sms.messages': must be a list of messages"),
    ({"name": "T", "messages": [{"me": "a"}, {"you": "b"}]}, f"sms message 2: {SHAPE}"),
    ({"name": "T", "messages": [{"me": "a", "them": "b"}]}, f"sms message 1: {SHAPE}"),
    ({"name": "T", "messages": ["hi"]}, f"sms message 1: {SHAPE}"),
    ({"name": "T", "messages": [{"me": None}]}, f"sms message 1: {SHAPE}"),
    ({"name": "T", "messages": [{"me": "  "}]}, "sms message 1: the text is empty"),
])
def test_sms_rejects(tmp_path, sms, message):
    with pytest.raises(ScenarioError, match=re.escape(f"scene 't': {message}")):
        load(tmp_path, {"scenes": {"t": {"device": "phone", "sms": sms}}})


def test_sms_numbers_and_dates_are_text(tmp_path):
    s = load(tmp_path, {"scenes": {"t": sms_scene(name=404, messages=[{"me": 1}])}}).scenes["t"].sms
    assert s.name == "404" and s.messages == [("me", "1")]


def test_sms_hold_must_be_positive(tmp_path):
    with pytest.raises(ScenarioError, match=re.escape(
            "scene 't': key 'hold': must be greater than 0 on an SMS scene, got '0s'")):
        load(tmp_path, {"scenes": {"t": {**sms_scene(), "hold": "0s"}}})


def test_sms_text_per_language(tmp_path):
    data = {"languages": ["en-us", "ar"], "scenes": {"t": {"device": "phone", "sms": {
        "name": "Taskboard", "time": {"en-us": "Today", "ar": "اليوم"},
        "messages": [{"them": {"en-us": "Hello", "ar": "مرحبا"}}]}}}}
    assert load(tmp_path, data, lang="ar").scenes["t"].sms.messages == [("them", "مرحبا")]
    assert load(tmp_path, data, lang="en-us").scenes["t"].sms.time == "Today"


def test_sms_scene_is_compose_only(tmp_path):
    scenes = {"a": REC, "t": sms_scene()}
    before = load(tmp_path, {"scenes": scenes})
    assert record_fingerprint(before, "t") is None and status(before)["t"] == "rebuild"
    after = load(tmp_path, {"scenes": {**scenes, "t": sms_scene(messages=[{"me": "Changed"}])}})
    assert status(after)["t"] == "rebuild"
    assert compose_fingerprint(after, "t") != compose_fingerprint(before, "t")
    assert compose_fingerprint(after, "a") == compose_fingerprint(before, "a")
    assert record_fingerprint(after, "a") == record_fingerprint(before, "a")
    for key, value in (("look", "ios"), ("time", "Now"), ("accent", "#123"),
                       ("placeholder", "x"), ("name", "Other")):
        other = load(tmp_path, {"scenes": {**scenes, "t": sms_scene(**{key: value})}})
        assert compose_fingerprint(other, "t") != compose_fingerprint(before, "t"), key


def test_an_sms_scene_leaves_the_other_scenes_fingerprints_alone(tmp_path):
    plain = load(tmp_path, {"scenes": {"a": REC}})
    more = load(tmp_path, {"scenes": {"a": REC, "t": sms_scene()}})
    assert record_fingerprint(more, "a") == record_fingerprint(plain, "a")
    assert compose_fingerprint(more, "a") == compose_fingerprint(plain, "a")


# --- the screen (Task 2) ---------------------------------------------------------------------

def test_darken():
    assert darken("#0f9d76") == "#0d8564"
    assert darken("#FFF") == "#d9d9d9"
    assert darken("#0F9D76", 0) == "#0f9d76"


def test_accent_defaults(tmp_path):
    assert sms_accent(load(tmp_path, {"scenes": {"t": sms_scene()}}), "t") == "#0f9d76"
    brand = {"style": {"accent": "#2563eb"}}
    assert sms_accent(load(tmp_path, {**brand, "scenes": {"t": sms_scene()}}), "t") == "#2563eb"
    named = {"style": {"accent": "rebeccapurple"}}
    assert sms_accent(load(tmp_path, {**named, "scenes": {"t": sms_scene()}}), "t") == "#0f9d76"
    own = load(tmp_path, {**brand, "scenes": {"t": sms_scene(accent="#C00")}})
    assert sms_accent(own, "t") == "#cc0000"


def test_android_status_bar_is_the_darker_accent(tmp_path):
    sc = load(tmp_path, {"device": "phone", "scenes": {"a": REC, "t": sms_scene()}})
    assert sms_status(sc, "t") == ("#0d8564", "#fff")
    assert sms_status(sc, "a") is None


def test_sms_functions_reject_a_scene_without_sms(tmp_path):
    sc = load(tmp_path, {"device": "phone", "scenes": {"a": REC}})
    assert sms_status(sc, "a") is None and sms_status(sc, "nope") is None
    for fn in (sms_accent, sms_html):
        with pytest.raises(ValueError, match=re.escape("scene 'a' has no sms: key")):
            fn(sc, "a")


def test_ios_defaults(tmp_path):
    sc = load(tmp_path, {"style": {"accent": "#2563eb", "frame": {"theme": "dark"}},
                         "scenes": {"t": sms_scene(look="ios")}})
    assert sms_accent(sc, "t") == "#0a84ff"
    assert sms_status(sc, "t") == ("#e9e9ee", "#1c1c22")
    own = load(tmp_path, {"scenes": {"t": sms_scene(look="ios", accent="#34C759")}})
    assert sms_accent(own, "t") == "#34c759"


def test_sms_html_ios(tmp_path):
    page = sms_html(load(tmp_path, {"scenes": {"t": sms_scene(look="ios", name="taskboard")}}), "t")
    assert '<body class="ios"' in page and "--accent: #0a84ff" in page
    assert 'id="avatar"' in page and re.search(r'id="initial"[^>]*>T<', page)
    assert 'id="call"' not in page and 'id="menu"' not in page
    assert ">Text Message<" in page
    for banned in ("src=", "url(", "<script", "@import", "<link", "http:", "https:"):
        assert banned not in page


@pytest.mark.parametrize("name, initial", [
    ("Émile", "É"), ("مهام", "م"), ("  sam", "S"),
    ("\u200fمهام", "م"), ("\u200eדנה", "ד"), ("\ufeff\u200d sam", "S"),
    ("e\u0301mile", "E\u0301"), ("ßeta", "ß"),
])
def test_ios_initial(tmp_path, name, initial):
    page = sms_html(load(tmp_path, {"scenes": {"t": sms_scene(look="ios", name=name)}}), "t")
    assert re.search(rf'id="initial"[^>]*>{initial}<', page)


def test_every_bubble_has_a_hidden_twin_that_sizes_it(tmp_path):
    page = sms_html(load(tmp_path, {"scenes": {"t": sms_scene()}}), "t")
    assert page.count('class="fit"') == page.count('class="bubble"') == 2
    assert page.count('aria-hidden="true"') == 2


def test_android_tracking_skips_scripts_other_than_latin(tmp_path):
    # Review Focus: the tight tracking is for Inter's Latin only; a cursive run is left alone
    # even inside a bubble that starts with Latin letters (and so reads left to right).
    sc = load(tmp_path, {"scenes": {"t": sms_scene(
        name="مهام Team", messages=[{"them": "Hello مرحبا, Émile!"}])}})
    page = sms_html(sc, "t")
    assert 'Hello <span class="loose">مرحبا</span>, Émile!' in page
    assert '<span class="loose">مهام </span>Team' in page
    ios = sms_html(load(tmp_path, {"scenes": {"t": sms_scene(
        look="ios", messages=[{"them": "Hello مرحبا"}])}}), "t")
    assert "loose" not in ios.split("<body", 1)[1]


def test_sms_html_android(tmp_path):
    sc = load(tmp_path, {"scenes": {"t": sms_scene(time="Today 8:02 AM", messages=[
        {"them": "a"}, {"me": "b"}, {"me": "c"}, {"them": "d"}])}})
    page = sms_html(sc, "t")
    assert '<body class="android"' in page and "--accent: #0f9d76" in page
    assert "--bubble-max: 74%" in page
    assert re.findall(r'class="(msg [^"]*)"', page) == [
        "msg them group-start group-end", "msg me group-start", "msg me group-end",
        "msg them group-start group-end"]
    for text in ("Today 8:02 AM", "Taskboard", "Text message"):
        assert f">{text}<" in page
    assert all(f'id="{i}"' in page for i in ("appbar", "back", "call", "menu", "thread",
                                             "messages", "time", "composer", "field", "send"))
    for banned in ("src=", "url(", "<script", "@import", "<link", "http:", "https:"):
        assert banned not in page  # loads nothing (inline SVG has no xmlns URL)


def test_sms_html_options(tmp_path):
    def page(**sms):
        return sms_html(load(tmp_path, {"scenes": {"t": sms_scene(**sms)}}), "t")
    assert 'id="time"' not in page()
    assert ">Escribe<" in page(placeholder="Escribe")
    tablet = load(tmp_path, {"scenes": {"t": {**sms_scene(), "device": "tablet"}}})
    assert "--bubble-max: 60%" in sms_html(tablet, "t")


@pytest.mark.parametrize("look", ["android", "ios"])
def test_sms_html_escapes_every_text(tmp_path, look):  # Review Focus: markup-looking text
    evil = '<img src=x onerror=alert(1)>&"'
    sc = load(tmp_path, {"scenes": {"t": sms_scene(
        look=look, name=evil, time=evil, placeholder=evil,
        messages=[{"them": evil}, {"me": evil}])}})
    page = sms_html(sc, "t")
    assert "<img" not in page and "onerror=alert(1)>" not in page
    # name, time, placeholder, and each message twice (the bubble and its hidden twin)
    assert page.count(html.escape(evil)) == 7
    if look == "ios":  # the initial: the name's first character, escaped
        assert re.search(r'id="initial"[^>]*>&lt;<', page)


def test_sms_html_text_reads_in_its_own_direction(tmp_path):  # Review Focus: RTL
    data = {"languages": ["ar"], "scenes": {"t": sms_scene(
        name="مهام", messages=[{"them": "مرحبا"}, {"me": "OK"}])}}
    page = sms_html(load(tmp_path, data, lang="ar"), "t")
    assert '<html lang="ar">' in page
    assert page.count('dir="auto"') == 2 * 2 + 1 + 1  # 2 bubbles and twins, name, field


# --- the screen in Chromium (Task 2) ---------------------------------------------------------

import os  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

LOOKS = ["android", "ios"]
ACCENT = {"android": "rgb(15, 157, 118)", "ios": "rgb(10, 132, 255)"}
LONG = [{"them" if i % 2 else "me": f"Message number {i} " * (1 + i % 3)} for i in range(40)]
TABLET = {"devices": {"tablet": {"viewport": "1180x820"}}}  # landscape


def _executable():
    return os.environ.get("ANNAI_CHROMIUM") or None


def measure(sc, scene="t"):
    """Open the scene's screen at its page viewport (JavaScript on, only to measure) and
    return ``(page, close)``."""
    from playwright.sync_api import sync_playwright
    width, height = page_viewport(sc, scene)
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True, executable_path=_executable())
    page = browser.new_page(viewport={"width": width, "height": height})
    page.set_content(sms_html(sc, scene))

    def close():
        browser.close()
        pw.stop()
    return page, close


def box(page, sel):
    b = page.locator(sel).bounding_box()
    return b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]


def boxes(page, sel):
    return [box(page, f"{sel} >> nth={i}") for i in range(page.locator(sel).count())]


def style_of(page, sel, prop):
    return page.locator(sel).first.evaluate(f"e => getComputedStyle(e).{prop}")


def screen(tmp_path, look, device="phone", **sms):
    extra = TABLET if device == "tablet" else {}
    return load(tmp_path, {**extra, "scenes": {"t": {**sms_scene(look=look, **sms),
                                                      "device": device}}})


@pytest.mark.browser
@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("device", ["phone", "tablet"])
def test_long_conversation_is_bottom_anchored(tmp_path, look, device):
    sc = screen(tmp_path, look, device, messages=LONG)
    page, close = measure(sc)
    try:
        width, height = page_viewport(sc, "t")
        msgs = boxes(page, ".msg")
        composer, thread = box(page, "#composer"), box(page, "#thread")
        assert composer[1] - 80 <= msgs[-1][3] <= composer[1]
        assert msgs[0][3] <= thread[1]  # the oldest are cut off under the app bar
        assert 0 <= composer[0] and composer[2] <= width and composer[3] <= height
    finally:
        close()


@pytest.mark.browser
@pytest.mark.parametrize("look", LOOKS)
def test_short_conversation_starts_under_the_header(tmp_path, look):
    sc = screen(tmp_path, look)
    page, close = measure(sc)
    try:
        width = page_viewport(sc, "t")[0]
        first = box(page, ".msg >> nth=0")
        assert 0 <= first[1] - box(page, "#appbar")[3] <= 60
        assert all(b[0] < 40 for b in boxes(page, ".them .bubble"))
        assert all(b[2] > width - 40 for b in boxes(page, ".me .bubble"))
        header = {"android": ACCENT["android"], "ios": "rgb(233, 233, 238)"}[look]
        assert style_of(page, "#appbar", "backgroundColor") == header
        assert style_of(page, ".me .bubble", "backgroundColor") == ACCENT[look]
        assert style_of(page, ".me .bubble", "color") == "rgb(255, 255, 255)"
        if look == "ios":
            avatar = box(page, "#avatar")
            assert abs((avatar[0] + avatar[2]) / 2 - width / 2) <= 2
    finally:
        close()


@pytest.mark.browser
@pytest.mark.parametrize("look", LOOKS)
def test_bubbles_wrap_inside_the_screen(tmp_path, look):
    sc = screen(tmp_path, look, messages=[{"me": "https://taskboard.example/" + "x" * 200},
                                          {"them": "line one\nline two"}, {"them": "short"}])
    page, close = measure(sc)
    try:
        width = page_viewport(sc, "t")[0]
        bubbles = boxes(page, ".bubble")
        for b in bubbles:
            assert b[2] <= width - 10 and b[2] - b[0] <= 0.74 * width + 1
        fits = page.locator(".bubble").evaluate_all("""es => es.map(e => {
            const r = document.createRange(); r.selectNodeContents(e);
            const b = e.getBoundingClientRect(), s = getComputedStyle(e);
            const left = b.left + parseFloat(s.paddingLeft) - 0.5;
            const right = b.right - parseFloat(s.paddingRight) + 0.5;
            return [...r.getClientRects()].every(x => x.left >= left && x.right <= right);
        })""")
        assert fits == [True, True, True]  # the text wraps inside its bubble's padding
        two, short = bubbles[1], bubbles[2]
        assert (two[3] - two[1]) - (short[3] - short[1]) >= 16
    finally:
        close()


@pytest.mark.browser
@pytest.mark.parametrize("look", LOOKS)
def test_rtl_text_reads_right_to_left_on_its_side(tmp_path, look):
    sc = screen(tmp_path, look, messages=[{"them": "مرحبا بك في تاسكبورد"}, {"me": "שלום"}])
    page, close = measure(sc)
    try:
        width = page_viewport(sc, "t")[0]
        for sel in (".them .bubble", ".me .bubble"):
            assert style_of(page, sel, "direction") == "rtl"
        assert box(page, ".them .bubble")[0] < 40
        assert box(page, ".me .bubble")[2] > width - 40
    finally:
        close()


@pytest.mark.browser
@pytest.mark.parametrize("look", LOOKS)
def test_a_long_name_stays_on_one_line(tmp_path, look):
    sc = screen(tmp_path, look, name="Taskboard reminders for the facilities team " * 3)
    page, close = measure(sc)
    try:
        width = page_viewport(sc, "t")[0]
        name = box(page, "#name")
        size = float(style_of(page, "#name", "fontSize").removesuffix("px"))
        assert name[3] - name[1] <= 1.6 * size
        if look == "android":
            assert name[2] <= box(page, "#call")[0]
            for sel in ("#call", "#menu"):
                b = box(page, sel)
                assert 0 <= b[0] and b[2] <= width
        else:  # under the avatar, inside the header
            header = box(page, "#appbar")
            assert name[1] >= box(page, "#avatar")[3]
            assert header[0] <= name[0] and name[2] <= header[2] and name[3] <= header[3]
    finally:
        close()


LINES = """es => es.map(e => {
    const r = document.createRange(); r.selectNodeContents(e);
    const rs = [...r.getClientRects()].filter(x => x.width > 0);
    const s = getComputedStyle(e);
    return [e.getBoundingClientRect().width,
            Math.max(...rs.map(x => x.right)) - Math.min(...rs.map(x => x.left))
              + parseFloat(s.paddingLeft) + parseFloat(s.paddingRight),
            new Set(rs.map(x => Math.round(x.top))).size];
})"""


@pytest.mark.browser
@pytest.mark.parametrize("look", LOOKS)
def test_wrapped_bubbles_shrink_to_their_longest_line(tmp_path, look):
    text = "Sam Rivera. Reply REMIND to nudge them, or reply SNOOZE to wait."
    sc = screen(tmp_path, look, messages=[{"them": text}, {"me": text},
                                          {"them": "مرحبا بك في تاسكبورد " * 4}])
    page, close = measure(sc)
    try:
        width = page_viewport(sc, "t")[0]
        for bubble, fitted, lines in page.locator(".bubble").evaluate_all(LINES):
            assert lines >= 2  # it wraps
            assert abs(bubble - fitted) <= 1  # and hugs its longest line
        assert all(b[0] < 40 for b in boxes(page, ".them .bubble"))
        assert box(page, ".me .bubble")[2] > width - 40
        tops = [b[1] for b in boxes(page, ".bubble")]
        assert tops == sorted(tops)  # the twins hold the bubbles' places
    finally:
        close()


@pytest.mark.browser
def test_tracking_is_tight_for_latin_only(tmp_path):
    sc = screen(tmp_path, "android", messages=[{"them": "Hello مرحبا"}])
    page, close = measure(sc)
    try:
        assert style_of(page, ".bubble", "letterSpacing") != "normal"
        assert style_of(page, ".bubble .loose", "letterSpacing") == "normal"
    finally:
        close()
    page, close = measure(screen(tmp_path, "ios"))
    try:
        assert style_of(page, ".bubble", "letterSpacing") == "normal"
    finally:
        close()


@pytest.mark.browser
def test_ios_tails_on_the_last_bubble_of_each_group(tmp_path):
    sc = screen(tmp_path, "ios", messages=[{"them": "a"}, {"them": "b"}, {"me": "c"},
                                           {"me": "d"}])
    page, close = measure(sc)
    try:
        tails = page.locator(".bubble").evaluate_all(
            'es => es.map(e => getComputedStyle(e, "::after").content)')
        assert [t != "none" for t in tails] == [False, True, False, True]
        gaps = [b[1] - a[3] for a, b in zip(boxes(page, ".bubble"), boxes(page, ".bubble")[1:])]
        assert [round(g) for g in gaps] == [2, 10, 2]
    finally:
        close()


@pytest.mark.browser
def test_offline_render_paints_the_app_bar_and_the_page(tmp_path):
    from PIL import Image

    from annai.render import RenderJob, render_all
    sc = load(tmp_path, {"scenes": {"t": sms_scene()}})
    job = RenderJob(html=sms_html(sc, "t"), file=None, viewport=(390, 816), element=None,
                    transparent=False, offline=True, label="scene t")
    png = render_all([job], tmp_path / "cache", _executable())[job]
    with Image.open(png) as img:
        rgb = img.convert("RGB")
        assert max(abs(a - b) for a, b in zip(rgb.getpixel((195, 10)), (15, 157, 118))) <= 12
        assert min(rgb.getpixel((195, 400))) >= 255 - 12


def _decode_at(path, t, size):
    import imageio_ffmpeg
    import numpy as np
    w, h = size
    proc = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True)
    return np.frombuffer(proc.stdout, np.uint8).reshape(h, w, 3)


def _bars(sc, name, out, size):
    """The frame at 0.5 s and the colours of the status bar's and the app bar's centres."""
    from annai.builder import scene_geometry
    from annai.settings import effective_settings
    from annai.stage import layout
    video = layout(effective_settings(sc), sc.viewport, effective_settings(sc).output.scale)
    g = scene_geometry(sc, name, effective_settings(sc, name), video)
    f = _decode_at(out, 0.5, size)
    x, y, w, h = g.content
    return f, f[y - g.bar // 2, x + w // 2], f[y + 6, x + w // 2]


def _near(px, rgb, tol=12):
    return abs(px.astype(int) - rgb).max() <= tol


@pytest.mark.browser
def test_demo_text_alert_builds(tmp_path):
    from PIL import Image

    from annai.builder import build
    demo = yaml.safe_load((Path(__file__).parents[1] / "examples" / "demo" / "devices.yaml")
                          .read_text())
    path = tmp_path / "d.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "1280x720",
        "output": {"scale": 2, "size": "1080p"},
        "style": {"accent": "#0f9d76", "frame": {"window": "browser", "theme": "dark"}},
        "scenes": {"text_alert": demo["scenes"]["text_alert"]}}, sort_keys=False))
    sc = load_scenario(path)
    out = build(sc)
    frame, bar, app = _bars(sc, "text_alert", out, (1920, 1080))
    assert _near(bar, (0x0d, 0x85, 0x64)) and _near(app, (0x0f, 0x9d, 0x76))
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame).save(keep / "text_alert.png")


@pytest.mark.browser
def test_demo_text_alert_ios_builds(tmp_path):
    from PIL import Image

    from annai.builder import build
    demo = yaml.safe_load((Path(__file__).parents[1] / "examples" / "demo" / "devices.yaml")
                          .read_text())
    path = tmp_path / "d.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://127.0.0.1:9", "viewport": "1280x720",
        "output": {"scale": 2, "size": "1080p"},
        "style": {"accent": "#0f9d76", "frame": {"window": "browser", "theme": "dark"}},
        "scenes": {"text_alert_ios": demo["scenes"]["text_alert_ios"]}}, sort_keys=False))
    sc = load_scenario(path)
    out = build(sc)
    frame, bar, header = _bars(sc, "text_alert_ios", out, (1920, 1080))
    assert _near(bar, (0xe9, 0xe9, 0xee)) and _near(header, (0xe9, 0xe9, 0xee))
    keep = Path(os.environ.get("ANNAI_STAGE_SAMPLES", tmp_path))
    keep.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame).save(keep / "text_alert_ios.png")


def test_ios_initial_only_invisible():
    from annai.sms import _initial
    assert _initial("\u200f \u200e") == ""
    assert _initial("") == ""

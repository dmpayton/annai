import shutil
from pathlib import Path

import pytest
import yaml

from annai.models import Locator, ScenarioError, load_scenario

FIXTURES = Path(__file__).parent / "fixtures"



def touch_stills(root, scenes):
    """Stills must exist at load: create an empty placeholder for any that does not."""
    for raw in (scenes or {}).values():
        if isinstance(raw, dict) and isinstance(raw.get("still"), str):
            path = root / raw["still"]
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

def make_scenario(tmp_path, scenes, *, bases=False, **extra):
    """A plain scenario (``base_url`` written in it), or with ``bases`` one extending
    ``shared/base.yaml`` (just ``base_url`` until a test rewrites it)."""
    touch_stills(tmp_path, scenes)
    (tmp_path / "shared").mkdir(exist_ok=True)
    (tmp_path / "shared" / "base.yaml").write_text("base_url: http://x\n")
    head = {"extends": "shared/base.yaml"} if bases else {"base_url": "http://x"}
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({**head, "scenes": scenes, **extra}))
    return path


def test_load_fixture_scenario():
    sc = load_scenario(FIXTURES / "tour.yaml")
    assert sc.name == "tour"
    assert sc.viewport == (1920, 1080)
    assert list(sc.scenes) == ["overview", "calendar", "email"]
    assert sc.site.base_url == "http://localhost:8000"
    assert sc.site.auth_hook == (FIXTURES / "shared" / "auth.py").resolve()
    assert effective_style(sc).caption_font == "Inter"
    assert effective_style(sc).logo == (FIXTURES / "shared" / "logo.svg").resolve()
    assert sc.site.blur == [".api-key"]
    names = sc.ordered_scene_names()
    assert names == ["_intro", "overview", "calendar", "email", "_outro"]
    first = sc.scenes["overview"].steps
    assert (first[0].verb, first[0].arg, first[0].hold) == ("caption", "Everything due.", 3.0)
    assert first[1].verb == "hover"
    assert first[1].arg == Locator(css=".item", nth="40%")


def test_viewport_parsed(tmp_path):
    path = make_scenario(tmp_path, {"a": {"still": "x.png"}}, viewport="1280x720")
    assert load_scenario(path).viewport == (1280, 720)


def test_bare_string_locator_is_css():
    loc = Locator.model_validate(".foo")
    assert loc.css == ".foo"
    assert Locator.model_validate({"text": "Hi", "nth": 2}).nth == 2
    with pytest.raises(ValueError):
        Locator.model_validate({"css": "a", "nth": "lots"})


def test_unknown_verb_error_names_scene_step_key(tmp_path):
    path = make_scenario(
        tmp_path, {"calendar": {"start": "/", "steps": [{"click": "a"}, {"clik": "b"}]}}
    )
    with pytest.raises(ScenarioError) as err:
        load_scenario(path)
    msg = str(err.value)
    assert "calendar" in msg and "step 2" in msg and "clik" in msg


def test_two_verbs_in_one_step_rejected(tmp_path):
    path = make_scenario(tmp_path, {"s": {"steps": [{"click": "a", "hover": "b"}]}})
    with pytest.raises(ScenarioError, match="step 1"):
        load_scenario(path)


def test_caption_and_hold_as_modifiers(tmp_path):
    path = make_scenario(
        tmp_path,
        {"s": {"steps": [{"click": "a", "caption": "hi", "hold": "500ms"}, {"hold": "2s"}]}},
    )
    click, hold = load_scenario(path).scenes["s"].steps
    assert (click.verb, click.caption, click.hold) == ("click", "hi", 0.5)
    assert (hold.verb, hold.arg, hold.hold) == ("hold", 2.0, None)


def test_scene_with_still_and_steps_rejected(tmp_path):
    path = make_scenario(tmp_path, {"both": {"still": "a.png", "steps": [{"hold": 1}]}})
    with pytest.raises(ScenarioError, match="both"):
        load_scenario(path)


def test_scene_with_neither_rejected(tmp_path):
    path = make_scenario(tmp_path, {"empty": {"start": "/"}})
    with pytest.raises(ScenarioError, match="empty"):
        load_scenario(path)


def test_paths_resolve_against_scenario_dir(tmp_path, monkeypatch):
    shutil.copytree(FIXTURES, tmp_path / "fx")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    sc = load_scenario(tmp_path / "fx" / "tour.yaml")
    fx = (tmp_path / "fx").resolve()
    assert sc.root == fx
    assert sc.scenes["calendar"].setup == fx / "steps" / "setup.py"
    assert sc.scenes["email"].still == fx / "emails" / "reminder.html"
    assert sc.scenes["email"].still.is_absolute()


def test_reserved_scene_names_rejected(tmp_path):
    path = make_scenario(tmp_path, {"_intro": {"still": "a.png"}})
    with pytest.raises(ScenarioError, match="_intro"):
        load_scenario(path)


def test_missing_base_file_is_error(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("extends: nope.yaml\nscenes: {a: {still: x.png}}\n")
    with pytest.raises(ScenarioError, match="nope"):
        load_scenario(path)


def test_locator_needs_exactly_one_strategy():
    assert Locator.model_validate({"role": "button", "name": "Go"}).name == "Go"
    for bad in ({}, {"text": "a", "css": "b"}, {"name": "x", "css": "b"}):
        with pytest.raises(ValueError):
            Locator.model_validate(bad)


def test_step_locators_validated_at_load(tmp_path):
    path = make_scenario(tmp_path, {"s": {"steps": [
        {"click": {"text": "Go"}},
        {"fill": {"css": "#t", "value": "hi"}},
        {"drag": {"from": ".a", "to": ".b", "within": ".w"}},
    ]}})
    click, fill, drag = load_scenario(path).scenes["s"].steps
    assert click.arg == Locator(text="Go")
    assert fill.arg == {"locator": Locator(css="#t"), "value": "hi"}
    assert drag.arg["from"].css == ".a" and drag.arg["within"].css == ".w"


@pytest.mark.parametrize("step,key", [
    ({"click": {"text": "a", "css": "b"}}, "'click'"),
    ({"hover": {}}, "'hover'"),
    ({"fill": {"css": "#t"}}, "'fill'"),
    ({"drag": {"from": ".a"}}, "'drag'"),
    ({"drag": {"from": ".a", "to": {"nth": 1}}}, "drag.to"),
])
def test_bad_locator_error_names_scene_step_key(tmp_path, step, key):
    path = make_scenario(tmp_path, {"sc": {"steps": [{"hold": 1}, step]}})
    with pytest.raises(ScenarioError) as err:
        load_scenario(path)
    assert "'sc'" in str(err.value) and "step 2" in str(err.value) and key in str(err.value)


def test_run_path_resolved_against_scenario_dir(tmp_path, monkeypatch):
    path = make_scenario(tmp_path, {"s": {"steps": [{"run": "./steps/x.py"}]}})
    monkeypatch.chdir(tmp_path.parent)
    arg = load_scenario(path).scenes["s"].steps[0].arg
    assert arg == (tmp_path / "steps" / "x.py").resolve()


def test_steps_must_be_a_list(tmp_path):
    path = make_scenario(tmp_path, {"s": {"steps": {"click": "a"}}})
    with pytest.raises(ScenarioError, match="'s'.*list"):
        load_scenario(path)


@pytest.mark.parametrize("key", ["auth", "browser", "style"])
def test_base_sections_must_be_mappings(tmp_path, key):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, bases=True)
    (tmp_path / "shared" / "base.yaml").write_text(f"base_url: http://x\n{key}: nope\n")
    with pytest.raises(ScenarioError, match=key):
        load_scenario(path)


def test_unknown_scenario_key_rejected(tmp_path):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, blurr=[".x"])
    with pytest.raises(ScenarioError, match=r"t\.yaml.*unknown key 'blurr'"):
        load_scenario(path)


@pytest.mark.parametrize("extra, key, where", [
    ("blurr: ['.x']\n", "blurr", r"base file .*base\.yaml"),
    # nested keys are checked after the merge: the scenario "with bases"
    ("auth: {hook: a.py, token: x}\n", "auth.token", r"t\.yaml \(with bases\)"),
    ("browser: {exe: /x}\n", "browser.exe", r"t\.yaml \(with bases\)"),
    ("style: {colour: red}\n", "style.colour", r"t\.yaml \(with bases\)"),
])
def test_unknown_base_key_rejected(tmp_path, extra, key, where):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, bases=True)
    (tmp_path / "shared" / "base.yaml").write_text(f"base_url: http://x\n{extra}")
    with pytest.raises(ScenarioError, match=rf"{where}: unknown key '{key}'"):
        load_scenario(path)


def test_known_base_keys_accepted(tmp_path):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, bases=True, title="T", blur=[],
                         viewport="640x360", intro={"card": "I"}, outro={"card": "O"})
    (tmp_path / "shared" / "l.svg").write_text("<svg/>")
    (tmp_path / "shared" / "base.yaml").write_text(
        "base_url: http://x\nauth: {hook: a.py}\nbrowser: {executable: /c}\n"
        "style: {caption_font: Inter, accent: red, logo: l.svg}\nblur: []\n")
    assert effective_style(load_scenario(path)).accent == "red"


@pytest.mark.parametrize("name", [".hidden", "a/b", "-x", "a b", ""])
def test_bad_scene_name_rejected(tmp_path, name):
    path = make_scenario(tmp_path, {name: {"still": "a.png"}})
    with pytest.raises(ScenarioError, match="scene .*name"):
        load_scenario(path)


@pytest.mark.parametrize("name", ["a", "_x", "a.b-c_1", "1st"])
def test_good_scene_names_accepted(tmp_path, name):
    assert name in load_scenario(make_scenario(tmp_path, {name: {"still": "a.png"}})).scenes


@pytest.mark.parametrize("viewport", ["0x360", "640x0", "641x360", "640x361"])
def test_bad_viewport_rejected(tmp_path, viewport):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, viewport=viewport)
    with pytest.raises(ScenarioError, match="viewport"):
        load_scenario(path)


@pytest.mark.parametrize("within", [{}, None, ""])
def test_drag_empty_within_rejected(tmp_path, within):
    path = make_scenario(tmp_path, {"s": {"steps": [
        {"drag": {"from": "a", "to": "b", "within": within}}]}})
    with pytest.raises(ScenarioError, match="'s', step 1.*drag.within"):
        load_scenario(path)


@pytest.mark.parametrize("raw", [{"highlight": ""}, {"highlight": None}, {"highlight": "  "}])
def test_highlight_empty_clears(tmp_path, raw):
    step = load_scenario(make_scenario(tmp_path, {"s": {"steps": [{"hold": 1}, raw]}})).scenes["s"].steps[1]
    assert (step.verb, step.arg) == ("highlight", None)


@pytest.mark.parametrize("verb,value,message", [
    ("scroll", "100", "key 'scroll': must be a number of pixels"),
    ("scroll", True, "key 'scroll': must be a number of pixels"),
    ("scroll", None, "key 'scroll': must be a number of pixels"),
    ("go", "", "key 'go': must be a path or URL"),
    ("go", None, "key 'go': must be a path or URL"),
    ("go", 5, "key 'go': must be a path or URL"),
    ("screenshot", "", "key 'screenshot': must be a name"),
    ("screenshot", None, "key 'screenshot': must be a name"),
    ("screenshot", ["a"], "key 'screenshot': must be a name"),
])
def test_bad_step_values_rejected(tmp_path, verb, value, message):
    path = make_scenario(tmp_path, {"s": {"steps": [{"hold": 1}, {verb: value}]}})
    with pytest.raises(ScenarioError, match=r"scene 's', step 2: " + message):
        load_scenario(path)


def test_valid_scroll_go_screenshot(tmp_path):
    steps = load_scenario(make_scenario(tmp_path, {"s": {"steps": [
        {"scroll": 0}, {"scroll": 12.5}, {"go": "/x"}, {"screenshot": "shot"}]}})).scenes["s"].steps
    assert [s.arg for s in steps] == [0, 12.5, "/x", "shot"]


def test_scene_caption_must_be_string(tmp_path):
    path = make_scenario(tmp_path, {"x": {"steps": [{"hold": 1}], "caption": 5}})
    with pytest.raises(ScenarioError, match=r"scene 'x': key 'caption': must be a string"):
        load_scenario(path)


def test_scene_bad_hold_names_key(tmp_path):
    path = make_scenario(tmp_path, {"x": {"steps": [{"hold": 1}], "hold": "soon"}})
    with pytest.raises(ScenarioError, match=r"scene 'x': key 'hold': "):
        load_scenario(path)


@pytest.mark.parametrize("key,value", [("start", "/"), ("setup", "s.py")])
def test_still_scene_rejects_start_and_setup(tmp_path, key, value):
    path = make_scenario(tmp_path, {"x": {"still": "a.png", key: value}})
    with pytest.raises(ScenarioError, match=rf"scene 'x': '{key}' is not allowed on a still scene"):
        load_scenario(path)


def test_steps_scene_keeps_caption_and_hold(tmp_path):
    scene = load_scenario(make_scenario(
        tmp_path, {"x": {"steps": [{"hold": 1}], "caption": "Hi", "hold": "2s"}})).scenes["x"]
    assert (scene.caption, scene.hold) == ("Hi", 2.0)


@pytest.mark.parametrize("value", [".inf", "-.inf", ".nan"])
def test_scroll_rejects_non_finite(tmp_path, value):
    path = make_scenario(tmp_path, {"s": {"steps": [{"hold": 1}]}})
    path.write_text(path.read_text().replace("- hold: 1", f"- scroll: {value}"))
    with pytest.raises(ScenarioError, match="key 'scroll': must be a number of pixels"):
        load_scenario(path)


# --- scenario style and card styling (Task 8b) --------------------------------

from annai.models import Card, Style, effective_style  # noqa: E402


def styled(tmp_path, base_style=None, **extra):
    """Write a scenario with one still scene plus ``extra`` top-level keys, extending
    ``shared/base.yaml`` (with ``base_style`` as its style)."""
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, bases=base_style is not None,
                         **extra)
    if base_style is not None:
        (tmp_path / "shared" / "base.yaml").write_text(
            yaml.safe_dump({"base_url": "http://x", "style": base_style}))
    return path


def test_effective_style_scenario_overrides_base_per_key(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "logo.svg").write_text("<svg/>")
    path = styled(tmp_path, {"accent": "#111111", "caption_font": "Inter", "logo": "logo.svg"},
                  style={"accent": "#222222"})
    sc = load_scenario(path)
    eff = effective_style(sc)
    assert eff.accent == "#222222"
    assert eff.caption_font == "Inter"
    assert eff.logo == (tmp_path / "shared" / "logo.svg").resolve()
    assert eff.card_template is None


def test_scenario_style_paths_resolve_against_scenario_dir(tmp_path):
    (tmp_path / "brand").mkdir()
    (tmp_path / "brand" / "l.png").write_bytes(b"x")
    (tmp_path / "brand" / "card.html").write_text("<h1>{{title}}</h1>{{logo}}")
    sc = load_scenario(styled(tmp_path, style={"logo": "brand/l.png", "card_template": "brand/card.html"}))
    assert sc.style.logo == tmp_path / "brand" / "l.png"
    assert sc.style.card_template == tmp_path / "brand" / "card.html"


def test_base_style_accepts_card_template(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "c.html").write_text("{{title}}")
    sc = load_scenario(styled(tmp_path, {"card_template": "c.html"}))
    assert effective_style(sc).card_template == tmp_path / "shared" / "c.html"


def test_scenario_style_logo_false_hides_base_logo(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "logo.svg").write_text("<svg/>")
    sc = load_scenario(styled(tmp_path, {"logo": "logo.svg"}, style={"logo": False}))
    assert effective_style(sc).logo is False


def test_card_fields_load(tmp_path):
    (tmp_path / "bg.png").write_bytes(b"x")
    (tmp_path / "l.svg").write_text("<svg/>")
    sc = load_scenario(styled(tmp_path, intro={
        "card": "Hi", "subtitle": "S", "accent": "#e11d48", "background": "bg.png",
        "text_color": "#000", "font": "Georgia", "logo": "l.svg", "hold": "1.5s"},
        outro={"card": "Bye", "logo": False, "background": "#112233"}))
    assert sc.intro == Card(card="Hi", subtitle="S", accent="#e11d48",
                            background=str(tmp_path / "bg.png"), text_color="#000",
                            font="Georgia", logo=tmp_path / "l.svg", hold=1.5)
    assert sc.outro.logo is False and sc.outro.background == "#112233"


def test_html_card_loads(tmp_path):
    (tmp_path / "page.html").write_text("<body>x</body>")
    sc = load_scenario(styled(tmp_path, intro={"html": "page.html", "hold": 2}))
    assert sc.intro.html == tmp_path / "page.html" and sc.intro.card is None and sc.intro.hold == 2.0


@pytest.mark.parametrize("value,image", [
    ("#112233", False), ("red", False), ("rgb(1, 2, 3)", False), ("rgb(1 2 3 / 50%)", False),
    ("bg.png", True), ("BG.JPG", True), ("x.webp", True), ("x.svg", True), ("x.gif", True),
    ("x.jpeg", True), ("img/bg", True), ("/abs/path/bg", True),
])
def test_background_image_or_colour(value, image):
    from annai.models import is_image_background
    assert is_image_background(value) is image


@pytest.mark.parametrize("card,match", [
    ({"html": "p.html", "card": "T"}, r"intro: 'html' cannot be combined with 'card' or 'subtitle'"),
    ({"html": "p.html", "subtitle": "S"}, r"intro: 'html' cannot be combined with 'card' or 'subtitle'"),
    ({"subtitle": "S"}, r"intro: needs either 'card' or 'html'"),
    ({"card": "T", "hold": 0}, r"intro: key 'hold': "),
    ({"card": "T", "hold": "abc"}, r"intro: key 'hold': "),
    ({"card": "T", "bogus": 1}, r"intro: unknown key 'bogus'"),
    ({"card": "T", "accent": "red;}"}, r"intro: key 'accent': invalid colour 'red;}'"),
    ({"card": "T", "text_color": "url(x)"}, r"intro: key 'text_color': invalid colour 'url\(x\)'"),
    ({"card": "T", "background": "#12;}"}, r"intro: key 'background': not a colour, and file not found"),
    ({"card": "T", "font": "a;}</style>"}, r"intro: key 'font': invalid font"),
    ({"card": "T", "logo": True}, r"intro: key 'logo': must be a path or false"),
    ({"card": "T", "logo": "nope.svg"}, r"intro: key 'logo': file not found: .*nope\.svg"),
    ({"card": "T", "background": "nope.png"}, r"intro: key 'background': not a colour, and file not found: .*nope\.png"),
    ({"html": "nope.html"}, r"intro: key 'html': file not found: .*nope\.html"),
    ("just text", r"intro: must be a mapping"),
])
def test_bad_card_rejected(tmp_path, card, match):
    (tmp_path / "p.html").write_text("x")
    with pytest.raises(ScenarioError, match=match):
        load_scenario(styled(tmp_path, intro=card))


def test_bad_outro_names_outro(tmp_path):
    with pytest.raises(ScenarioError, match=r"outro: key 'accent': invalid colour"):
        load_scenario(styled(tmp_path, outro={"card": "T", "accent": "x;y"}))


@pytest.mark.parametrize("style,match", [
    ({"bogus": 1}, r"unknown key 'style\.bogus'"),
    ({"logo": "nope.svg"}, r"style: key 'logo': file not found: .*nope\.svg"),
    ({"logo": True}, r"style: key 'logo': must be a path or false"),
    ({"card_template": "nope.html"}, r"style: key 'card_template': file not found: .*nope\.html"),
    ({"accent": "red;}"}, r"style: key 'accent': invalid colour 'red;}'"),
    ({"caption_font": "a;}"}, r"style: key 'caption_font': invalid font"),
    ("red", r"'style' must be a mapping"),
])
def test_bad_scenario_style_rejected(tmp_path, style, match):
    with pytest.raises(ScenarioError, match=match):
        load_scenario(styled(tmp_path, style=style))


def test_bad_base_style_rejected(tmp_path):
    with pytest.raises(ScenarioError, match=r"^scenario .*t\.yaml \(with bases\): style: key 'accent': invalid colour"):
        load_scenario(styled(tmp_path, {"accent": "url(x)"}))
    with pytest.raises(ScenarioError,
                       match=r"^scenario .*t\.yaml \(with bases\): style: key 'logo': file not found: .*shared/missing"):
        load_scenario(styled(tmp_path, {"logo": "missing.svg"}))


def test_card_template_unknown_placeholder_rejected(tmp_path):
    (tmp_path / "t.html").write_text("<h1>{{title}}</h1>{{nope}}")
    with pytest.raises(ScenarioError, match=r"style: key 'card_template': unknown placeholder '\{\{nope\}\}'"):
        load_scenario(styled(tmp_path, style={"card_template": "t.html"}))


def test_card_template_all_placeholders_accepted(tmp_path):
    names = "title subtitle accent background text_color font logo width height".split()
    (tmp_path / "t.html").write_text("".join(f"{{{{{n}}}}}" for n in names))
    assert load_scenario(styled(tmp_path, style={"card_template": "t.html"})).style.card_template


def test_background_colour_first(tmp_path):
    """A value that is a valid colour is a colour, even with '/'; else an image path, suffix or not."""
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "bg").write_bytes(b"x")
    sc = load_scenario(styled(tmp_path, intro={"card": "T", "background": "rgb(1 2 3 / 50%)"},
                              outro={"card": "U", "background": "img/bg"}))
    assert sc.intro.background == "rgb(1 2 3 / 50%)"
    assert sc.outro.background == str(tmp_path / "img" / "bg")


@pytest.mark.parametrize("key,value", [
    ("accent", "#123456"), ("background", "#123456"), ("text_color", "#fff"),
    ("font", "Georgia"), ("logo", False),
])
def test_html_card_rejects_styling_keys(tmp_path, key, value):
    (tmp_path / "p.html").write_text("x")
    with pytest.raises(ScenarioError, match=rf"intro: key '{key}' cannot be combined with 'html'"):
        load_scenario(styled(tmp_path, intro={"html": "p.html", key: value}))


def test_card_template_placeholders_allow_inner_spaces(tmp_path):
    (tmp_path / "ok.html").write_text("{{ title }}{{subtitle }}")
    assert load_scenario(styled(tmp_path, style={"card_template": "ok.html"})).style.card_template
    (tmp_path / "bad.html").write_text("{{ title }}{{  nope }}")
    with pytest.raises(ScenarioError, match=r"unknown placeholder '\{\{nope\}\}'"):
        load_scenario(styled(tmp_path, style={"card_template": "bad.html"}))


# --- final review: still file checked at load, still hold > 0 -------------------


def test_missing_still_is_load_error_naming_key(tmp_path):
    path = make_scenario(tmp_path, {"x": {"still": "nope.svg"}})
    (tmp_path / "nope.svg").unlink()
    with pytest.raises(ScenarioError, match=r"scene 'x': key 'still': file not found: .*nope\.svg"):
        load_scenario(path)


@pytest.mark.parametrize("hold", [0, "0s"])
def test_still_hold_must_be_positive(tmp_path, hold):
    path = make_scenario(tmp_path, {"x": {"still": "a.png", "hold": hold}})
    with pytest.raises(ScenarioError, match=r"scene 'x': key 'hold': must be greater than 0"):
        load_scenario(path)


def test_steps_scene_hold_zero_still_allowed(tmp_path):
    scene = load_scenario(make_scenario(
        tmp_path, {"x": {"steps": [{"hold": 1}], "hold": 0}})).scenes["x"]
    assert scene.hold == 0


# --- settings blocks (customization Task 2) -----------------------------------------------

def test_timing_block_parsed_into_settings(tmp_path):
    sc = load_scenario(make_scenario(tmp_path, {"a": {"still": "x.png"}},
                                     timing={"fade": "0.6s", "glide_speed": 1200}))
    assert sc.settings == {"timing": {"fade": 0.6, "glide_speed": 1200.0}}
    assert sc.scenes["a"].style == {}


def test_base_timing_block_parsed(tmp_path):
    path = make_scenario(tmp_path, {"a": {"still": "x.png"}}, bases=True)
    (tmp_path / "shared" / "base.yaml").write_text(
        yaml.safe_dump({"base_url": "http://x", "timing": {"settle": "1s"}}))
    assert load_scenario(path).settings == {"timing": {"settle": 1.0}}


@pytest.mark.parametrize("extra,match", [
    ({"timing": {"glide_speed": 0}}, r"^scenario .*: timing: key 'glide_speed': must be greater than 0, got 0$"),
    ({"timing": {"bogus": 1}}, r"^scenario .*t\.yaml: unknown key 'timing\.bogus'$"),
    ({"output": {"bogus": 1}}, r"^scenario .*t\.yaml: unknown key 'output\.bogus'$"),
    ({"audio": {"volume": 1}}, r"^scenario .*t\.yaml: unknown key 'audio\.volume'$"),
    ({"timing": 5}, r"^scenario .*t\.yaml: 'timing' must be a mapping$"),
    ({"style": {"cursor": {"colour": "red"}}}, r"^scenario .*: style: unknown key 'cursor\.colour'$"),
    ({"style": {"cursor": "big"}}, r"^scenario .*: style: key 'cursor': must be a mapping$"),
])
def test_bad_settings_blocks_rejected(tmp_path, extra, match):
    with pytest.raises(ScenarioError, match=match):
        load_scenario(make_scenario(tmp_path, {"a": {"still": "x.png"}}, **extra))


@pytest.mark.parametrize("base,match", [
    # a base's blocks are checked after the merge: the scenario "with bases"
    ({"timing": {"fade": "5s"}}, r"^scenario .*t\.yaml \(with bases\): timing: key 'fade': must be a number from 0 to 2"),
    ({"timing": {"bogus": 1}}, r"t\.yaml \(with bases\): unknown key 'timing\.bogus'$"),
    ({"output": {"bogus": 4}}, r"t\.yaml \(with bases\): unknown key 'output\.bogus'$"),
    ({"style": {"zoom": {"speed": 2}}}, r"^scenario .*t\.yaml \(with bases\): style: unknown key 'zoom\.speed'$"),
])
def test_bad_base_settings_blocks_rejected(tmp_path, base, match):
    path = make_scenario(tmp_path, {"a": {"still": "x.png"}}, bases=True)
    (tmp_path / "shared" / "base.yaml").write_text(yaml.safe_dump({"base_url": "http://x", **base}))
    with pytest.raises(ScenarioError, match=match):
        load_scenario(path)


def test_null_blocks_are_unset(tmp_path):
    sc = load_scenario(make_scenario(tmp_path, {"a": {"still": "x.png", "style": None}},
                                     timing=None, output=None, audio={}))
    assert sc.settings == {} and sc.scenes["a"].style == {}


@pytest.mark.parametrize("style,match", [
    ({"frame": {}}, r"^scenario .*: scene 'a': style: key 'frame' is not allowed in a scene$"),
    ({"accent": "red"}, r"^scenario .*: scene 'a': style: key 'accent' is not allowed in a scene$"),
    ({"bogus": {}}, r"^scenario .*: scene 'a': style: unknown key 'bogus'$"),
    ({"cursor": {"bogus": 2}}, r"^scenario .*: scene 'a': style: unknown key 'cursor\.bogus'$"),
    ("dot", r"^scenario .*: scene 'a': 'style' must be a mapping$"),
])
def test_scene_style_restricted(tmp_path, style, match):
    with pytest.raises(ScenarioError, match=match):
        load_scenario(make_scenario(tmp_path, {"a": {"still": "x.png", "style": style}}))


def test_scene_style_allowed_blocks_accepted(tmp_path):
    sc = load_scenario(make_scenario(
        tmp_path, {"a": {"steps": [{"go": "/"}], "style": {"cursor": {}, "zoom": None}}}))
    assert sc.scenes["a"].style == {}


# --- zoom: step key and verb -------------------------------------------------------------

def _steps(tmp_path, steps, **extra):
    return load_scenario(make_scenario(tmp_path, {"a": {"steps": steps}}, **extra)).scenes["a"].steps


def test_zoom_is_a_modifier_on_any_verb_and_on_caption_and_hold_steps(tmp_path):
    click, caption, hold, both = _steps(tmp_path, [
        {"click": "a", "zoom": 2},
        {"caption": "x", "zoom": 1.5},
        {"hold": "1s", "zoom": "out"},
        {"caption": "y", "hold": "1s", "zoom": 2},
    ])
    assert (click.verb, click.zoom) == ("click", 2.0)
    assert (caption.verb, caption.arg, caption.zoom) == ("caption", "x", 1.5)
    assert (hold.verb, hold.arg, hold.zoom) == ("hold", 1.0, "out")
    assert (both.verb, both.arg, both.hold, both.zoom) == ("caption", "y", 1.0, 2.0)


def test_bare_zoom_is_the_verb(tmp_path):
    two, out = _steps(tmp_path, [{"zoom": 2}, {"zoom": "out"}])
    assert (two.verb, two.arg, two.zoom) == ("zoom", 2.0, None)
    assert (out.verb, out.arg) == ("zoom", "out")


def test_zoom_one_means_out(tmp_path):
    verb, mod = _steps(tmp_path, [{"zoom": 1}, {"click": "a", "zoom": 1.0}])
    assert verb.arg == "out" and mod.zoom == "out"


def test_no_zoom_key_leaves_zoom_unset(tmp_path):
    (click,) = _steps(tmp_path, [{"click": "a"}])
    assert click.zoom is None


@pytest.mark.parametrize("value", ["big", True, False, 0.5, 5, -2, None, [2], "2"])
@pytest.mark.parametrize("modifier", [False, True])
def test_bad_zoom_values_rejected(tmp_path, value, modifier):
    step = {"click": "a", "zoom": value} if modifier else {"zoom": value}
    with pytest.raises(ScenarioError) as info:
        _steps(tmp_path, [{"go": "/"}, step])
    assert str(info.value).endswith(f"scene 'a', step 2: key 'zoom': must be a number from 1 "
                                    f"to 4 or 'out', got {value!r}")


def test_zoom_above_the_scenes_max_scale_rejected(tmp_path):
    path = make_scenario(tmp_path, {"add": {"steps": [{"go": "/"}, {"click": "a", "zoom": 3}],
                                            "style": {"zoom": {"max_scale": 2.5}}}})
    with pytest.raises(ScenarioError) as info:
        load_scenario(path)
    assert str(info.value).endswith("scene 'add', step 2: key 'zoom': must be a number from 1 to 2.5 or 'out', got 3")


def test_zoom_verb_above_the_default_max_scale_rejected(tmp_path):
    path = make_scenario(tmp_path, {"add": {"steps": [{"go": "/"}, {"zoom": 2.6}]}})
    with pytest.raises(ScenarioError, match=r"^scenario .*: scene 'add', step 2: key 'zoom': must be a number from 1 "
                                            r"to 2\.5 or 'out', got 2\.6$"):
        load_scenario(path)


def test_zoom_up_to_a_raised_max_scale_accepted(tmp_path):
    steps = _steps(tmp_path, [{"zoom": 4}, {"click": "a", "zoom": 3.5}],
                   style={"zoom": {"max_scale": 4}})
    assert [steps[0].arg, steps[1].zoom] == [4.0, 3.5]


# --- voice ------------------------------------------------------------------------------------

def test_scene_and_card_voice_file_resolves_against_the_scenario(tmp_path):
    (tmp_path / "vo").mkdir()
    (tmp_path / "vo" / "a.wav").write_bytes(b"x")
    (tmp_path / "vo" / "intro.wav").write_bytes(b"x")
    sc = load_scenario(make_scenario(
        tmp_path, {"a": {"steps": [{"go": "/"}], "voice": "vo/a.wav"},
                   "b": {"still": "b.png", "voice": False}, "c": {"steps": [{"go": "/"}]}},
        intro={"card": "Hi", "voice": "vo/intro.wav"}))
    assert sc.scenes["a"].voice == (tmp_path / "vo" / "a.wav").resolve()
    assert sc.scenes["b"].voice is False
    assert sc.scenes["c"].voice is None
    assert sc.intro.voice == (tmp_path / "vo" / "intro.wav").resolve()


def test_a_file_named_captions_is_written_dot_slash(tmp_path):
    (tmp_path / "captions").write_bytes(b"x")
    sc = load_scenario(make_scenario(tmp_path, {"a": {"steps": [{"go": "/"}], "voice": "./captions"}}))
    assert sc.scenes["a"].voice == (tmp_path / "captions").resolve()


@pytest.mark.parametrize("value,match", [
    ("nope.wav", "scene 'a': key 'voice': file not found"),
    (True, "scene 'a': key 'voice': must be a file path, 'captions' or false"),
    (3, "scene 'a': key 'voice': must be a file path, 'captions' or false"),
    ("", "scene 'a': key 'voice': must be a file path, 'captions' or false"),
    ("captions", "scene 'a': key 'voice': 'captions' needs audio.tts"),
])
def test_scene_voice_errors(tmp_path, value, match):
    with pytest.raises(ScenarioError, match=match):
        load_scenario(make_scenario(tmp_path, {"a": {"steps": [{"go": "/"}], "voice": value}}))


def test_card_voice_errors(tmp_path):
    with pytest.raises(ScenarioError, match="intro: key 'voice': file not found"):
        load_scenario(make_scenario(tmp_path, {"a": {"still": "a.png"}},
                                    intro={"card": "Hi", "voice": "nope.wav"}))
    # a card has no captions to speak, with or without a tts command
    for audio in ({}, {"audio": {"tts": ["piper", "{out}"]}}):
        with pytest.raises(ScenarioError,
                           match="outro: key 'voice': cards have no captions to speak"):
            load_scenario(make_scenario(tmp_path, {"a": {"still": "a.png"}},
                                        outro={"card": "Bye", "voice": "captions"}, **audio))


def test_audio_voice_default_and_captions_without_tts(tmp_path):
    from annai.settings import effective_settings
    sc = load_scenario(make_scenario(tmp_path, {"a": {"still": "a.png"}}, audio={"voice": False}))
    assert effective_settings(sc).audio.voice is False
    with pytest.raises(ScenarioError, match="audio: key 'voice': 'captions' needs audio.tts"):
        load_scenario(make_scenario(tmp_path, {"a": {"still": "a.png"}},
                                    audio={"voice": "captions"}))
    with pytest.raises(ScenarioError, match="audio: key 'voice': must be 'captions' or false"):
        load_scenario(make_scenario(tmp_path, {"a": {"still": "a.png"}},
                                    audio={"voice": "vo.wav"}))


# --- load errors name the key and the file (s18 item 5) ---

def load_err(tmp_path, scenes=None, **extra):
    path = make_scenario(tmp_path, scenes if scenes is not None else {"s": {"steps": [{"hold": 1}]}},
                         **extra)
    with pytest.raises(ScenarioError) as exc:
        load_scenario(path)
    return str(exc.value)


def test_non_string_start_is_a_short_error(tmp_path):
    msg = load_err(tmp_path, {"s": {"start": 5, "steps": [{"hold": 1}]}})
    assert "scene 's': key 'start': must be a path or URL" in msg
    assert "\n" not in msg


def test_extra_locator_key_is_named(tmp_path):
    msg = load_err(tmp_path, {"s": {"steps": [{"click": {"css": "a", "foo": 1}}]}})
    assert "key 'click': unknown key 'foo'" in msg


def test_all_unknown_keys_are_listed(tmp_path):
    msg = load_err(tmp_path, bogus2=1, bogus1=2)
    assert "unknown keys 'bogus1', 'bogus2'" in msg


def test_missing_key_names_the_file(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("scenes:\n  s:\n    steps: [{hold: 1}]\n")
    with pytest.raises(ScenarioError, match=r"t\.yaml.*missing key 'base_url'"):
        load_scenario(path)


# --- locator edge cases (s18 item 16) ---

def test_nth_bool_rejected():
    with pytest.raises(ValueError, match="nth"):
        Locator.model_validate({"css": "a", "nth": True})


@pytest.mark.parametrize("key", ["css", "text"])
@pytest.mark.parametrize("blank", ["", "  "])
def test_empty_css_or_text_rejected(key, blank):
    with pytest.raises(ValueError, match=f"{key}.*empty"):
        Locator.model_validate({key: blank})


@pytest.mark.parametrize("verb", ["fill", "select"])
def test_null_value_rejected(tmp_path, verb):
    msg = load_err(tmp_path, {"s": {"steps": [{verb: {"css": "input", "value": None}}]}})
    assert f"key '{verb}'" in msg and "value" in msg and "null" in msg


# --- duplicate YAML keys (s18 item 19) ---

def test_duplicate_scene_name_is_an_error(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("base_url: http://x\nscenes:\n  a:\n    steps: [{hold: 1}]\n"
                    "  a:\n    steps: [{hold: 2}]\n")
    with pytest.raises(ScenarioError, match=r"t\.yaml.*line 5.*duplicate key 'a'"):
        load_scenario(path)


def test_duplicate_key_in_base_file_is_an_error(tmp_path):
    (tmp_path / "base.yaml").write_text("base_url: http://x\nbase_url: http://y\n")
    path = tmp_path / "t.yaml"
    path.write_text("extends: base.yaml\nscenes:\n  a:\n    steps: [{hold: 1}]\n")
    with pytest.raises(ScenarioError, match=r"base\.yaml.*duplicate key 'base_url'"):
        load_scenario(path)


def test_merge_key_loads(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("base_url: http://x\nscenes:\n  a: &s\n    steps: [{hold: 1}]\n"
                    "  b:\n    <<: *s\n    caption: hi\n")
    sc = load_scenario(path)
    assert sc.scenes["b"].caption == "hi" and len(sc.scenes["b"].steps) == 1


def test_merge_key_with_override_loads(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("base_url: http://x\nscenes:\n  a: &s\n    caption: one\n"
                    "    steps: [{hold: 1}]\n  b:\n    <<: *s\n    caption: two\n")
    assert load_scenario(path).scenes["b"].caption == "two"


def test_duplicate_next_to_merge_key_is_an_error(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("base_url: http://x\nscenes:\n  a: &s\n    steps: [{hold: 1}]\n"
                    "  b:\n    <<: *s\n    caption: hi\n    caption: again\n")
    with pytest.raises(ScenarioError, match="duplicate key 'caption'"):
        load_scenario(path)


@pytest.mark.parametrize("nth", [1.0, 1.5])
def test_nth_float_rejected(nth):
    with pytest.raises(ValueError, match="nth must be"):
        Locator.model_validate({"css": "a", "nth": nth})


def test_single_file_value_errors_name_the_file(tmp_path):
    msg = load_err(tmp_path, {"s": {"start": 5, "steps": [{"hold": 1}]}})
    assert msg.startswith("scenario ") and "t.yaml" in msg

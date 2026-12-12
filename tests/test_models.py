import shutil
from pathlib import Path

import pytest
import yaml

from annai.models import Locator, ScenarioError, load_scenario

FIXTURES = Path(__file__).parent / "fixtures"


def make_scenario(tmp_path, scenes, **extra):
    (tmp_path / "sites").mkdir(exist_ok=True)
    (tmp_path / "sites" / "demo.yaml").write_text("base_url: http://x\n")
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "scenes": scenes, **extra}))
    return path


def test_load_fixture_scenario():
    sc = load_scenario(FIXTURES / "tour.yaml")
    assert sc.name == "tour"
    assert sc.viewport == (1920, 1080)
    assert list(sc.scenes) == ["overview", "calendar", "email"]
    assert sc.site.base_url == "http://localhost:8000"
    assert sc.site.auth_hook == (FIXTURES / "sites" / "auth.py").resolve()
    assert sc.site.style.caption_font == "Inter"
    assert sc.site.style.logo == (FIXTURES / "sites" / "logo.svg").resolve()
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


def test_missing_site_file_is_error(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("site: nope\nscenes: {a: {still: x.png}}\n")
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
def test_site_sections_must_be_mappings(tmp_path, key):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}})
    (tmp_path / "sites" / "demo.yaml").write_text(f"base_url: http://x\n{key}: nope\n")
    with pytest.raises(ScenarioError, match=key):
        load_scenario(path)


def test_unknown_scenario_key_rejected(tmp_path):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, blurr=[".x"])
    with pytest.raises(ScenarioError, match=r"t\.yaml.*unknown key 'blurr'"):
        load_scenario(path)


@pytest.mark.parametrize("extra, key", [
    ("blurr: ['.x']\n", "blurr"),
    ("auth: {hook: a.py, token: x}\n", "auth.token"),
    ("browser: {exe: /x}\n", "browser.exe"),
    ("style: {colour: red}\n", "style.colour"),
])
def test_unknown_site_key_rejected(tmp_path, extra, key):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}})
    (tmp_path / "sites" / "demo.yaml").write_text(f"base_url: http://x\n{extra}")
    with pytest.raises(ScenarioError, match=rf"demo\.yaml.*unknown key '{key}'"):
        load_scenario(path)


def test_known_site_keys_accepted(tmp_path):
    path = make_scenario(tmp_path, {"s": {"still": "a.png"}}, title="T", blur=[],
                         viewport="640x360", intro={"card": "I"}, outro={"card": "O"})
    (tmp_path / "sites" / "demo.yaml").write_text(
        "base_url: http://x\nauth: {hook: a.py}\nbrowser: {executable: /c}\n"
        "style: {caption_font: Inter, accent: red, logo: l.svg}\nblur: []\n")
    assert load_scenario(path).site.style.accent == "red"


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

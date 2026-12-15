"""SMS scenes: the sms: key, its screen and its fingerprints."""
import re

import pytest
import yaml

from annai.cache import compose_fingerprint, record_fingerprint, status
from annai.devices import page_viewport, top_strips
from annai.models import ScenarioError, Sms, load_scenario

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

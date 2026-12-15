"""The device, devices and email keys, and annai.devices."""

import base64
import datetime
import re

import pytest
import yaml

from annai.devices import device_viewport, is_email, scene_device
from annai.models import ScenarioError, load_scenario

PNG_1x1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
REC = {"start": "/", "steps": [{"go": "/"}]}


def load(tmp_path, data, base=None, lang=None):
    data = {"base_url": "http://x", **data}
    if base is not None:
        (tmp_path / "base.yaml").write_text(yaml.safe_dump({"base_url": "http://x", **base}))
        data = {"extends": "base.yaml", **{k: v for k, v in data.items() if k != "base_url"}}
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return load_scenario(path, lang=lang)


def test_device_precedence_base_scenario_scene(tmp_path):
    sc = load(tmp_path, {"device": "tablet", "scenes": {"a": REC, "b": {**REC, "device": "phone"},
              "c": {**REC, "device": "desktop"}}}, base={"device": "phone"})
    assert [scene_device(sc, n) for n in "abc"] == ["tablet", "phone", "desktop"]
    sc = load(tmp_path, {"scenes": {"a": REC}}, base={"device": "phone"})
    assert scene_device(sc, "a") == "phone"


def test_cards_are_desktop(tmp_path):
    sc = load(tmp_path, {"device": "phone", "intro": {"card": "Hi"}, "scenes": {"a": REC}})
    assert scene_device(sc, "_intro") == "desktop" and scene_device(sc, "a") == "phone"
    with pytest.raises(ScenarioError, match="intro: unknown key 'device'"):
        load(tmp_path, {"intro": {"card": "Hi", "device": "phone"}, "scenes": {"a": REC}})


def test_no_device_is_desktop_at_the_scenario_viewport(tmp_path):
    sc = load(tmp_path, {"viewport": "1280x720", "scenes": {"a": REC}})
    assert scene_device(sc, "a") == "desktop" and device_viewport(sc, "a") == (1280, 720)


@pytest.mark.parametrize("where, data", [
    ("key 'device'", {"device": "laptop", "scenes": {"a": REC}}),
    ("scene 'a': key 'device'", {"scenes": {"a": {**REC, "device": "laptop"}}}),
])
def test_device_must_be_known(tmp_path, where, data):
    with pytest.raises(ScenarioError, match=re.escape(
            f"{where}: must be one of desktop, phone, tablet, got 'laptop'")):
        load(tmp_path, data)


def test_devices_defaults_and_tuning(tmp_path):
    scenes = {"p": {**REC, "device": "phone"}, "t": {**REC, "device": "tablet"}}
    sc = load(tmp_path, {"scenes": scenes})
    assert device_viewport(sc, "p") == (390, 844) and device_viewport(sc, "t") == (820, 1180)
    sc = load(tmp_path, {"devices": {"phone": {"viewport": "400x860"},
                                     "tablet": {"viewport": "1180x820"}}, "scenes": scenes})
    assert device_viewport(sc, "p") == (400, 860) and device_viewport(sc, "t") == (1180, 820)


@pytest.mark.parametrize("devices, message", [
    ({"phone": {"viewport": "844x390"}}, "key 'devices.phone.viewport': must be portrait (width < height), got 844x390"),
    ({"phone": {"viewport": "391x844"}}, "key 'devices.phone.viewport': width and height must be positive even numbers"),
    ({"tablet": {"viewport": "big"}}, "key 'devices.tablet.viewport': expected WIDTHxHEIGHT, got 'big'"),
    ({"phone": {"size": "390x844"}}, "unknown key 'devices.phone.size'"),
    ({"watch": {"viewport": "200x240"}}, "unknown key 'devices.watch'"),
    ({"phone": "390x844"}, "key 'devices.phone': must be a mapping"),
])
def test_devices_validation(tmp_path, devices, message):
    with pytest.raises(ScenarioError, match=re.escape(message)):
        load(tmp_path, {"devices": devices, "scenes": {"a": REC}})


def test_devices_merge_per_key_with_the_base(tmp_path):
    sc = load(tmp_path, {"devices": {"phone": {"viewport": "380x820"}},
                         "scenes": {"p": {**REC, "device": "phone"}, "t": {**REC, "device": "tablet"}}},
              base={"devices": {"phone": {"viewport": "400x860"}, "tablet": {"viewport": "1180x820"}}})
    assert device_viewport(sc, "p") == (380, 820) and device_viewport(sc, "t") == (1180, 820)


def test_device_per_language_set(tmp_path):
    data = {"languages": ["en-us", "es-us"],
            "scenes": {"a": {**REC, "device": {"en-us": "phone", "es-us": "desktop"}}}}
    assert scene_device(load(tmp_path, data, lang="en-us"), "a") == "phone"
    assert scene_device(load(tmp_path, data, lang="es-us"), "a") == "desktop"


def test_email_key_rules(tmp_path):
    (tmp_path / "m.html").write_text("<p>hi</p>"); (tmp_path / "m.png").write_bytes(PNG_1x1)
    with pytest.raises(ScenarioError, match="scene 'a': 'email' is only allowed on a still scene"):
        load(tmp_path, {"scenes": {"a": {**REC, "email": {"subject": "x"}}}})
    with pytest.raises(ScenarioError, match=re.escape("scene 'm': key 'email': needs an .html, .htm or .eml still")):
        load(tmp_path, {"scenes": {"m": {"still": "m.png", "email": {"subject": "x"}}}})
    with pytest.raises(ScenarioError, match="scene 'm': unknown key 'email.cc'"):
        load(tmp_path, {"scenes": {"m": {"still": "m.html", "email": {"cc": "x"}}}})


def test_email_values_are_text(tmp_path):
    (tmp_path / "m.html").write_text("<p>hi</p>")
    sc = load(tmp_path, {"scenes": {"m": {"still": "m.html", "email": {
        "date": datetime.date(2026, 12, 14), "subject": 404, "to": None}}}})
    assert sc.scenes["m"].email == {"date": "2026-12-14", "subject": "404"}
    assert is_email(sc.scenes["m"])
    with pytest.raises(ScenarioError, match="scene 'm': key 'email.to': must be a string"):
        load(tmp_path, {"scenes": {"m": {"still": "m.html", "email": {"to": False}}}})


def test_eml_still_is_an_email_scene(tmp_path):
    (tmp_path / "m.eml").write_text("Subject: x\n\nhi\n")
    sc = load(tmp_path, {"scenes": {"m": {"still": "m.eml"}}})
    assert is_email(sc.scenes["m"]) and sc.scenes["m"].email is None


def test_devices_example_loads():
    from pathlib import Path
    sc = load_scenario(Path(__file__).parents[1] / "examples" / "demo" / "devices.yaml")
    devices = {n: scene_device(sc, n) for n in sc.scenes}
    assert {"desktop", "phone", "tablet"} <= set(devices.values())
    assert any(is_email(s) for s in sc.scenes.values())
    assert any(s.still and s.still.suffix == ".png" and devices[n] == "phone" for n, s in sc.scenes.items())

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
    text = sc.scenes["text_alert"]
    assert devices["text_alert"] == "phone" and text.still is None
    assert text.sms is not None and len(text.sms.messages) == 9
    ios = sc.scenes["text_alert_ios"]
    assert devices["text_alert_ios"] == "phone"
    assert ios.sms is not None and ios.sms.look == "ios" and len(ios.sms.messages) == 4
    assert ios.sms.messages == text.sms.messages[:4]
    assert not (Path(__file__).parents[1] / "examples" / "demo" / "screens" / "text-alert.png").exists()


# --- status and address bars (Task 10) -------------------------------------------------------

from annai.devices import (  # noqa: E402
    ADDRESS_BAR, STATUS_BAR, TOUCH_MAIL_HEADER, page_viewport, top_strips,
)


def bar_scenes(tmp_path, device, extra=None):
    """One scene of each type on ``device``, plus a desktop web scene."""
    (tmp_path / "s.html").write_text("<p>hi</p>")
    (tmp_path / "s.svg").write_text('<svg width="10" height="10"/>')
    (tmp_path / "s.png").write_bytes(PNG_1x1)
    (tmp_path / "m.eml").write_text("Subject: Hi\nFrom: a@b.c\n\nHello\n")
    scenes = {"web": REC, "html": {"still": "s.html"}, "svg": {"still": "s.svg"},
              "png": {"still": "s.png"}, "eml": {"still": "m.eml"},
              "mail": {"still": "s.html", "email": {"subject": "Hi"}},
              "desk": {**REC, "device": "desktop"}}
    return load(tmp_path, {"viewport": "1280x720", "device": device, "scenes": scenes,
                           **(extra or {})})


def test_bar_constants():
    assert STATUS_BAR == {"phone": 28, "tablet": 24} and ADDRESS_BAR == 44
    assert TOUCH_MAIL_HEADER == 64


@pytest.mark.parametrize("device, screen", [("phone", (390, 844)), ("tablet", (820, 1180))])
def test_top_strips_and_page_viewport_per_scene_type(tmp_path, device, screen):
    sc = bar_scenes(tmp_path, device)
    status = ("status", STATUS_BAR[device])
    w, h = screen
    expected = {
        "web": ((status, ("address", 44)), (w, h - STATUS_BAR[device] - 44)),
        "html": ((status,), (w, h - STATUS_BAR[device])),
        "svg": ((status,), (w, h - STATUS_BAR[device])),
        "png": ((), (w, h)),
        "eml": ((status, ("mail", 64)), (w, h - STATUS_BAR[device] - 64)),
        "mail": ((status, ("mail", 64)), (w, h - STATUS_BAR[device] - 64)),
        "desk": ((), (1280, 720)),
    }
    for name, (strips, page) in expected.items():
        assert top_strips(sc, name) == strips, name
        assert page_viewport(sc, name) == page, name
        assert device_viewport(sc, name) == (screen if name != "desk" else (1280, 720)), name


def test_url_false_drops_the_address_bar_and_grows_the_page(tmp_path):
    sc = bar_scenes(tmp_path, "phone", {"style": {"frame": {"url": False}}})
    assert top_strips(sc, "web") == (("status", 28),)
    assert page_viewport(sc, "web") == (390, 816)
    sc = bar_scenes(tmp_path, "phone", {"style": {"frame": {"url": "taskboard.app"}}})
    assert page_viewport(sc, "web") == (390, 772)  # a fixed text keeps the bar


@pytest.mark.parametrize("devices, message", [
    ({"phone": {"viewport": "40x92"}}, "key 'devices.phone.viewport': must be taller than its "
                                       "bars (at least 94 px), got 40x92"),
    ({"tablet": {"viewport": "200x88"}}, "key 'devices.tablet.viewport': must be taller than "
                                         "its bars (at least 90 px), got 200x88"),
])
def test_devices_viewport_must_hold_its_bars(tmp_path, devices, message):
    with pytest.raises(ScenarioError, match=re.escape(message)):
        load(tmp_path, {"devices": devices, "scenes": {"a": REC}})
    small = {k: {"viewport": v["viewport"].replace("x92", "x94").replace("x88", "x90")}
             for k, v in devices.items()}
    load(tmp_path, {"devices": small, "scenes": {"a": REC}})

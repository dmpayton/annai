from pathlib import Path

import pytest

from annai.models import Scenario, Site
from annai.recorder import Ctx, RecordError


def ctx():
    sc = Scenario(name="s", path=Path("/x/s.yaml"), root=Path("/x"),
                  site=Site(base_url="http://h:1/app/"), scenes={})
    return Ctx(None, sc, "a", 0.0)


@pytest.mark.parametrize("value, expected", [
    ("/a", "http://h:1/app/a"),
    ("a/b", "http://h:1/app/a/b"),
    ("https://other/x", "https://other/x"),
    ("file:///tmp/x.html", "file:///tmp/x.html"),
    ("localhost:3000/x", "http://h:1/app/localhost:3000/x"),
])
def test_url(value, expected):
    assert ctx().url(value) == expected


def test_record_error_message():
    err = RecordError("a", 2, RuntimeError("boom"))
    assert str(err) == "step 2: boom" and err.scene == "a" and err.step_index == 2
    assert str(RecordError("a", 0, RuntimeError("x"), "setup")) == "setup: x"


def test_screenshot_name_keeps_single_extension(tmp_path):
    from annai.recorder import _screenshot_path
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes={})
    assert _screenshot_path(sc, "a", "list.png").name == "a-list.png"
    assert _screenshot_path(sc, "a", "list.PNG").name == "a-list.png"
    assert _screenshot_path(sc, "a", "list").name == "a-list.png"
    assert _screenshot_path(sc, "a", "x/y z").name == "a-x_y_z.png"


def _card_scenario(tmp_path):
    from annai.models import Card
    return Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                    site=Site(base_url="http://h", auth_hook=tmp_path / "auth.py"),
                    intro=Card(card="Hi"), outro=Card(card="Bye"), scenes={})


class _FakePage:
    def __init__(self):
        self.url = "about:blank"

    def set_content(self, html):
        pass

    def evaluate(self, *a):
        pass

    def wait_for_timeout(self, ms):
        pass


@pytest.mark.parametrize("scene", ["_intro", "_outro"])
def test_cards_skip_auth_hook(tmp_path, monkeypatch, scene):
    from annai import recorder
    loaded = []
    monkeypatch.setattr(recorder, "load_hook", lambda path, fn: loaded.append(fn))
    sc = _card_scenario(tmp_path)
    recorder._perform(sc, scene, Ctx(_FakePage(), sc, scene, 0.0))
    assert loaded == []


def test_setup_does_not_reveal(tmp_path):
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes={})
    page = _FakePage()
    calls = []
    page.evaluate = lambda script, *a: calls.append(script)
    page.goto = lambda url, **kw: setattr(page, "url", url)
    c = Ctx(page, sc, "a", 0.0)
    c._in_setup = True
    c.go("/x")
    c.reveal()
    c.sync_origin()
    assert c.trim_start is None
    assert not any("fadeIn" in s for s in calls)


def test_install_removes_old_sidecar_before_replacing_clip(tmp_path, monkeypatch):
    from annai import recorder
    from annai.cache import clip_path, sidecar_path
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes={})
    target = clip_path(sc, "a")
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old clip")
    sidecar_path(sc, "a").write_text('{"fingerprint": "old"}')
    video = tmp_path / "new.webm"
    video.write_bytes(b"new clip")

    def boom(*a, **k):
        raise OSError("crash between replace and sidecar")
    monkeypatch.setattr(recorder, "write_sidecar", boom)
    with pytest.raises(OSError):
        recorder._install(sc, target, video, Ctx(None, sc, "a", 0.0), "fp", 1.0)
    assert not sidecar_path(sc, "a").exists()

    seen = []
    monkeypatch.setattr(recorder.os, "replace",
                        lambda a, b: seen.append(sidecar_path(sc, "a").exists()))
    sidecar_path(sc, "a").write_text('{"fingerprint": "old"}')
    video.write_bytes(b"new clip")
    with pytest.raises(OSError):
        recorder._install(sc, target, video, Ctx(None, sc, "a", 0.0), "fp", 1.0)
    assert seen == [False]

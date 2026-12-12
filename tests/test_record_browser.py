import functools
import json
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from annai import recorder
from annai.cache import clip_dir, clip_path, fail_path, fingerprint, read_sidecar, sidecar_path
from annai.models import load_scenario
from annai.recorder import RecordError, record_scene

pytestmark = pytest.mark.browser
SITE = Path(__file__).parent / "fixtures" / "site"


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def base_url():
    handler = functools.partial(_Quiet, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(autouse=True)
def short_timeout(monkeypatch):
    monkeypatch.setattr(recorder, "STEP_TIMEOUT_MS", 3000)


def make(tmp_path, base_url, scenes, site_extra="", **extra):
    (tmp_path / "sites").mkdir(exist_ok=True)
    (tmp_path / "sites" / "demo.yaml").write_text(f"base_url: {base_url}\n{site_extra}")
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "viewport": "640x360", "scenes": scenes, **extra}))
    return load_scenario(path)


def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=nb_read_packets",
         "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return int(json.loads(out.stdout)["streams"][0]["nb_read_packets"])


def test_two_step_scene_records_clip_and_sidecar(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"home": {"start": "/index.html", "steps": [
        {"hover": {"css": ".item", "nth": "50%"}, "caption": "Hover"},
        {"click": ".button", "hold": "0.3s"},
    ]}})
    out = record_scene(sc, "home")
    assert out == clip_path(sc, "home")
    assert out.stat().st_size > 0
    assert probe_duration(out) > 0
    side = read_sidecar(sc, "home")
    assert side["trim_start"] > 0
    assert side["duration"] > side["trim_start"]
    assert side["fingerprint"] == fingerprint(sc, "home")
    assert not fail_path(sc, "home").exists()


def test_failing_step_keeps_previous_clip(tmp_path, base_url):
    sc = make(tmp_path, base_url, {"bad": {"start": "/index.html", "steps": [
        {"hover": ".button"},
        {"click": "#does-not-exist"},
    ]}})
    clip = clip_path(sc, "bad")
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"previous good clip")
    sidecar_path(sc, "bad").write_text('{"fingerprint": "old"}')
    with pytest.raises(RecordError) as info:
        record_scene(sc, "bad")
    err = info.value
    assert err.scene == "bad" and err.step_index == 2
    assert str(err).startswith("step 2: ")
    assert fail_path(sc, "bad").stat().st_size > 0
    assert clip.read_bytes() == b"previous good clip"
    assert sidecar_path(sc, "bad").read_text() == '{"fingerprint": "old"}'
    assert sorted(p.name for p in clip_dir(sc).iterdir()) == ["bad.fail.png", "bad.json", "bad.webm"]


def test_setup_failure_is_step_zero(tmp_path, base_url):
    (tmp_path / "setup.py").write_text("def setup(ctx):\n    raise RuntimeError('boom')\n")
    sc = make(tmp_path, base_url, {"x": {"start": "/index.html", "setup": "setup.py",
                                         "steps": [{"hold": "0.1s"}]}})
    with pytest.raises(RecordError, match=r"^setup: .*boom") as info:
        record_scene(sc, "x")
    assert info.value.step_index == 0
    assert not clip_path(sc, "x").exists()


def test_all_verbs_still_and_cards(tmp_path, base_url):
    (tmp_path / "setup.py").write_text(
        "from pathlib import Path\n"
        "def setup(ctx):\n"
        "    assert ctx.page.url == 'about:blank'  # runs before navigation\n"
        "    Path(__file__).with_name('setup-ran').write_text('1')\n")
    (tmp_path / "sites").mkdir()
    (tmp_path / "sites" / "auth.py").write_text(
        "def cookies(ctx):\n"
        "    return [{'name': 'sid', 'value': 'v', 'url': ctx.base_url}]\n")
    (tmp_path / "run.py").write_text(
        "def step(page, ctx):\n"
        "    ctx.caption('from run')\n"
        "    ctx.click(page.locator('#name'))\n"
        "    assert page.input_value('#name') == 'Ada'\n"
        "    assert ctx.base_url.startswith('http')\n"
        "    assert page.evaluate('document.cookie') == 'sid=v'\n"
        )
    (tmp_path / "still.html").write_text("<h1>Email</h1>")
    sc = make(tmp_path, base_url, {
        "tour": {"start": "/index.html", "setup": "setup.py", "steps": [
            {"scroll": 200},
            {"highlight": {"text": "Item 3"}},
            {"click": {"role": "button", "name": "Press me"}},
            {"wait_for": {"text": "clicked"}},
            {"go": "/form.html", "caption": "Form"},
            {"fill": {"css": "#name", "value": "Ada"}},
            {"select": {"css": "#colour", "value": "blue"}},
            {"drag": {"from": "#card", "to": "#to"}},
            {"wait_for": "#to #card"},
            {"screenshot": "form"},
            {"run": "run.py"},
            {"caption": ""},
        ]},
        "email": {"still": "still.html", "caption": "An email", "hold": "0.5s"},
    }, site_extra="auth:\n  hook: auth.py\n", intro={"card": "Hello", "subtitle": "Sub"})
    for name in ("_intro", "tour", "email"):
        assert record_scene(sc, name).stat().st_size > 0
    assert (clip_dir(sc) / "tour-form.png").stat().st_size > 0
    assert (tmp_path / "setup-ran").exists()

import shutil

import yaml

from annai.cache import (
    clip_dir, clip_path, fail_path, fingerprint, read_sidecar, recorded, sidecar_path, status,
    timeline_path,
    write_sidecar,
)
from annai.models import load_scenario
from annai.timeline import Timeline, save_timeline


def build(tmp_path, scenes=None, site="base_url: http://x\n", **extra):
    (tmp_path / "sites").mkdir(exist_ok=True)
    (tmp_path / "sites" / "demo.yaml").write_text(site)
    scenes = scenes or {
        "a": {"steps": [{"go": "/a"}, {"caption": "Hello"}]},
        "b": {"steps": [{"go": "/b"}]},
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "scenes": scenes, **extra}))
    return load_scenario(path)


def seed_timeline(sc, scene):
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=1.0, steps=[], captions=[],
                           cursor=[], clicks=[], highlights=[]), timeline_path(sc, scene))


def test_paths(tmp_path):
    sc = build(tmp_path)
    assert clip_dir(sc) == tmp_path / "clips" / "t"
    assert clip_path(sc, "a") == tmp_path / "clips" / "t" / "a.webm"
    assert sidecar_path(sc, "a") == tmp_path / "clips" / "t" / "a.json"
    assert fail_path(sc, "a") == tmp_path / "clips" / "t" / "a.fail.png"
    assert timeline_path(sc, "a") == tmp_path / "clips" / "t" / "a.timeline.json"


def test_fingerprint_stable_and_caption_sensitive(tmp_path):
    sc = build(tmp_path)
    assert fingerprint(sc, "a") == fingerprint(sc, "a")
    assert len(fingerprint(sc, "a")) == 64
    changed = build(tmp_path, {
        "a": {"steps": [{"go": "/a"}, {"caption": "Goodbye"}]},
        "b": {"steps": [{"go": "/b"}]},
    })
    assert fingerprint(changed, "a") != fingerprint(sc, "a")
    assert fingerprint(changed, "b") == fingerprint(sc, "b")


def test_fingerprint_tracks_run_and_setup_files(tmp_path):
    (tmp_path / "r.py").write_text("def step(page, ctx): pass\n")
    (tmp_path / "s.py").write_text("def setup(ctx): pass\n")
    scenes = {"a": {"setup": "s.py", "steps": [{"run": "r.py"}]}}
    before = fingerprint(build(tmp_path, scenes), "a")
    (tmp_path / "r.py").write_text("def step(page, ctx): print(1)\n")
    mid = fingerprint(build(tmp_path, scenes), "a")
    assert mid != before
    (tmp_path / "s.py").write_text("def setup(ctx): print(1)\n")
    assert fingerprint(build(tmp_path, scenes), "a") != mid


def test_fingerprint_tracks_still_and_missing_file(tmp_path):
    scenes = {"a": {"still": "x.png"}}
    missing = fingerprint(build(tmp_path, scenes), "a")
    (tmp_path / "x.png").write_bytes(b"1")
    present = fingerprint(build(tmp_path, scenes), "a")
    assert present != missing
    (tmp_path / "x.png").write_bytes(b"2")
    assert fingerprint(build(tmp_path, scenes), "a") != present


def test_fingerprint_site_and_viewport(tmp_path):
    base = fingerprint(build(tmp_path), "a")
    assert fingerprint(build(tmp_path, viewport="1280x720"), "a") != base
    assert fingerprint(build(tmp_path, blur=[".k"]), "a") != base
    assert fingerprint(build(tmp_path, site="base_url: http://y\n"), "a") != base


def test_fingerprint_cards(tmp_path):
    (tmp_path / "sites").mkdir(exist_ok=True)
    logo = tmp_path / "sites" / "logo.svg"
    logo.write_text("<svg/>")

    def make(card="Title"):
        return build(tmp_path, site="base_url: http://x\nstyle:\n  logo: logo.svg\n",
                     intro={"card": card}, outro={"card": "Bye"})

    base = fingerprint(make(), "_intro")
    assert fingerprint(make(), "_intro") == base
    assert fingerprint(make("Other"), "_intro") != base
    assert fingerprint(make("Other"), "_outro") == fingerprint(make(), "_outro")
    logo.write_text("<svg id='2'/>")
    assert fingerprint(make(), "_intro") != base
    sc = make()
    edited = fingerprint(sc, "_intro")
    logo.unlink()  # after load: loading now rejects a missing logo
    assert fingerprint(sc, "_intro") != edited  # missing logo must not crash


def test_sidecar_roundtrip(tmp_path):
    sc = build(tmp_path)
    assert read_sidecar(sc, "a") is None
    write_sidecar(sc, "a", trim_start=0.5, duration=3.25)
    data = read_sidecar(sc, "a")
    assert data["fingerprint"] == fingerprint(sc, "a")
    assert data["trim_start"] == 0.5 and data["duration"] == 3.25
    assert "T" in data["recorded_at"]


def test_status_lifecycle(tmp_path):
    sc = build(tmp_path)
    assert status(sc) == {"a": "missing", "b": "missing"}
    clip_dir(sc).mkdir(parents=True)
    clip_path(sc, "a").write_bytes(b"x")
    assert status(sc)["a"] == "missing"  # clip but no sidecar
    write_sidecar(sc, "a", trim_start=0, duration=1)
    assert status(sc)["a"] == "missing"  # no timeline: recorded before overlay compositing
    seed_timeline(sc, "a")
    assert status(sc) == {"a": "ok", "b": "missing"}
    edited = build(tmp_path, {
        "a": {"steps": [{"go": "/a"}, {"caption": "Changed"}]},
        "b": {"steps": [{"go": "/b"}]},
    })
    assert status(edited) == {"a": "stale", "b": "missing"}


def test_status_sidecar_without_clip_is_missing(tmp_path):
    sc = build(tmp_path)
    clip_dir(sc).mkdir(parents=True)
    write_sidecar(sc, "a", trim_start=0, duration=1)
    assert status(sc)["a"] == "missing"


def test_fingerprint_tracks_auth_hook(tmp_path):
    (tmp_path / "sites").mkdir()
    hook = tmp_path / "sites" / "auth.py"
    hook.write_text("def cookies(ctx): return []\n")
    site = "base_url: http://x\nauth:\n  hook: auth.py\n"
    before = fingerprint(build(tmp_path, site=site), "a")
    hook.write_text("def cookies(ctx): return [1]\n")
    assert fingerprint(build(tmp_path, site=site), "a") != before


def test_status_stale_when_run_file_edited(tmp_path):
    (tmp_path / "r.py").write_text("def step(page, ctx): pass\n")
    sc = build(tmp_path, {"a": {"steps": [{"run": "r.py"}]}})
    clip_dir(sc).mkdir(parents=True)
    clip_path(sc, "a").write_bytes(b"x")
    write_sidecar(sc, "a", trim_start=0, duration=1)
    seed_timeline(sc, "a")
    assert status(sc) == {"a": "ok"}
    (tmp_path / "r.py").write_text("def step(page, ctx): print(1)\n")
    assert status(build(tmp_path, {"a": {"steps": [{"run": "r.py"}]}})) == {"a": "stale"}


def test_fingerprint_independent_of_project_location(tmp_path):
    scenes = {"a": {"setup": "s.py", "still": None, "steps": [{"run": "r.py"}]}}
    scenes["a"].pop("still")
    site = "base_url: http://x\nauth:\n  hook: auth.py\nstyle:\n  logo: logo.svg\n"
    first = tmp_path / "one"
    first.mkdir()
    (first / "sites").mkdir()
    for name in ("s.py", "r.py"):
        (first / name).write_text("x\n")
    (first / "sites" / "auth.py").write_text("y\n")
    (first / "sites" / "logo.svg").write_text("<svg/>")
    (first / "bg.png").write_bytes(b"png")
    intro = {"card": "T", "background": "bg.png"}
    a = build(first, scenes, site=site, intro=intro)
    second = tmp_path / "two" / "deeper"
    shutil.copytree(first, second)
    b = build(second, scenes, site=site, intro=intro)
    for name in ("a", "_intro"):
        assert fingerprint(a, name) == fingerprint(b, name)


def test_write_sidecar_uses_given_fingerprint(tmp_path):
    sc = build(tmp_path)
    write_sidecar(sc, "a", trim_start=0.5, duration=2.0, fingerprint="abc")
    assert read_sidecar(sc, "a")["fingerprint"] == "abc"


def test_recorded_truth_table(tmp_path):
    sc = build(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}},
               intro={"card": "T"}, outro={"card": "B"})
    assert [recorded(sc, n) for n in sc.ordered_scene_names()] == [False, True, False, False]


def test_status_never_missing_for_cards_and_stills(tmp_path):
    sc = build(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}},
               intro={"card": "T"}, outro={"card": "B"})
    assert status(sc) == {"_intro": "ok", "a": "missing", "s": "ok", "_outro": "ok"}

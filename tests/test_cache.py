import shutil

import yaml
from PIL import Image

import json

from annai.cache import (
    output_path, manifest_path, output_paths, voice_dir, build_dir, migrate,
    COMPOSE_FORMAT, RECORD_FORMAT, clip_dir, clip_path, compose_fingerprint, fail_path,
    manifest_entry, manifest_path, read_manifest, read_sidecar, record_fingerprint, recorded, sidecar_path,
    status, timeline_path, write_manifest, write_sidecar,
)
from annai.languages import tag_slug
from annai.models import load_scenario
from annai.timeline import Timeline, save_timeline



def touch_stills(root, scenes):
    """Stills must exist at load: create an empty placeholder for any that does not."""
    for raw in (scenes or {}).values():
        if isinstance(raw, dict) and isinstance(raw.get("still"), str):
            path = root / raw["still"]
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

def build(tmp_path, scenes=None, base="base_url: http://x\n", **extra):
    (tmp_path / "shared").mkdir(exist_ok=True)
    (tmp_path / "shared" / "base.yaml").write_text(base)
    scenes = scenes or {
        "a": {"steps": [{"go": "/a"}, {"caption": "Hello"}]},
        "b": {"steps": [{"go": "/b"}]},
    }
    touch_stills(tmp_path, scenes)
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"extends": "shared/base.yaml", "scenes": scenes, **extra}))
    return load_scenario(path)


def seed_timeline(sc, scene):
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=1.0, steps=[], captions=[],
                           cursor=[], clicks=[], highlights=[]), timeline_path(sc, scene))


def test_paths(tmp_path):
    sc = build(tmp_path)
    assert clip_dir(sc) == tmp_path / ".build" / "t" / "clips"
    assert clip_path(sc, "a") == tmp_path / ".build" / "t" / "clips" / "a.webm"
    assert sidecar_path(sc, "a") == tmp_path / ".build" / "t" / "clips" / "a.json"
    assert fail_path(sc, "a") == tmp_path / ".build" / "t" / "clips" / "a.fail.png"
    assert timeline_path(sc, "a") == tmp_path / ".build" / "t" / "clips" / "a.timeline.json"


SCENES = {
    "a": {"steps": [{"go": "/a"}, {"caption": "Hello"}]},
    "b": {"steps": [{"go": "/b"}]},
}


def scenes_with(**over):
    """SCENES with scene ``a`` replaced; ``b`` unchanged."""
    return {**SCENES, **over}


def take(sc, scene):
    """Fake a recording: clip, timeline and a format-2 sidecar with the current record fp."""
    clip_dir(sc).mkdir(parents=True, exist_ok=True)
    clip_path(sc, scene).write_bytes(b"x")
    seed_timeline(sc, scene)
    write_sidecar(sc, scene, fingerprint=record_fingerprint(sc, scene))


def built(sc, formats=("mp4",)):
    """Fake a successful build, as the builder records it."""
    for path in output_paths(sc, formats).values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    write_manifest(sc, {name: manifest_entry(sc, name) for name in sc.ordered_scene_names()},
                   outputs=formats)


def test_formats():
    assert RECORD_FORMAT == 2 and COMPOSE_FORMAT == 1


def test_record_fingerprint_none_for_cards_and_stills(tmp_path):
    sc = build(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}},
               intro={"card": "T"}, outro={"card": "B"})
    assert record_fingerprint(sc, "_intro") is None
    assert record_fingerprint(sc, "_outro") is None
    assert record_fingerprint(sc, "s") is None
    assert len(record_fingerprint(sc, "a")) == 64


def test_step_caption_changes_compose_not_record(tmp_path):
    sc = build(tmp_path)
    assert record_fingerprint(sc, "a") == record_fingerprint(sc, "a")
    changed = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Goodbye"}]}))
    assert record_fingerprint(changed, "a") == record_fingerprint(sc, "a")
    assert compose_fingerprint(changed, "a") != compose_fingerprint(sc, "a")
    assert compose_fingerprint(changed, "b") == compose_fingerprint(sc, "b")


def test_inline_step_caption_changes_compose_not_record(tmp_path):
    one = build(tmp_path, {"a": {"steps": [{"go": "/a", "caption": "One"}]}})
    two = build(tmp_path, {"a": {"steps": [{"go": "/a", "caption": "Two"}]}})
    assert record_fingerprint(one, "a") == record_fingerprint(two, "a")
    assert compose_fingerprint(one, "a") != compose_fingerprint(two, "a")


def test_scene_caption_changes_compose_not_record(tmp_path):
    one = build(tmp_path, {"a": {"caption": "One", "steps": [{"go": "/a"}]}})
    two = build(tmp_path, {"a": {"caption": "Two", "steps": [{"go": "/a"}]}})
    assert record_fingerprint(one, "a") == record_fingerprint(two, "a")
    assert compose_fingerprint(one, "a") != compose_fingerprint(two, "a")


def test_caption_position_matters_to_compose(tmp_path):
    first = build(tmp_path, {"a": {"steps": [{"caption": "X"}, {"go": "/a"}, {"caption": None}]}})
    moved = build(tmp_path, {"a": {"steps": [{"caption": None}, {"go": "/a"}, {"caption": "X"}]}})
    assert compose_fingerprint(first, "a") != compose_fingerprint(moved, "a")


def test_style_changes_compose_not_record(tmp_path):
    base = build(tmp_path)
    for style in ({"accent": "#123456"}, {"caption_font": "Georgia"}):
        other = build(tmp_path, style=style)
        assert record_fingerprint(other, "a") == record_fingerprint(base, "a")
        assert compose_fingerprint(other, "a") != compose_fingerprint(base, "a")


def test_record_fingerprint_tracks_run_and_setup_files(tmp_path):
    (tmp_path / "r.py").write_text("def step(page, ctx): pass\n")
    (tmp_path / "s.py").write_text("def setup(ctx): pass\n")
    scenes = {"a": {"setup": "s.py", "steps": [{"run": "r.py"}]}}
    before = record_fingerprint(build(tmp_path, scenes), "a")
    (tmp_path / "r.py").write_text("def step(page, ctx): print(1)\n")
    mid = record_fingerprint(build(tmp_path, scenes), "a")
    assert mid != before
    (tmp_path / "s.py").write_text("def setup(ctx): print(1)\n")
    assert record_fingerprint(build(tmp_path, scenes), "a") != mid


def test_record_fingerprint_tracks_steps_and_hold(tmp_path):
    base = record_fingerprint(build(tmp_path), "a")
    added = scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Hello"}, {"go": "/c"}]})
    assert record_fingerprint(build(tmp_path, added), "a") != base
    held = scenes_with(a={"hold": "2s", "steps": [{"go": "/a"}, {"caption": "Hello"}]})
    assert record_fingerprint(build(tmp_path, held), "a") != base
    step_hold = scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Hello", "hold": "2s"}]})
    assert record_fingerprint(build(tmp_path, step_hold), "a") != base


def test_record_fingerprint_base_url_blur_and_viewport(tmp_path):
    base = record_fingerprint(build(tmp_path), "a")
    assert record_fingerprint(build(tmp_path, viewport="1280x720"), "a") != base
    assert record_fingerprint(build(tmp_path, blur=[".k"]), "a") != base
    assert record_fingerprint(build(tmp_path, base="base_url: http://x\nblur: ['.k']\n"), "a") != base
    assert record_fingerprint(build(tmp_path, base="base_url: http://y\n"), "a") != base


def test_record_fingerprint_tracks_auth_hook(tmp_path):
    (tmp_path / "shared").mkdir()
    hook = tmp_path / "shared" / "auth.py"
    hook.write_text("def cookies(ctx): return []\n")
    base = "base_url: http://x\nauth:\n  hook: auth.py\n"
    before = record_fingerprint(build(tmp_path, base=base), "a")
    hook.write_text("def cookies(ctx): return [1]\n")
    assert record_fingerprint(build(tmp_path, base=base), "a") != before


def test_compose_fingerprint_tracks_still_bytes_hold_and_missing_file(tmp_path):
    scenes = {"a": {"still": "x.png"}}
    sc = build(tmp_path, scenes)
    (tmp_path / "x.png").unlink()  # removed after load
    missing = compose_fingerprint(sc, "a")
    (tmp_path / "x.png").write_bytes(b"1")
    present = compose_fingerprint(build(tmp_path, scenes), "a")
    assert present != missing
    (tmp_path / "x.png").write_bytes(b"2")
    edited = compose_fingerprint(build(tmp_path, scenes), "a")
    assert edited != present
    assert compose_fingerprint(build(tmp_path, {"a": {"still": "x.png", "hold": "5s"}}), "a") != edited
    captioned = {"a": {"still": "x.png", "caption": "C"}}
    assert compose_fingerprint(build(tmp_path, captioned), "a") != edited


def test_compose_fingerprint_blur_only_for_html_and_svg_stills(tmp_path):
    (tmp_path / "x.png").write_bytes(b"1")
    (tmp_path / "x.svg").write_text("<svg/>")
    for still, sensitive in (("x.png", False), ("x.svg", True)):
        scenes = {"a": {"still": still}}
        plain = compose_fingerprint(build(tmp_path, scenes), "a")
        blurred = compose_fingerprint(build(tmp_path, scenes, blur=[".k"]), "a")
        assert (plain != blurred) is sensitive


def test_compose_fingerprint_viewport(tmp_path):
    base = compose_fingerprint(build(tmp_path), "a")
    assert compose_fingerprint(build(tmp_path, viewport="1280x720"), "a") != base


def test_compose_fingerprint_cards(tmp_path):
    (tmp_path / "shared").mkdir(exist_ok=True)
    logo = tmp_path / "shared" / "logo.svg"
    logo.write_text("<svg/>")

    def make(card="Title"):
        return build(tmp_path, base="base_url: http://x\nstyle:\n  logo: logo.svg\n",
                     intro={"card": card}, outro={"card": "Bye"})

    base = compose_fingerprint(make(), "_intro")
    assert compose_fingerprint(make(), "_intro") == base
    assert compose_fingerprint(make("Other"), "_intro") != base
    assert compose_fingerprint(make("Other"), "_outro") == compose_fingerprint(make(), "_outro")
    logo.write_text("<svg id='2'/>")
    assert compose_fingerprint(make(), "_intro") != base
    sc = make()
    edited = compose_fingerprint(sc, "_intro")
    logo.unlink()  # after load: loading now rejects a missing logo
    assert compose_fingerprint(sc, "_intro") != edited  # missing logo must not crash


def test_fingerprints_independent_of_project_location(tmp_path):
    scenes = {"a": {"setup": "s.py", "steps": [{"run": "r.py"}]}, "s": {"still": "bg.png"}}
    base = "base_url: http://x\nauth:\n  hook: auth.py\nstyle:\n  logo: logo.svg\n"
    first = tmp_path / "one"
    first.mkdir()
    (first / "shared").mkdir()
    for name in ("s.py", "r.py"):
        (first / name).write_text("x\n")
    (first / "shared" / "auth.py").write_text("y\n")
    (first / "shared" / "logo.svg").write_text("<svg/>")
    (first / "bg.png").write_bytes(b"png")
    intro = {"card": "T", "background": "bg.png"}
    a = build(first, scenes, base=base, intro=intro)
    second = tmp_path / "two" / "deeper"
    shutil.copytree(first, second)
    b = build(second, scenes, base=base, intro=intro)
    for name in ("a", "s", "_intro"):
        assert record_fingerprint(a, name) == record_fingerprint(b, name)
        assert compose_fingerprint(a, name) == compose_fingerprint(b, name)


def test_sidecar_roundtrip(tmp_path):
    sc = build(tmp_path)
    assert read_sidecar(sc, "a") is None
    write_sidecar(sc, "a", fingerprint="abc")
    data = read_sidecar(sc, "a")
    assert data["format"] == 2 and data["record_fingerprint"] == "abc"
    assert "T" in data["recorded_at"]
    assert "trim_start" not in data and "duration" not in data


def test_read_sidecar_rejects_old_format(tmp_path):
    sc = build(tmp_path)
    clip_dir(sc).mkdir(parents=True)
    sidecar_path(sc, "a").write_text(json.dumps(
        {"fingerprint": record_fingerprint(sc, "a"), "trim_start": 0.5, "duration": 2.0}))
    assert read_sidecar(sc, "a") is None


def test_manifest_roundtrip(tmp_path):
    sc = build(tmp_path)
    assert manifest_path(sc) == tmp_path / ".build" / "t" / "manifest.json"
    assert read_manifest(sc) is None
    write_manifest(sc, {"a": {"record": "r", "compose": "c"}})
    data = read_manifest(sc)
    assert data["scenes"] == {"a": {"record": "r", "compose": "c"}}
    assert "T" in data["built_at"]


def test_status_lifecycle(tmp_path):
    sc = build(tmp_path)
    assert status(sc) == {"a": "missing", "b": "missing"}
    clip_dir(sc).mkdir(parents=True)
    clip_path(sc, "a").write_bytes(b"x")
    assert status(sc)["a"] == "missing"  # clip but no sidecar
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))
    assert status(sc)["a"] == "missing"  # no timeline
    seed_timeline(sc, "a")
    assert status(sc) == {"a": "rebuild", "b": "missing"}  # never built
    take(sc, "b")
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}
    built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_status_step_caption_edit_is_rebuild(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    edited = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Changed"}]}))
    assert status(edited) == {"a": "rebuild", "b": "ok"}


def test_status_scene_caption_edit_is_rebuild(tmp_path):
    scenes = {"a": {"caption": "One", "steps": [{"go": "/a"}]}}
    sc = build(tmp_path, scenes)
    take(sc, "a"), built(sc)
    assert status(sc) == {"a": "ok"}
    assert status(build(tmp_path, {"a": {"caption": "Two", "steps": [{"go": "/a"}]}})) == {"a": "rebuild"}


def test_status_accent_edit_is_rebuild(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    assert status(build(tmp_path, style={"accent": "#123456"})) == {"a": "rebuild", "b": "rebuild"}


def test_status_hold_step_and_blur_edits_are_stale(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    held = scenes_with(a={"hold": "2s", "steps": [{"go": "/a"}, {"caption": "Hello"}]})
    assert status(build(tmp_path, held)) == {"a": "stale", "b": "ok"}
    added = scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Hello"}, {"go": "/c"}]})
    assert status(build(tmp_path, added)) == {"a": "stale", "b": "ok"}
    assert status(build(tmp_path, blur=[".k"])) == {"a": "stale", "b": "stale"}


def test_status_stale_when_run_file_edited(tmp_path):
    (tmp_path / "r.py").write_text("def step(page, ctx): pass\n")
    sc = build(tmp_path, {"a": {"steps": [{"run": "r.py"}]}})
    take(sc, "a"), built(sc)
    assert status(sc) == {"a": "ok"}
    (tmp_path / "r.py").write_text("def step(page, ctx): print(1)\n")
    assert status(build(tmp_path, {"a": {"steps": [{"run": "r.py"}]}})) == {"a": "stale"}


def test_status_rebuild_when_mp4_or_manifest_missing(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    manifest_path(sc).unlink()
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}
    built(sc)
    (tmp_path / "out" / "t.mp4").unlink()
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}


def test_status_rebuild_after_rerecord(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    first = read_sidecar(sc, "a")["take"]
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))  # same fp, a new take
    assert read_sidecar(sc, "a")["take"] != first
    assert status(sc) == {"a": "rebuild", "b": "ok"}  # the mp4 still holds the old take
    built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_status_rebuild_when_manifest_has_other_record_fp(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    manifest = read_manifest(sc)
    manifest["scenes"]["a"]["record"] = "0" * 64
    write_manifest(sc, manifest["scenes"])
    assert status(sc) == {"a": "rebuild", "b": "ok"}


def test_status_sidecar_without_take_is_rebuild_until_built(tmp_path):
    """A sidecar from before takes were tracked: no take id, so status cannot prove ok."""
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    data = json.loads(sidecar_path(sc, "a").read_text())
    del data["take"]
    sidecar_path(sc, "a").write_text(json.dumps(data))
    assert status(sc) == {"a": "rebuild", "b": "ok"}
    built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_status_rebuild_when_scene_order_changes(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    sc.path.write_text(yaml.safe_dump(
        {"extends": "shared/base.yaml", "scenes": {"b": SCENES["b"], "a": SCENES["a"]}},
        sort_keys=False))
    swapped = load_scenario(sc.path)
    assert list(swapped.scenes) == ["b", "a"]
    assert status(swapped) == {"b": "rebuild", "a": "rebuild"}
    dropped = build(tmp_path, {"a": SCENES["a"]})
    assert status(dropped) == {"a": "rebuild"}


def test_status_sidecar_without_clip_is_missing(tmp_path):
    sc = build(tmp_path)
    clip_dir(sc).mkdir(parents=True)
    write_sidecar(sc, "a", fingerprint=record_fingerprint(sc, "a"))
    seed_timeline(sc, "a")
    assert status(sc)["a"] == "missing"


def test_status_old_format_sidecar_is_missing(tmp_path):
    sc = build(tmp_path)
    clip_dir(sc).mkdir(parents=True)
    clip_path(sc, "a").write_bytes(b"x")
    old = {"fingerprint": "f" * 64, "recorded_at": "2026-01-01T00:00:00+00:00",
           "trim_start": 0.5, "duration": 2.0}
    sidecar_path(sc, "a").write_text(json.dumps(old))
    assert status(sc)["a"] == "missing"  # clip, old sidecar, no timeline
    seed_timeline(sc, "a")
    assert status(sc)["a"] == "missing"  # a timeline does not rescue a format-1 sidecar


def test_recorded_truth_table(tmp_path):
    sc = build(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}},
               intro={"card": "T"}, outro={"card": "B"})
    assert [recorded(sc, n) for n in sc.ordered_scene_names()] == [False, True, False, False]


def test_status_cards_and_stills_rebuild_never_missing(tmp_path):
    (tmp_path / "x.png").write_bytes(b"1")
    scenes = {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}}
    sc = build(tmp_path, scenes, intro={"card": "T"}, outro={"card": "B"})
    assert status(sc) == {"_intro": "rebuild", "a": "missing", "s": "rebuild", "_outro": "rebuild"}
    take(sc, "a"), built(sc)
    assert set(status(sc).values()) == {"ok"}


def test_status_card_text_and_still_edits_are_rebuild(tmp_path):
    (tmp_path / "x.png").write_bytes(b"1")
    scenes = {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}}
    sc = build(tmp_path, scenes, intro={"card": "T"}, outro={"card": "B"})
    take(sc, "a"), built(sc)
    edited = build(tmp_path, scenes, intro={"card": "Other"}, outro={"card": "B"})
    assert status(edited) == {"_intro": "rebuild", "a": "ok", "s": "ok", "_outro": "ok"}
    (tmp_path / "x.png").write_bytes(b"2")
    assert status(sc) == {"_intro": "ok", "a": "ok", "s": "rebuild", "_outro": "ok"}


def test_sidecar_and_manifest_writes_are_atomic(tmp_path, monkeypatch):
    import annai.cache as cache
    sc = build(tmp_path)
    take(sc, "a"), built(sc)
    side_before = sidecar_path(sc, "a").read_text()
    manifest_before = manifest_path(sc).read_text()

    def fail(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(cache.os, "replace", fail)
    for write in (lambda: write_sidecar(sc, "a", fingerprint="f"),
                  lambda: write_manifest(sc, {"a": {}})):
        try:
            write()
        except OSError:
            pass
        else:
            raise AssertionError("expected OSError")
    assert sidecar_path(sc, "a").read_text() == side_before
    assert manifest_path(sc).read_text() == manifest_before
    leftovers = [p.name for d in (clip_dir(sc), manifest_path(sc).parent) for p in d.iterdir()
                 if p.name.endswith(".part")]
    assert leftovers == []


# --- settings fingerprint sides (customization Task 2) ------------------------------------

def test_record_side_timing_changes_record_only(tmp_path):
    base = build(tmp_path)
    other = build(tmp_path, timing={"click_pause": "0.6s"})
    assert record_fingerprint(other, "a") != record_fingerprint(base, "a")
    assert compose_fingerprint(other, "a") == compose_fingerprint(base, "a")


def test_compose_side_timing_changes_compose_only(tmp_path):
    base = build(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}},
                 intro={"card": "T"})
    other = build(tmp_path, {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "x.png"}},
                  intro={"card": "T"}, timing={"fade": "0.6s"})
    assert record_fingerprint(other, "a") == record_fingerprint(base, "a")
    for scene in ("a", "s", "_intro"):  # video-wide: every scene, cards and stills too
        assert compose_fingerprint(other, scene) != compose_fingerprint(base, scene)


def test_explicit_default_timing_changes_nothing(tmp_path):
    base = build(tmp_path)
    same = build(tmp_path, timing={"click_pause": "400ms", "fade": 0.4})
    assert record_fingerprint(same, "a") == record_fingerprint(base, "a")
    assert compose_fingerprint(same, "a") == compose_fingerprint(base, "a")


def test_base_timing_counts_like_scenario_timing(tmp_path):
    from_base = build(tmp_path, base="base_url: http://x\ntiming: {settle: 1s}\n")
    from_scenario = build(tmp_path, timing={"settle": "1s"})
    assert record_fingerprint(from_base, "a") == record_fingerprint(from_scenario, "a")


def test_new_scene_style_field_not_in_record_dump(tmp_path):
    base = build(tmp_path)
    styled = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Hello"}],
                                            "style": {"cursor": {}}}))
    assert record_fingerprint(styled, "a") == record_fingerprint(base, "a")
    assert compose_fingerprint(styled, "a") == compose_fingerprint(base, "a")


def _caption_position_status(tmp_path, a_scene, position="top"):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "hook.py").write_text("def step(page, ctx):\n    pass\n")
    scenes = {"a": a_scene, "b": {"steps": [{"go": "/b"}]}}
    sc = build(tmp_path, scenes)
    take(sc, "a"), take(sc, "b"), built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}
    top = build(tmp_path, scenes, style={"caption": {"position": position}})
    return status(top)


def test_status_caption_position_top_is_rebuild_in_a_scene_with_only_clicks(tmp_path):
    assert _caption_position_status(tmp_path, {"steps": [{"go": "/a"}, {"click": "#x"}]}) \
        == {"a": "rebuild", "b": "rebuild"}


def test_status_caption_position_top_is_stale_where_the_scene_can_highlight(tmp_path):
    for i, scene in enumerate(({"steps": [{"go": "/a"}, {"highlight": "#x"}]},
                               {"steps": [{"go": "/a"}, {"run": "hook.py"}]},
                               {"setup": "hook.py", "steps": [{"go": "/a"}]})):
        got = _caption_position_status(tmp_path / str(i), scene)
        assert got == {"a": "stale", "b": "rebuild"}, scene


def test_caption_clearance_is_not_hashed_for_a_bottom_caption(tmp_path):
    (tmp_path / "hook.py").write_text("def step(page, ctx):\n    pass\n")
    scenes = {"a": {"steps": [{"go": "/a"}, {"highlight": "#x"}]}}
    plain = record_fingerprint(build(tmp_path, scenes), "a")
    assert record_fingerprint(build(tmp_path, scenes, style={"caption": {"position": "bottom"}}),
                              "a") == plain


# --- the canvas input ------------------------------------------------------------------------

def _build(tmp_path, name, **extra):
    (tmp_path / name).mkdir()
    return build(tmp_path / name, **extra)


def _compose(sc):
    return {n: compose_fingerprint(sc, n) for n in ("a", "b", "_intro", "_outro")}


def test_canvas_moves_every_scene_compose_only(tmp_path):
    base = _build(tmp_path, "base", intro={"card": "Hi"}, outro={"card": "Bye"},
                 scenes={"a": {"steps": [{"go": "/a"}]}, "b": {"still": "s.png"}})
    wide = _build(tmp_path, "wide", intro={"card": "Hi"}, outro={"card": "Bye"},
                 scenes={"a": {"steps": [{"go": "/a"}]}, "b": {"still": "s.png"}},
                 output={"size": "720p"})
    for name, fp in _compose(base).items():
        assert _compose(wide)[name] != fp, name
    assert record_fingerprint(base, "a") == record_fingerprint(wide, "a")


def test_canvas_equal_to_the_recording_changes_nothing(tmp_path):
    base = _build(tmp_path, "base")
    same = _build(tmp_path, "same", output={"size": "1080p"})  # 1920x1080 is the default viewport
    assert _compose(same) == _compose(base)
    explicit = _build(tmp_path, "x", output={"size": "1920x1080"})
    assert _compose(explicit) == _compose(base)


def test_canvas_aspect_moves_compose_only(tmp_path):
    base = _build(tmp_path, "base")
    tall = _build(tmp_path, "tall", output={"aspect": "9:16"})
    assert compose_fingerprint(tall, "a") != compose_fingerprint(base, "a")
    assert compose_fingerprint(tall, "b") != compose_fingerprint(base, "b")
    assert record_fingerprint(tall, "a") == record_fingerprint(base, "a")


def test_different_canvases_differ(tmp_path):
    one = _build(tmp_path, "one", output={"size": "720p"})
    two = _build(tmp_path, "two", output={"size": "1440p"})
    assert compose_fingerprint(one, "a") != compose_fingerprint(two, "a")


def test_scale_2_without_size_adds_no_canvas_input(tmp_path):
    sc = _build(tmp_path, "two", output={"scale": 2})
    base = _build(tmp_path, "base")
    assert compose_fingerprint(sc, "a") == compose_fingerprint(base, "a")  # scale is record-side


def test_preset_aspects_differ_pairwise(tmp_path):
    fps = [compose_fingerprint(_build(tmp_path, aspect.replace(":", "x"),
                                      output={"size": "1080p", "aspect": aspect}), "a")
           for aspect in ("1:1", "4:5", "9:16")]
    assert len(set(fps)) == 3


def test_explicit_sizes_of_one_width_differ_by_height(tmp_path):
    one = _build(tmp_path, "one", output={"size": "1280x800"})
    two = _build(tmp_path, "two", output={"size": "1280x960"})
    assert compose_fingerprint(one, "a") != compose_fingerprint(two, "a")


# --- zoom ------------------------------------------------------------------------------------

def _zoom_status(tmp_path, a_steps):
    """Build and take SCENES, then return the status after scene a's steps become a_steps."""
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}
    return status(build(tmp_path, scenes_with(a={"steps": a_steps})))


def test_zoom_on_a_click_step_is_rebuild(tmp_path):
    scenes = {"a": {"steps": [{"go": "/a"}, {"click": "#b"}]}}
    sc = build(tmp_path, scenes)
    take(sc, "a"), built(sc)
    zoomed = build(tmp_path, {"a": {"steps": [{"go": "/a"}, {"click": "#b", "zoom": 2}]}})
    assert record_fingerprint(zoomed, "a") == record_fingerprint(sc, "a")
    assert compose_fingerprint(zoomed, "a") != compose_fingerprint(sc, "a")
    assert status(zoomed) == {"a": "rebuild"}


def test_zoom_on_a_caption_step_is_rebuild(tmp_path):
    assert _zoom_status(tmp_path, [{"go": "/a"}, {"caption": "Hello", "zoom": 2}]) == {
        "a": "rebuild", "b": "ok"}


def test_zoom_on_a_hold_step_is_rebuild(tmp_path):
    scenes = {"a": {"steps": [{"go": "/a"}, {"hold": "1s"}]}}
    sc = build(tmp_path, scenes)
    take(sc, "a"), built(sc)
    zoomed = build(tmp_path, {"a": {"steps": [{"go": "/a"}, {"hold": "1s", "zoom": "out"}]}})
    assert status(zoomed) == {"a": "rebuild"}


def test_standalone_zoom_step_is_stale_and_its_value_is_rebuild(tmp_path):
    assert _zoom_status(tmp_path, [{"go": "/a"}, {"caption": "Hello"}, {"zoom": 2}]) == {
        "a": "stale", "b": "ok"}
    scenes = scenes_with(a={"steps": [{"go": "/a"}, {"zoom": 2}]})
    sc = build(tmp_path, scenes)
    take(sc, "a"), take(sc, "b"), built(sc)
    changed = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"zoom": 1.5}]}))
    assert record_fingerprint(changed, "a") == record_fingerprint(sc, "a")
    assert status(changed) == {"a": "rebuild", "b": "ok"}
    out = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"zoom": "out"}]}))
    assert status(out) == {"a": "rebuild", "b": "ok"}


def test_zoom_values_differ_in_the_compose_fingerprint(tmp_path):
    def fp(steps):
        return compose_fingerprint(build(tmp_path, {"a": {"steps": steps}}), "a")
    base = fp([{"go": "/a"}, {"click": "#b"}])
    two = fp([{"go": "/a"}, {"click": "#b", "zoom": 2}])
    out = fp([{"go": "/a"}, {"click": "#b", "zoom": "out"}])
    one = fp([{"go": "/a"}, {"click": "#b", "zoom": 1}])
    on_go = fp([{"go": "/a", "zoom": 2}, {"click": "#b"}])
    assert len({base, two, out, on_go}) == 4
    assert one == out


def test_zoom_style_is_compose_only(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    auto = build(tmp_path, style={"zoom": {"auto": True}})
    assert status(auto) == {"a": "rebuild", "b": "rebuild"}
    scene_only = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Hello"}],
                                                "style": {"zoom": {"scale": 2}}}))
    assert status(scene_only) == {"a": "rebuild", "b": "ok"}


def test_timeline_focus_is_not_a_fingerprint_input(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=1.0, steps=[], captions=[],
                           cursor=[], clicks=[], highlights=[],
                           focus=[(0.5, 1.0, 2.0, 3.0, 4.0)]), timeline_path(sc, "a"))
    assert status(sc) == {"a": "ok", "b": "ok"}


def test_output_paths(tmp_path):
    sc = build(tmp_path)
    assert output_paths(sc, ["mp4", "gif"]) == {"mp4": tmp_path / "out" / "t.mp4",
                                                "gif": tmp_path / "out" / "t.gif"}


def test_manifest_outputs_only_when_not_just_mp4(tmp_path):
    sc = build(tmp_path)
    write_manifest(sc, {})
    assert "outputs" not in read_manifest(sc)
    write_manifest(sc, {}, outputs=("mp4", "gif"))
    assert read_manifest(sc)["outputs"] == ["mp4", "gif"]


def test_status_rebuild_after_deleting_the_gif(tmp_path):
    sc = build(tmp_path, output={"formats": ["mp4", "gif"]})
    take(sc, "a"), take(sc, "b"), built(sc, ["mp4", "gif"])
    assert status(sc) == {"a": "ok", "b": "ok"}
    (tmp_path / "out" / "t.gif").unlink()
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}


def test_status_rebuild_when_formats_change(tmp_path):
    sc = build(tmp_path)
    take(sc, "a"), take(sc, "b"), built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}
    wider = build(tmp_path, output={"formats": ["mp4", "webm"]})
    assert status(wider) == {"a": "rebuild", "b": "rebuild"}
    built(wider, ["mp4", "webm"])
    assert status(wider) == {"a": "ok", "b": "ok"}
    assert status(sc) == {"a": "rebuild", "b": "rebuild"}  # and back: manifest lists webm


def test_status_manifest_without_outputs_is_mp4_only(tmp_path):
    sc = build(tmp_path, output={"formats": ["mp4"]})
    take(sc, "a"), take(sc, "b"), built(sc)
    data = json.loads(manifest_path(sc).read_text())
    assert "outputs" not in data  # an old manifest, as before this field existed
    assert status(sc) == {"a": "ok", "b": "ok"}


def _cfp(tmp_path, **output):
    sc = build(tmp_path, output=output) if output else build(tmp_path)
    return compose_fingerprint(sc, "a")


def test_gif_width_hashes_by_resolved_value(tmp_path):
    base = _cfp(tmp_path, formats=["mp4", "gif"])
    assert _cfp(tmp_path, formats=["mp4", "gif"], gif_width=960, gif_fps=12) == base
    assert _cfp(tmp_path, formats=["mp4", "gif"], gif_width=640) != base
    assert _cfp(tmp_path, formats=["mp4", "gif"], gif_fps=20) != base


def test_gif_keys_ignored_without_gif(tmp_path):
    base = _cfp(tmp_path, formats=["mp4", "webm"])
    assert _cfp(tmp_path, formats=["mp4", "webm"], gif_width=640, gif_fps=20) == base


def test_gif_keys_never_enter_the_record_fingerprint(tmp_path):
    base = build(tmp_path, output={"formats": ["mp4", "gif"]})
    other = build(tmp_path, output={"formats": ["mp4", "gif"], "gif_width": 640, "gif_fps": 20})
    assert compose_fingerprint(other, "a") != compose_fingerprint(base, "a")
    assert record_fingerprint(other, "a") == record_fingerprint(base, "a")
    assert record_fingerprint(other, "a") == record_fingerprint(build(tmp_path), "a")


# --- voice ------------------------------------------------------------------------------------

def test_voice_file_is_a_compose_input(tmp_path):
    (tmp_path / "vo.wav").write_bytes(b"one")
    sc = build(tmp_path, scenes_with(a={**SCENES["a"], "voice": "vo.wav"}))
    (tmp_path / "plain").mkdir()
    plain = build(tmp_path / "plain", SCENES)
    assert record_fingerprint(sc, "a") == record_fingerprint(plain, "a")  # never a re-record
    assert compose_fingerprint(sc, "a") != compose_fingerprint(plain, "a")
    assert compose_fingerprint(sc, "b") == compose_fingerprint(plain, "b")
    take(sc, "a"), take(sc, "b")
    built(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}
    (tmp_path / "vo.wav").write_bytes(b"two")  # a voice file edit: rebuild, not stale
    assert status(sc) == {"a": "rebuild", "b": "ok"}


def test_voice_false_hashes_like_no_voice(tmp_path):
    a = build(tmp_path, scenes_with(a={"steps": [{"go": "/a"}, {"caption": "Hello"}],
                                       "voice": False}))
    (tmp_path / "plain").mkdir()
    plain = build(tmp_path / "plain", SCENES)
    assert compose_fingerprint(a, "a") == compose_fingerprint(plain, "a")
    assert record_fingerprint(a, "a") == record_fingerprint(plain, "a")


def test_card_and_still_voice_are_compose_inputs(tmp_path):
    (tmp_path / "vo.wav").write_bytes(b"one")
    scenes = {"a": {"steps": [{"go": "/a"}]}, "s": {"still": "s.png"}}
    plain = build(tmp_path, scenes, intro={"card": "Hi"})
    voiced = build(tmp_path, {**scenes, "s": {"still": "s.png", "voice": "vo.wav"}},
                   intro={"card": "Hi", "voice": "vo.wav"})
    for name in ("_intro", "s"):
        assert compose_fingerprint(voiced, name) != compose_fingerprint(plain, name)
    before = compose_fingerprint(voiced, "_intro")
    (tmp_path / "vo.wav").write_bytes(b"two")
    assert compose_fingerprint(voiced, "_intro") != before
    # a card without voice keeps its fingerprint: `voice: false` hashes like no key
    quiet = build(tmp_path, scenes, intro={"card": "Hi", "voice": False})
    assert compose_fingerprint(quiet, "_intro") == compose_fingerprint(plain, "_intro")


def test_card_without_voice_keeps_its_golden_compose_fingerprint(tmp_path):
    from compat_fixture import GOLDEN_COMPOSE, project
    sc = load_scenario(project(tmp_path))
    assert sc.intro.voice is None
    assert compose_fingerprint(sc, "_intro") == GOLDEN_COMPOSE["_intro"]
    assert compose_fingerprint(sc, "_outro") == GOLDEN_COMPOSE["_outro"]


def test_file_digest_is_cached_per_path_size_mtime(tmp_path, monkeypatch):
    from pathlib import Path

    from annai import cache
    f = tmp_path / "bed.ogg"
    f.write_bytes(b"audio")
    cache._DIGESTS.clear()
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (reads.append(self), real(self))[1])
    first = cache._file_digest(f)
    assert cache._file_digest(f) == first and len(reads) == 1
    f.write_bytes(b"audio!!")  # a different size is a different key
    assert cache._file_digest(f) != first and len(reads) == 2


# ---- languages ----

def two_lang(tmp_path, name: str = "s", same_text: bool = False):
    """A two-language scenario with one recorded scene whose click locator, caption and
    tts argv are per-language (identical in both when ``same_text``)."""
    def pair(en, es):
        return {"en-us": en, "es-us": en if same_text else es}

    data = {
        "base_url": "http://x", "languages": ["en-us", "es-us"],
        "audio": {"tts": pair(["say-en", "{out}"], ["say-es", "{out}"])},
        "scenes": {"overview": {"steps": [
            {"click": {"role": "button", "name": pair("Add task", "Agregar tarea")},
             "caption": pair("Add a task.", "Agrega una tarea.")},
        ]}},
    }
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def test_language_paths(tmp_path):
    from annai.render import render_dir
    es = load_scenario(two_lang(tmp_path), lang="es-US")
    root = tmp_path
    assert clip_dir(es) == root / ".build" / "s" / "es-us" / "clips"
    assert voice_dir(es) == root / ".build" / "s" / "es-us" / "voice"
    assert render_dir(es) == root / ".build" / "s" / "es-us" / "clips" / "render"
    assert output_path(es) == root / "out" / "s.es-us.mp4"
    assert output_paths(es, ["mp4", "webm", "gif"]) == {
        f: root / "out" / f"s.es-us.{f}" for f in ("mp4", "webm", "gif")}
    assert manifest_path(es) == root / ".build" / "s" / "es-us" / "manifest.json"


def test_dotted_scenario_name_keeps_its_dots(tmp_path):
    es = load_scenario(two_lang(tmp_path, name="tour.v2"), lang="es-us")
    assert output_path(es).name == "tour.v2.es-us.mp4"
    assert manifest_path(es) == es.root / ".build" / "tour.v2" / "es-us" / "manifest.json"


def test_language_enters_record_fingerprint(tmp_path):
    en, es = (load_scenario(two_lang(tmp_path, same_text=True), lang=t) for t in ("en-us", "es-us"))
    assert record_fingerprint(en, "overview") != record_fingerprint(es, "overview")


def _recorded_both(tmp_path):
    path = two_lang(tmp_path)
    for tag in ("en-us", "es-us"):
        sc = load_scenario(path, lang=tag)
        take(sc, "overview")
        built(sc)
    return path


def test_spanish_text_edit_rebuilds_spanish_only(tmp_path):
    path = _recorded_both(tmp_path)
    path.write_text(path.read_text().replace("Agrega una tarea.", "Crea una tarea.")
                    .replace("say-es", "decir-es"))
    en_after, es_after = (load_scenario(path, lang=t) for t in ("en-us", "es-us"))
    assert status(en_after) == {"overview": "ok"}
    assert status(es_after) == {"overview": "rebuild"}


def test_spanish_locator_edit_stales_spanish_only(tmp_path):
    path = _recorded_both(tmp_path)
    path.write_text(path.read_text().replace("Agregar tarea", "Anadir tarea"))
    en_after, es_after = (load_scenario(path, lang=t) for t in ("en-us", "es-us"))
    assert status(en_after) == {"overview": "ok"}
    assert status(es_after) == {"overview": "stale"}


# --- devices: the record fingerprint of touch scenes ---------------------------------------

REC = {"steps": [{"go": "/a"}, {"click": "#b"}]}
_loads = iter(range(10_000))


def load(tmp_path, data):
    """Load ``data`` (base_url added) from a fresh folder under ``tmp_path``."""
    root = tmp_path / f"d{next(_loads)}"
    root.mkdir()
    path = root / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", **data}))
    return load_scenario(path)


def test_device_switch_restales_only_that_scene(tmp_path):
    before = load(tmp_path, {"scenes": {"a": REC, "b": REC}})
    after = load(tmp_path, {"scenes": {"a": REC, "b": {**REC, "device": "phone"}}})
    assert record_fingerprint(after, "a") == record_fingerprint(before, "a")
    assert record_fingerprint(after, "b") != record_fingerprint(before, "b")


def test_phone_and_tablet_scenes_hash_apart(tmp_path):
    phone = load(tmp_path, {"device": "phone", "scenes": {"a": REC}})
    tablet = load(tmp_path, {"device": "tablet", "scenes": {"a": REC}})
    assert record_fingerprint(phone, "a") != record_fingerprint(tablet, "a")


def test_explicit_desktop_and_an_unused_devices_block_change_nothing(tmp_path):
    plain = load(tmp_path, {"scenes": {"a": REC}})
    other = load(tmp_path, {"device": "desktop", "devices": {"phone": {"viewport": "400x860"}},
                            "scenes": {"a": {**REC, "device": "desktop"}}})
    assert record_fingerprint(other, "a") == record_fingerprint(plain, "a")


def test_phone_tuning_restales_phone_scenes_only(tmp_path):
    scenes = {"a": REC, "p": {**REC, "device": "phone"}, "t": {**REC, "device": "tablet"}}
    before = load(tmp_path, {"scenes": scenes})
    after = load(tmp_path, {"devices": {"phone": {"viewport": "400x860"}}, "scenes": scenes})
    assert record_fingerprint(after, "p") != record_fingerprint(before, "p")
    assert record_fingerprint(after, "t") == record_fingerprint(before, "t")
    assert record_fingerprint(after, "a") == record_fingerprint(before, "a")


def test_default_phone_viewport_written_out_changes_nothing(tmp_path):
    scenes = {"p": {**REC, "device": "phone"}}
    before = load(tmp_path, {"scenes": scenes})
    after = load(tmp_path, {"devices": {"phone": {"viewport": "390x844"}}, "scenes": scenes})
    assert record_fingerprint(after, "p") == record_fingerprint(before, "p")


def test_desktop_viewport_does_not_restale_a_phone_scene(tmp_path):
    scenes = {"a": REC, "p": {**REC, "device": "phone"}}
    small = load(tmp_path, {"viewport": "1280x720", "scenes": scenes})
    large = load(tmp_path, {"viewport": "1920x1080", "scenes": scenes})
    assert record_fingerprint(large, "p") == record_fingerprint(small, "p")
    assert record_fingerprint(large, "a") != record_fingerprint(small, "a")


# --- devices: the compose fingerprint of touch and email scenes ----------------------------

def test_compose_device_switch_rebuilds_only_that_scene(tmp_path):
    before = load(tmp_path, {"scenes": {"a": REC, "b": REC}})
    after = load(tmp_path, {"scenes": {"a": REC, "b": {**REC, "device": "phone"}}})
    assert compose_fingerprint(after, "a") == compose_fingerprint(before, "a")
    assert compose_fingerprint(after, "b") != compose_fingerprint(before, "b")
    tablet = load(tmp_path, {"scenes": {"a": REC, "b": {**REC, "device": "tablet"}}})
    assert compose_fingerprint(tablet, "b") != compose_fingerprint(after, "b")


def test_compose_unused_devices_block_changes_nothing(tmp_path):
    plain = load(tmp_path, {"scenes": {"a": REC}})
    other = load(tmp_path, {"device": "desktop", "devices": {"phone": {"viewport": "400x860"}},
                            "scenes": {"a": {**REC, "device": "desktop"}}})
    assert compose_fingerprint(other, "a") == compose_fingerprint(plain, "a")


def test_compose_phone_viewport_rebuilds_phone_scenes_only(tmp_path):
    scenes = {"a": REC, "p": {**REC, "device": "phone"}, "t": {**REC, "device": "tablet"}}
    before = load(tmp_path, {"scenes": scenes})
    after = load(tmp_path, {"devices": {"phone": {"viewport": "400x860"}}, "scenes": scenes})
    assert compose_fingerprint(after, "p") != compose_fingerprint(before, "p")
    assert compose_fingerprint(after, "t") == compose_fingerprint(before, "t")
    assert compose_fingerprint(after, "a") == compose_fingerprint(before, "a")


def _bar_scenes(tmp_path, frame=None):
    """A phone web scene, a phone HTML still, a phone raster still and a desktop scene."""
    root = tmp_path / f"b{len(list(tmp_path.iterdir()))}"
    root.mkdir()
    (root / "s.html").write_text("<p>hi</p>")
    Image.new("RGB", (30, 60)).save(root / "s.png")
    data = {"base_url": "http://localhost:8765",
            "scenes": {"p": {**REC, "start": "/", "device": "phone"},
                       "h": {"still": "s.html", "device": "phone"},
                       "r": {"still": "s.png", "device": "phone"}, "a": REC}}
    if frame:
        data["style"] = {"frame": frame}
    (root / "t.yaml").write_text(yaml.safe_dump(data))
    return load_scenario(root / "t.yaml")


def test_url_false_restales_touch_web_scenes_only(tmp_path):
    before, after = _bar_scenes(tmp_path), _bar_scenes(tmp_path, {"url": False})
    assert record_fingerprint(after, "p") != record_fingerprint(before, "p")  # a taller page
    assert record_fingerprint(after, "a") == record_fingerprint(before, "a")
    text = _bar_scenes(tmp_path, {"url": "taskboard.app"})  # the bar stays: same page
    assert record_fingerprint(text, "p") == record_fingerprint(before, "p")
    assert compose_fingerprint(text, "p") != compose_fingerprint(before, "p")


def test_touch_compose_covers_the_shown_host_and_the_theme(tmp_path):
    names = ("p", "h", "r", "a")
    before = _bar_scenes(tmp_path)
    for frame in ({"host": "taskboard.app"}, {"theme": "dark"}):
        after = _bar_scenes(tmp_path, frame)
        for n in names:
            assert compose_fingerprint(after, n) != compose_fingerprint(before, n), (frame, n)
            assert record_fingerprint(after, n) == record_fingerprint(before, n), (frame, n)


def test_touch_compose_hashes_its_bars(tmp_path, monkeypatch):
    """The bars and the shown host are hashed for touch scenes, never for desktop ones."""
    from annai import cache
    sc = _bar_scenes(tmp_path)
    seen = []
    real = cache._json
    monkeypatch.setattr(cache, "_json", lambda v: seen.append(json.loads(real(v))) or real(v))
    compose_fingerprint(sc, "p")
    assert ["bars", [["status", 28], ["address", 44]], [[0.0, "localhost:8765"]]] in seen
    seen.clear()
    compose_fingerprint(sc, "r")
    assert ["bars", [], None] in seen
    seen.clear()
    compose_fingerprint(sc, "a")
    assert not any(isinstance(v, list) and v and v[0] == "bars" for v in seen)


def _asset_copy(tmp_path, monkeypatch):
    from annai import cache
    assets = tmp_path / "assets"
    shutil.copytree(cache._ASSETS, assets)
    monkeypatch.setattr(cache, "_ASSETS", assets)
    return assets


def _touch(assets, name):
    path = assets / name
    path.write_text(path.read_text() + "<!-- changed -->")


def test_device_html_is_hashed_for_touch_scenes_only(monkeypatch, tmp_path):
    assets = _asset_copy(tmp_path, monkeypatch)
    sc = load(tmp_path, {"style": {"frame": {"window": "browser"}},
                         "scenes": {"a": REC, "p": {**REC, "device": "phone"},
                                    "t": {**REC, "device": "tablet"}}})
    before = {n: compose_fingerprint(sc, n) for n in ("a", "p", "t")}
    _touch(assets, "device.html")
    after = {n: compose_fingerprint(sc, n) for n in ("a", "p", "t")}
    assert {n: before[n] != after[n] for n in before} == {"a": False, "p": True, "t": True}
    _touch(assets, "frame.html")  # touch scenes never hash frame.html (pre-flight F2)
    again = {n: compose_fingerprint(sc, n) for n in ("a", "p", "t")}
    assert {n: after[n] != again[n] for n in after} == {"a": True, "p": False, "t": False}


def test_mail_html_is_hashed_for_email_scenes_only(monkeypatch, tmp_path):
    assets = _asset_copy(tmp_path, monkeypatch)
    root = tmp_path / "m"
    root.mkdir()
    (root / "m.html").write_text("<p>hi</p>")
    path = root / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", "style": {"frame": {"window": "browser"}},
                                    "scenes": {"a": REC, "m": {"still": "m.html",
                                                               "email": {"subject": "x"}},
                                               "s": {"still": "m.html"}}}))
    sc = load_scenario(path)
    names = ("a", "m", "s")
    before = {n: compose_fingerprint(sc, n) for n in names}
    _touch(assets, "mail.html")
    after = {n: compose_fingerprint(sc, n) for n in names}
    assert {n: before[n] != after[n] for n in names} == {"a": False, "m": True, "s": False}
    _touch(assets, "frame.html")
    again = {n: compose_fingerprint(sc, n) for n in names}
    assert {n: after[n] != again[n] for n in names} == {"a": True, "m": False, "s": True}


def test_sms_template_is_hashed_for_sms_scenes_only(monkeypatch, tmp_path):
    assets = _asset_copy(tmp_path, monkeypatch)
    root = tmp_path / "m"
    root.mkdir()
    (root / "m.html").write_text("<p>hi</p>")
    path = root / "t.yaml"
    sms = {"device": "phone", "sms": {"name": "Taskboard", "messages": [{"them": "Hi"}]}}
    path.write_text(yaml.safe_dump({"base_url": "http://x",
                                    "scenes": {"a": REC, "t": sms, "s": {"still": "m.html"}}}))
    sc = load_scenario(path)
    names = ("a", "t", "s")
    before = {n: compose_fingerprint(sc, n) for n in names}
    _touch(assets, "sms.html")
    after = {n: compose_fingerprint(sc, n) for n in names}
    assert {n: before[n] != after[n] for n in names} == {"a": False, "t": True, "s": False}


def test_compose_assets_unchanged():
    from annai import cache
    assert cache.COMPOSE_ASSETS == ("caption.html", "card.html")


# --- email scenes: the compose fingerprint (Task 7) ----------------------------------------

def _mail_scenario(root, scenes, **extra):
    path = root / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", "scenes": scenes, **extra}))
    return load_scenario(path)


def test_email_header_change_rebuilds_only_that_scene(tmp_path):
    (tmp_path / "m.html").write_text("<p>hi</p>")
    scenes = {"a": REC, "m": {"still": "m.html", "email": {"subject": "A"}},
              "n": {"still": "m.html", "email": {"subject": "A"}}}
    before = _mail_scenario(tmp_path, scenes)
    after = _mail_scenario(tmp_path, {**scenes, "m": {"still": "m.html",
                                                      "email": {"subject": "B"}}})
    changed = {n: compose_fingerprint(after, n) != compose_fingerprint(before, n)
               for n in ("a", "m", "n")}
    assert changed == {"a": False, "m": True, "n": False}
    added = _mail_scenario(tmp_path, {**scenes, "m": {"still": "m.html",
                                                      "email": {"subject": "A", "to": "t"}}})
    assert compose_fingerprint(added, "m") != compose_fingerprint(before, "m")


def test_eml_bytes_change_rebuilds_that_scene(tmp_path):
    (tmp_path / "m.eml").write_text("Subject: A\n\nhello\n")
    scenes = {"a": REC, "m": {"still": "m.eml"}}
    before = _mail_scenario(tmp_path, scenes)
    fps = {n: compose_fingerprint(before, n) for n in ("a", "m")}
    (tmp_path / "m.eml").write_text("Subject: B\n\nhello\n")
    after = _mail_scenario(tmp_path, scenes)
    assert compose_fingerprint(after, "a") == fps["a"]
    assert compose_fingerprint(after, "m") != fps["m"]


def test_eml_still_hashes_blur_like_an_html_still(tmp_path):
    (tmp_path / "m.eml").write_text("Subject: A\n\nhello\n")
    plain = _mail_scenario(tmp_path, {"m": {"still": "m.eml"}})
    blurred = _mail_scenario(tmp_path, {"m": {"still": "m.eml"}}, blur=[".k"])
    assert compose_fingerprint(blurred, "m") != compose_fingerprint(plain, "m")


def test_email_key_on_a_still_is_in_the_fingerprint_without_an_eml(tmp_path):
    (tmp_path / "m.html").write_text("<p>hi</p>")
    still = _mail_scenario(tmp_path, {"m": {"still": "m.html"}})
    mail = _mail_scenario(tmp_path, {"m": {"still": "m.html", "email": {}}})
    assert compose_fingerprint(mail, "m") != compose_fingerprint(still, "m")


def test_frame_host_rebuilds_and_never_restales(tmp_path):
    plain = load(tmp_path, {"style": {"frame": {"window": "browser"}}, "scenes": {"a": REC}})
    hosted = load(tmp_path, {"style": {"frame": {"window": "browser", "host": "taskboard.app"}},
                             "scenes": {"a": REC}})
    assert record_fingerprint(hosted, "a") == record_fingerprint(plain, "a")
    assert compose_fingerprint(hosted, "a") != compose_fingerprint(plain, "a")


# --- the caption band: framed captioned scenes rebuild, nothing else moves ------------------

def _sub(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def _band_marker_matters(sc, scene, monkeypatch):
    """Whether the compose fingerprint of ``scene`` depends on the caption band."""
    import annai.cache as cache
    with_band = compose_fingerprint(sc, scene)
    monkeypatch.setattr(cache, "scene_captioned", lambda sc, name, look: False)
    without = compose_fingerprint(sc, scene)
    monkeypatch.undo()
    return with_band != without


def test_caption_band_rebuilds_framed_captioned_scenes_only(tmp_path, monkeypatch):
    scenes = {
        "a": {"steps": [{"go": "/a"}, {"caption": "Hello"}]},          # captioned
        "b": {"steps": [{"go": "/b"}]},                                # no caption
        "p": {"device": "phone", "steps": [{"go": "/p", "caption": "Hi"}]},
        "q": {"device": "phone", "steps": [{"go": "/q"}]},
        "m": {"still": "mail.html", "email": {"subject": "S"}, "caption": "Mail"},
        "n": {"still": "mail.html", "email": {"subject": "S"}},
    }
    framed = build(_sub(tmp_path, "f"), scenes, style={"frame": {"window": "browser"}})
    assert _band_marker_matters(framed, "a", monkeypatch)
    assert not _band_marker_matters(framed, "b", monkeypatch)
    plain = build(_sub(tmp_path, "p"), scenes)  # window: none, but devices and mail still frame
    assert not _band_marker_matters(plain, "a", monkeypatch)
    assert not _band_marker_matters(plain, "b", monkeypatch)
    for sc in (framed, plain):
        assert _band_marker_matters(sc, "p", monkeypatch)
        assert _band_marker_matters(sc, "m", monkeypatch)
        assert not _band_marker_matters(sc, "q", monkeypatch)
        assert not _band_marker_matters(sc, "n", monkeypatch)


def test_caption_band_never_touches_record_fingerprints(tmp_path):
    scenes = {"a": {"steps": [{"go": "/a"}, {"caption": "Hello"}]}}
    plain = build(_sub(tmp_path, "p"), scenes)
    framed = build(_sub(tmp_path, "f"), scenes, style={"frame": {"window": "browser"}})
    assert record_fingerprint(plain, "a") == record_fingerprint(framed, "a")


def _hook_timeline(sc, scene, captions):
    """A timeline whose only captions came from a hook (``ctx.caption``)."""
    path = timeline_path(sc, scene)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_timeline(Timeline(viewport=(390, 772), start=0.0, end=2.0, steps=[],
                           captions=list(captions), cursor=[], clicks=[], highlights=[],
                           device="phone"), path)


def test_hook_captions_count_for_the_caption_layout(tmp_path, monkeypatch):
    from annai.cache import scene_captioned
    from annai.settings import effective_settings
    scenes = {"p": {"device": "phone", "steps": [{"go": "/p"}]},
              "t": {"device": "tablet", "steps": [{"go": "/t"}]},
              "d": {"steps": [{"go": "/d"}]}}
    framed = build(_sub(tmp_path, "f"), scenes, style={"frame": {"window": "browser"}})
    plain = build(_sub(tmp_path, "p"), scenes)
    for sc in (framed, plain):
        for name in "ptd":
            assert not scene_captioned(sc, name, effective_settings(sc, name))
            _hook_timeline(sc, name, [(0.5, "  "), (1.0, "")])  # blank: still none
            assert not scene_captioned(sc, name, effective_settings(sc, name))
            assert not _band_marker_matters(sc, name, monkeypatch)
            _hook_timeline(sc, name, [(0.5, "From a hook")])
    for name in "ptd":
        assert scene_captioned(framed, name, effective_settings(framed, name))
        assert _band_marker_matters(framed, name, monkeypatch)
    for name in "pt":  # devices frame even without a window
        assert scene_captioned(plain, name, effective_settings(plain, name))
        assert _band_marker_matters(plain, name, monkeypatch)
    assert not scene_captioned(plain, "d", effective_settings(plain, "d"))  # unframed
    assert not _band_marker_matters(plain, "d", monkeypatch)


# --- the .build/ layout and the one-time move from clips/ + out/<stem>.json ---

def _legacy_layout(sc):
    """Record and build ``sc`` (scenes a and b), as the new code writes it."""
    take(sc, "a")
    take(sc, "b")
    built(sc)


def _to_legacy(sc):
    """Move what ``sc`` wrote under .build/ to the pre-.build paths."""
    import shutil
    legacy = sc.root / "clips" / sc.name
    if sc.lang is not None:
        legacy = legacy / tag_slug(sc.lang)
    legacy.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(clip_dir(sc)), str(legacy))
    if voice_dir(sc).exists():
        shutil.move(str(voice_dir(sc)), str(legacy / "voice"))
    stem = sc.name if sc.lang is None else f"{sc.name}.{tag_slug(sc.lang)}"
    (sc.root / "out").mkdir(exist_ok=True)
    shutil.move(str(manifest_path(sc)), str(sc.root / "out" / f"{stem}.json"))


def test_build_dir_paths(tmp_path):
    sc = build(tmp_path)
    assert build_dir(sc) == tmp_path / ".build" / "t"
    assert voice_dir(sc) == tmp_path / ".build" / "t" / "voice"
    assert manifest_path(sc) == tmp_path / ".build" / "t" / "manifest.json"
    es = load_scenario(two_lang(tmp_path), lang="es-US")
    assert build_dir(es) == tmp_path / ".build" / "s" / "es-us"


def test_legacy_project_is_migrated_and_still_ok(tmp_path):
    sc = build(tmp_path)
    _legacy_layout(sc)
    assert status(sc) == {"a": "ok", "b": "ok"}
    (voice_dir(sc)).mkdir(parents=True)
    (voice_dir(sc) / "x.wav").write_bytes(b"w")
    _to_legacy(sc)
    assert not clip_dir(sc).exists() and (tmp_path / "out" / "t.json").exists()
    assert status(sc) == {"a": "ok", "b": "ok"}
    assert clip_path(sc, "a").exists() and (voice_dir(sc) / "x.wav").read_bytes() == b"w"
    assert manifest_path(sc).exists() and not (tmp_path / "out" / "t.json").exists()
    assert not (tmp_path / "clips").exists()  # empty legacy dirs are removed
    assert (tmp_path / "out" / "t.mp4").exists()


def test_migration_keeps_nonempty_legacy_dirs(tmp_path):
    sc = build(tmp_path)
    _legacy_layout(sc)
    _to_legacy(sc)
    (tmp_path / "clips" / "other").mkdir()
    (tmp_path / "clips" / "other" / "keep.txt").write_text("k")
    status(sc)
    assert (tmp_path / "clips" / "other" / "keep.txt").exists()


def test_migration_leaves_other_languages_for_their_own_run(tmp_path):
    plain = build(tmp_path)
    _legacy_layout(plain)
    _to_legacy(plain)
    legacy = tmp_path / "clips" / "t"
    (legacy / "es-us").mkdir()  # a language build's folder and manifest, in the old places
    (legacy / "es-us" / "a.webm").write_bytes(b"es")
    (tmp_path / "out" / "t.es-us.json").write_text("{}")
    assert status(plain) == {"a": "ok", "b": "ok"}
    assert clip_path(plain, "a").exists() and not (legacy / "a.webm").exists()
    assert (legacy / "es-us" / "a.webm").read_bytes() == b"es"  # left for its own migration
    assert (tmp_path / "out" / "t.es-us.json").exists()
    assert not (tmp_path / ".build" / "t" / "clips" / "es-us").exists()


def test_language_build_migrates_its_own_folder_and_manifest(tmp_path):
    es = load_scenario(two_lang(tmp_path), lang="es-us")
    take(es, "overview")
    built(es)
    _to_legacy(es)
    assert (tmp_path / "clips" / "s" / "es-us" / "overview.webm").exists()
    assert status(es) == {"overview": "ok"}
    assert clip_path(es, "overview") == tmp_path / ".build" / "s" / "es-us" / "clips" / "overview.webm"
    assert clip_path(es, "overview").exists() and manifest_path(es).exists()
    assert not (tmp_path / "clips").exists() and not (tmp_path / "out" / "s.es-us.json").exists()


def test_migration_resumes_from_a_partial_state(tmp_path):
    sc = build(tmp_path)
    _legacy_layout(sc)
    _to_legacy(sc)
    legacy = tmp_path / "clips" / "t"
    (tmp_path / ".build" / "t" / "clips").mkdir(parents=True)
    shutil.move(str(legacy / "a.webm"), str(tmp_path / ".build" / "t" / "clips" / "a.webm"))
    (legacy / "voice").mkdir()
    (legacy / "voice" / "x.wav").write_bytes(b"w")
    assert status(sc) == {"a": "ok", "b": "ok"}
    assert clip_path(sc, "b").exists() and (voice_dir(sc) / "x.wav").exists()
    assert not (tmp_path / "clips").exists()


def test_migration_says_what_it_moved(tmp_path, capsys):
    sc = build(tmp_path)
    _legacy_layout(sc)
    _to_legacy(sc)
    status(sc)
    assert "annai: moved clips/t -> .build/t/ (new layout)" in capsys.readouterr().err
    status(sc)
    assert capsys.readouterr().err == ""


def test_migration_reports_a_manifest_left_behind(tmp_path, capsys):
    sc = build(tmp_path)
    _legacy_layout(sc)
    _to_legacy(sc)
    manifest_path(sc).parent.mkdir(parents=True, exist_ok=True)
    manifest_path(sc).write_text("{}")
    status(sc)
    err = capsys.readouterr().err
    assert "out/t.json left in place" in err and (tmp_path / "out" / "t.json").exists()


def test_migration_failure_is_a_clear_error_and_loses_nothing(tmp_path, monkeypatch):
    import os
    import pytest
    from annai.cache import MigrationError
    sc = build(tmp_path)
    _legacy_layout(sc)
    _to_legacy(sc)

    def boom(src, dst):
        raise OSError(18, "Invalid cross-device link")
    monkeypatch.setattr(os, "rename", boom)
    with pytest.raises(MigrationError, match=r"cannot move clips/t to \.build/t: Invalid cross-device link; move it by hand"):
        status(sc)
    assert (tmp_path / "clips" / "t" / "a.webm").exists() and (tmp_path / "out" / "t.json").exists()
    monkeypatch.undo()
    assert status(sc) == {"a": "ok", "b": "ok"}  # a later run resumes


def test_status_on_a_fresh_project_creates_no_build_dir(tmp_path):
    sc = build(tmp_path)
    status(sc)
    assert not (tmp_path / ".build").exists()


def test_fresh_project_on_a_read_only_tree_does_not_fail(tmp_path, monkeypatch):
    from pathlib import Path
    sc = build(tmp_path)

    def deny(self, *a, **kw):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "mkdir", deny)
    assert status(sc) == {"a": "missing", "b": "missing"}


def test_manifest_move_failure_names_the_manifest(tmp_path, monkeypatch):
    import os
    import pytest
    from annai.cache import MigrationError
    sc = build(tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "t.json").write_text("{}")
    monkeypatch.setattr(os, "rename", lambda s, d: (_ for _ in ()).throw(OSError(18, "nope")))
    with pytest.raises(MigrationError, match=r"cannot move out/t\.json to \.build/t/manifest\.json: nope; move it by hand"):
        status(sc)

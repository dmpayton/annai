"""The settings schema: leaf parsers, block parsing, precedence, resolve and fingerprint sides."""

import re
import shutil
from pathlib import Path

import pytest
import yaml

from annai.cache import compose_fingerprint, record_fingerprint
from annai.models import ScenarioError, is_safe_color, load_scenario
from annai.settings import (
    AudioLook, CaptionLook, CursorLook, DEFAULT_SETTINGS, FrameLook, HighlightLook, OutputLook, SCENE_STYLE_BLOCKS, ZoomLook, SCHEMA, Settings, Timing, argv, boolean, choice, color,
    color_or_image, duration, effective_settings, effective_tree, existing_file, fingerprint_inputs,
    int_choice, items, length_px_or_percent, merge, number, parse_blocks, resolve, text,
)
from compat_fixture import GOLDEN_COMPOSE, GOLDEN_RECORD, NAMES, project

BASE = Path("/nonexistent-base")


def run(parser, value, base=BASE):
    return parser(value, "blk.k", base)


def fails(parser, value, message, base=BASE):
    with pytest.raises(ScenarioError) as info:
        parser(value, "blk.k", base)
    assert str(info.value) == f"key 'blk.k': {message}"


# --- leaf parsers ----------------------------------------------------------------------------

def test_duration_range_and_grammar():
    p = duration(0, 10)
    assert run(p, "0.6s") == 0.6
    assert run(p, "500ms") == 0.5
    assert run(p, 2) == 2.0
    assert run(p, 0) == 0.0
    assert run(p, "10s") == 10.0
    fails(p, "11s", "must be a number from 0 to 10, got '11s'")
    fails(p, -1, "must be a number from 0 to 10, got -1")
    fails(p, float("nan"), "must be a number from 0 to 10, got nan")
    fails(p, True, "must be a number from 0 to 10, got True")
    fails(p, "soon", "must be a number from 0 to 10, got 'soon'")
    fails(p, [1], "must be a number from 0 to 10, got [1]")


def test_duration_above():
    p = duration(0, 600, above=True)
    assert run(p, "4s") == 4.0
    fails(p, 0, "must be greater than 0, got 0")
    fails(p, "0s", "must be greater than 0, got '0s'")
    fails(p, "601s", "must be a number from 0 to 600, got '601s'")
    q = duration(0.1, 2)
    fails(q, "50ms", "must be a number from 0.1 to 2, got '50ms'")


def test_number():
    p = number(0.5, 3)
    assert run(p, 1) == 1.0 and isinstance(run(p, 1), float)
    assert run(p, 2.5) == 2.5
    fails(p, 7, "must be a number from 0.5 to 3, got 7")
    fails(p, "2", "must be a number from 0.5 to 3, got '2'")
    fails(p, True, "must be a number from 0.5 to 3, got True")
    fails(p, float("inf"), "must be a number from 0.5 to 3, got inf")
    above = number(0, 20000, above=True)
    assert run(above, 1200) == 1200.0
    fails(above, 0, "must be greater than 0, got 0")
    fails(above, -5, "must be greater than 0, got -5")
    fails(above, 20001, "must be a number from 0 to 20000, got 20001")
    whole = number(12, 96, integer=True)
    assert run(whole, 28) == 28 and isinstance(run(whole, 28), int)
    assert run(whole, 28.0) == 28 and isinstance(run(whole, 28.0), int)
    fails(whole, 28.5, "must be a whole number from 12 to 96, got 28.5")
    fails(whole, 100, "must be a whole number from 12 to 96, got 100")
    fails(whole, False, "must be a whole number from 12 to 96, got False")


def test_int_choice():
    p = int_choice(1, 2)
    assert run(p, 2) == 2
    fails(p, 3, "must be one of 1, 2, got 3")
    fails(p, True, "must be one of 1, 2, got True")  # True is not 1
    fails(p, 1.0, "must be one of 1, 2, got 1.0")
    fails(p, "2", "must be one of 1, 2, got '2'")


def test_choice():
    p = choice("top", "bottom")
    assert run(p, "top") == "top"
    fails(p, "left", "must be one of top, bottom, got 'left'")
    fails(p, 1, "must be one of top, bottom, got 1")
    fails(p, True, "must be one of top, bottom, got True")


def test_boolean():
    p = boolean()
    assert run(p, True) is True and run(p, False) is False
    for bad in (1, 0, "yes", "true", None):
        fails(p, bad, "must be true or false")


def test_color():
    p = color()
    assert run(p, " #f43f5e ") == "#f43f5e"
    assert run(p, "rgba(255,255,255,.92)") == "rgba(255,255,255,.92)"
    fails(p, "red;}", "invalid colour 'red;}'")
    fails(p, 5, "invalid colour 5")


def test_color_or_image(tmp_path):
    (tmp_path / "bg.png").write_bytes(b"x")
    p = color_or_image()
    assert run(p, "white", tmp_path) == "white"
    assert run(p, "bg.png", tmp_path) == (tmp_path / "bg.png").resolve()
    fails(p, "nope.png", f"not a colour, and file not found: {(tmp_path / 'nope.png').resolve()}",
          tmp_path)
    fails(p, 3, "must be a colour or an image path", tmp_path)
    fails(p, "  ", "must be a colour or an image path", tmp_path)


def test_existing_file(tmp_path):
    (tmp_path / "m.mp3").write_bytes(b"x")
    p = existing_file()
    assert run(p, "m.mp3", tmp_path) == (tmp_path / "m.mp3").resolve()
    fails(p, "gone.mp3", f"file not found: {(tmp_path / 'gone.mp3').resolve()}", tmp_path)
    fails(p, 3, "must be a file path", tmp_path)


def test_text():
    p = text()
    assert run(p, "Taskboard") == "Taskboard"
    assert run(p, 42) == "42"
    fails(p, True, "must be a string")
    fails(p, ["a"], "must be a string")


def test_items():
    p = items(choice("mp4", "webm", "gif"))
    assert run(p, ["mp4", "gif"]) == ("mp4", "gif")
    fails(p, "mp4", "must be a list")
    fails(p, [], "must not be empty")
    fails(p, ["mp4", "mp4"], "duplicate 'mp4'")
    fails(p, ["mp4", "avi"], "must be one of mp4, webm, gif, got 'avi'")
    loose = items(choice("a", "b"), unique=False, nonempty=False)
    assert run(loose, []) == ()
    assert run(loose, ["a", "a"]) == ("a", "a")


def test_argv():
    p = argv(("out", "text"), ("out",))
    assert run(p, ["piper", "--output_file", "{out}"]) == ("piper", "--output_file", "{out}")
    assert run(p, ["say", "--", "{text}", "-o", "{out}", 1.5]) == (
        "say", "--", "{text}", "-o", "{out}", "1.5")
    fails(p, "piper {out}", "must be a list")
    fails(p, [], "must not be empty")
    fails(p, ["piper"], "needs the placeholder '{out}'")
    fails(p, ["piper", "{out}", "{voice}"], "unknown placeholder '{voice}'")
    fails(p, ["piper", "{out}", True], "must be a list of strings")
    fails(p, ["piper", "{out}", {"a": 1}], "must be a list of strings")
    fails(p, ["piper", "{out}", None], "must be a list of strings")
    fails(p, ["piper", "", "{out}"], "must be a list of non-empty strings")


def test_length_px_or_percent():
    p = length_px_or_percent(200, 4000)
    assert run(p, 900) == 900
    assert run(p, "70%") == "70%"
    assert run(p, " 100% ") == "100%"
    msg = "must be a whole number of px from 200 to 4000 or 'NN%' from 10% to 100%, got {}"
    for bad in (100, 4001, "5%", "101%", "70", True, 900.5, "70 %x"):
        fails(p, bad, msg.format(repr(bad)))


# --- schema, parse_blocks, merge, resolve --------------------------------------------------

TIMING_TABLE = {  # spec §4.2: key -> (default, side)
    "glide_speed": (1600.0, "record"), "glide_min": (0.2, "record"), "glide_max": (0.7, "record"),
    "click_pause": (0.4, "record"), "scroll_pause": (1.2, "record"), "settle": (0.5, "record"),
    "drag_pause": (0.2, "record"), "step_hold": (0.0, "record"),
    "fade": (0.4, "compose"), "caption_fade": (0.15, "compose"), "ripple": (0.35, "compose"),
    "still_hold": (3.0, "compose"), "card_hold": (3.0, "compose"),
}


def test_schema_blocks_and_timing_table():
    assert set(SCHEMA) == {"timing", "output", "audio", "style.caption", "style.cursor",
                           "style.highlight", "style.zoom", "style.frame"}
    assert SCENE_STYLE_BLOCKS == ("caption", "cursor", "highlight", "zoom")
    assert {k: (key.default, key.side) for k, key in SCHEMA["timing"].items()} == TIMING_TABLE


def test_defaults_equal_todays_constants():
    assert DEFAULT_SETTINGS == Settings(timing=Timing())
    assert DEFAULT_SETTINGS == resolve({})
    assert Timing() == Timing(glide_speed=1600.0, glide_min=0.2, glide_max=0.7, click_pause=0.4,
                              scroll_pause=1.2, settle=0.5, drag_pause=0.2, step_hold=0.0, fade=0.4,
                              caption_fade=0.15, ripple=0.35, still_hold=3.0, card_hold=3.0)


@pytest.mark.parametrize("raw,match", [
    ({"glide_speed": 0}, "timing: key 'glide_speed': must be greater than 0, got 0"),
    ({"glide_speed": 30000}, "timing: key 'glide_speed': must be a number from 0 to 20000"),
    ({"click_pause": "11s"}, "timing: key 'click_pause': must be a number from 0 to 10"),
    ({"step_hold": "61s"}, "timing: key 'step_hold': must be a number from 0 to 60"),
    ({"fade": "3s"}, "timing: key 'fade': must be a number from 0 to 2"),
    ({"caption_fade": "2s"}, "timing: key 'caption_fade': must be a number from 0 to 1"),
    ({"ripple": 0}, "timing: key 'ripple': must be a number from 0.1 to 2"),
    ({"still_hold": 0}, "timing: key 'still_hold': must be greater than 0"),
    ({"card_hold": "601s"}, "timing: key 'card_hold': must be a number from 0 to 600"),
    ({"glide_min": "6s"}, "timing: key 'glide_min': must be a number from 0 to 5"),
    ({"bogus": 1}, "timing: unknown key 'bogus'"),
])
def test_parse_timing_errors(raw, match):
    with pytest.raises(ScenarioError) as info:
        parse_blocks(raw, BASE, "timing", ["timing"])
    assert str(info.value).startswith(match)


def test_parse_blocks_values_and_nulls():
    tree = parse_blocks({"fade": "0.6s", "settle": None, "glide_speed": 1200}, BASE, "timing",
                        ["timing"])
    assert tree == {"timing": {"fade": 0.6, "glide_speed": 1200.0}}
    assert parse_blocks({}, BASE, "timing", ["timing"]) == {}


def test_parse_blocks_nested_style():
    """Nested blocks: raw is the style mapping, keys are named block.key."""
    with pytest.raises(ScenarioError, match=r"^style: unknown key 'cursor\.colour'$"):
        parse_blocks({"cursor": {"colour": "red"}}, BASE, "style", ["style.cursor"])
    with pytest.raises(ScenarioError, match=r"^style: key 'cursor': must be a mapping$"):
        parse_blocks({"cursor": 3}, BASE, "style", ["style.cursor"])
    with pytest.raises(ScenarioError, match=r"^style: unknown key 'bogus'$"):
        parse_blocks({"bogus": {}}, BASE, "style", ["style.cursor"])
    assert parse_blocks({"cursor": None, "zoom": {}}, BASE, "style",
                        ["style.cursor", "style.zoom"]) == {}


def test_merge_last_layer_wins_per_key():
    a = {"timing": {"fade": 0.6, "settle": 1.0}}
    b = {"timing": {"fade": 0.8}, "output": {"x": 1}}
    assert merge(a, b) == {"timing": {"fade": 0.8, "settle": 1.0}, "output": {"x": 1}}
    assert merge() == {}
    assert a == {"timing": {"fade": 0.6, "settle": 1.0}}  # inputs untouched


def test_resolve_applies_values_and_cross_key_rule():
    got = resolve({"timing": {"fade": 0.6, "glide_min": 0.3}})
    assert got.timing.fade == 0.6 and got.timing.glide_min == 0.3 and got.timing.settle == 0.5
    with pytest.raises(ScenarioError, match=r"^timing: key 'glide_max': must be at least "
                                            r"glide_min \(0\.8\), got 0\.7$"):
        resolve({"timing": {"glide_min": 0.8}})


# --- precedence through the loader ---------------------------------------------------------

def write(tmp_path, base_extra=None, scenes=None, **extra):
    """A plain scenario, or with ``base_extra`` one extending ``shared/base.yaml`` (which holds
    ``base_url`` and ``base_extra``)."""
    (tmp_path / "shared").mkdir(exist_ok=True)
    (tmp_path / "shared" / "base.yaml").write_text(
        yaml.safe_dump({"base_url": "http://x", **(base_extra or {})}))
    scenes = scenes or {"a": {"steps": [{"go": "/a"}, {"caption": "Hi"}]}}
    head = {"base_url": "http://x"} if base_extra is None else {"extends": "shared/base.yaml"}
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({**head, "scenes": scenes, **extra}))
    return path


def test_precedence_base_then_scenario_per_key_null_does_not_override(tmp_path):
    sc = load_scenario(write(tmp_path, {"timing": {"fade": "0.6s", "settle": "1s"}},
                             timing={"fade": "0.8s", "settle": None, "click_pause": "0.5s"}))
    assert effective_tree(sc) == {"timing": {"fade": 0.8, "settle": 1.0, "click_pause": 0.5}}
    t = effective_settings(sc, "a").timing
    assert (t.fade, t.settle, t.click_pause, t.ripple) == (0.8, 1.0, 0.5, 0.35)


def test_glide_max_below_glide_min_after_merge_is_error(tmp_path):
    with pytest.raises(ScenarioError, match=r"timing: key 'glide_max': must be at least glide_min"):
        load_scenario(write(tmp_path, {"timing": {"glide_min": "0.5s"}},
                            timing={"glide_max": "0.3s"}))


def test_effective_tree_scene_layer(tmp_path):
    sc = load_scenario(write(tmp_path, timing={"fade": "0.8s"}))
    sc.scenes["a"].style = {"style.cursor": {"size": 2.0}}  # what Task 5 will parse
    sc.settings = {"style.cursor": {"size": 1.5, "style": "dot"}}
    assert effective_tree(sc, "a")["style.cursor"] == {"size": 2.0, "style": "dot"}
    assert effective_tree(sc, None)["style.cursor"] == {"size": 1.5, "style": "dot"}
    assert effective_tree(sc, "_intro")["style.cursor"] == {"size": 1.5, "style": "dot"}


# --- fingerprints --------------------------------------------------------------------------

def test_fingerprint_inputs_only_non_defaults(tmp_path):
    sc = load_scenario(write(tmp_path, timing={"fade": "0.4s", "click_pause": "0.6s",
                                               "ripple": "0.5s"}))
    assert fingerprint_inputs(sc, "a", "record") == ({"timing.click_pause": 0.6}, [])
    assert fingerprint_inputs(sc, "a", "compose") == ({"timing.ripple": 0.5}, [])


# Every schema key written out with its default value (contextual defaults included, once later
# tasks add them). Writing these must leave the golden fingerprints alone.
DEFAULTS_YAML: dict = {
    "style": {"caption": {"position": "bottom", "size": 31, "color": "#fff",
                          "background": "rgba(20,16,24,.86)", "max_width": None, "margin": 22},
              # ripple_color is written as the accent (the fixture's), which is the default
              "cursor": {"style": "arrow", "size": 1.0, "ripple": True,
                         "ripple_color": "#e8590c"},
              # highlight.color likewise: the accent written out
              "highlight": {"color": "#e8590c", "padding": 6, "ring": True, "spotlight": False,
                            "dim": 0.55},
              # the contextual defaults without a window
              "frame": {"window": "none", "title": None, "url": True, "host": None, "theme": "light",
                        "padding": 0, "radius": 12, "shadow": True, "background": "#000"},
              # `on` in another order is the same set
              "zoom": {"auto": False, "scale": 1.8, "max_scale": 2.5, "ease": "0.6s",
                       "easing": "ease-in-out", "linger": "1200ms",
                       "on": ["highlight", "select", "fill", "click"]}},
    "timing": {
        "glide_speed": 1600, "glide_min": "0.2s", "glide_max": "700ms", "click_pause": "0.4s",
        "scroll_pause": "1.2s", "settle": "0.5s", "drag_pause": "0.2s", "step_hold": 0,
        "fade": "0.4s", "caption_fade": "150ms", "ripple": "0.35s", "still_hold": "3s",
        "card_hold": 3,
    },
    "output": {"scale": 1, "size": None, "aspect": None, "formats": ["mp4"],
               "gif_width": None, "gif_fps": 12},
    "audio": {"music": None, "music_volume": 0.25, "music_fade": "1s", "music_loop": True,
              "duck": 0.35, "voice_volume": 1, "voice": False, "tts": None, "say": {}},
}

# A non-default value for every schema key ("block.key").
SAMPLES: dict = {
    "timing.glide_speed": 1200, "timing.glide_min": "0.3s", "timing.glide_max": "1s",
    "timing.click_pause": "0.6s", "timing.scroll_pause": "1.5s", "timing.settle": "0.8s",
    "timing.drag_pause": "0.3s", "timing.step_hold": "0.5s", "timing.fade": "0.6s",
    "timing.caption_fade": "0.25s", "timing.ripple": "0.5s", "timing.still_hold": "4s",
    "timing.card_hold": "3.5s",
    "style.caption.position": "top", "style.caption.size": 40, "style.caption.color": "#000000",
    "style.caption.background": "#ffffff", "style.caption.max_width": "70%",
    "style.caption.margin": 40,
    "style.cursor.style": "hand", "style.cursor.size": 1.5, "style.cursor.ripple": False,
    "style.cursor.ripple_color": "#f59e0b",
    "style.highlight.color": "#f43f5e", "style.highlight.padding": 10,
    "style.highlight.ring": False, "style.highlight.spotlight": True, "style.highlight.dim": 0.6,
    "output.scale": 2, "output.size": "1440p", "output.aspect": "9:16",
    "output.formats": ["gif", "mp4"], "output.gif_width": 640, "output.gif_fps": 20,
    "style.frame.window": "browser", "style.frame.title": "Taskboard", "style.frame.host": "taskboard.app",
    "style.frame.url": False, "style.frame.theme": "dark", "style.frame.padding": 64,
    "style.frame.radius": 20, "style.frame.shadow": False, "style.frame.background": "#334155",
    "style.zoom.auto": True, "style.zoom.scale": 2, "style.zoom.max_scale": 3,
    "style.zoom.ease": "1s", "style.zoom.easing": "linear", "style.zoom.linger": "2s",
    "style.zoom.on": ["click", "hover"],
    # a file key: test_schema_sides creates it next to the scenario
    "audio.music": "bed.wav", "audio.music_volume": 0.5, "audio.music_fade": "2s",
    "audio.music_loop": False, "audio.duck": 0.6, "audio.voice_volume": 1.5,
    "audio.voice": "captions", "audio.tts": ["piper", "--output_file", "{out}"],
    "audio.say": {"SJVAir": "S J V Air"},
}

# Keys whose sample needs another key to load: set in both scenarios, so only the key moves.
CONTEXT: dict = {
    "audio.voice": {"audio": {"tts": ["piper", "--output_file", "{out}"]}},
}

# "block.key" -> why it does not move exactly its own side's fingerprint.
EXCEPTIONS: dict[str, str] = {
    "style.caption.position": "moves the compose fingerprint always, and the record fingerprint "
                              "only in a scene with a highlight step, a run step or a setup",
    "output.gif_width": "hashed by resolved value, and only when gif is in output.formats",
    "output.gif_fps": "hashed by resolved value, and only when gif is in output.formats",
    "output.scale": "record for recorded scenes, compose for cards/stills",
}


def all_keys() -> list[str]:
    return [f"{block}.{key}" for block, keys in SCHEMA.items() for key in keys]


def nest(block: str, key: str, value) -> dict:
    """The YAML that sets ``block.key``: ``timing: {key: v}`` or ``style: {cursor: {key: v}}``."""
    inner = {key: value}
    for part in reversed(block.split(".")):
        inner = {part: inner}
    return inner


def deep_merge(base: dict, more: dict) -> dict:
    out = dict(base)
    for k, v in more.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def at(tree: dict, block: str) -> dict:
    for part in block.split("."):
        tree = tree.get(part) or {}
    return tree


def test_tables_cover_the_schema():
    assert {b: sorted(at(DEFAULTS_YAML, b)) for b in SCHEMA} == {b: sorted(SCHEMA[b]) for b in SCHEMA}
    assert sorted(SAMPLES) == sorted(all_keys())
    assert set(EXCEPTIONS) <= set(all_keys())


@pytest.mark.parametrize("where", ["scenario", "base"])
def test_explicit_defaults(tmp_path, where):
    path = project(tmp_path)
    target = path if where == "scenario" else path.parent / "base.yaml"
    target.write_text(yaml.safe_dump(deep_merge(yaml.safe_load(target.read_text()), DEFAULTS_YAML)))
    sc = load_scenario(path)
    assert effective_settings(sc) == DEFAULT_SETTINGS
    assert {n: record_fingerprint(sc, n) for n in NAMES} == GOLDEN_RECORD
    assert {n: compose_fingerprint(sc, n) for n in NAMES} == GOLDEN_COMPOSE


@pytest.mark.parametrize("dotted", sorted(SAMPLES))
def test_schema_sides(tmp_path, dotted):
    block, key = dotted.rsplit(".", 1)
    base_dir, other_dir = tmp_path / "base", tmp_path / "other"
    base_dir.mkdir()
    other_dir.mkdir()
    context = CONTEXT.get(dotted, {})
    before = load_scenario(write(base_dir, **context))
    if SCHEMA[block][key].is_file and not is_safe_color(SAMPLES[dotted]):
        (other_dir / SAMPLES[dotted]).write_bytes(b"RIFF")
    after = load_scenario(write(other_dir, **deep_merge(context, nest(block, key, SAMPLES[dotted]))))
    moved = {side for side, fp in (("record", record_fingerprint), ("compose", compose_fingerprint))
             if fp(before, "a") != fp(after, "a")}
    if dotted in EXCEPTIONS:
        pytest.skip(EXCEPTIONS[dotted])
    assert moved == {SCHEMA[block][key].side}


def test_fingerprint_inputs_paths_are_files(tmp_path):
    """An is_file key that differs from the default lands in the file list."""
    (tmp_path / "m.mp3").write_bytes(b"x")
    sc = load_scenario(write(tmp_path, audio={"music": "m.mp3"}))
    music = (tmp_path / "m.mp3").resolve()
    assert fingerprint_inputs(sc, "a", "compose") == ({"audio.music": music}, [music])
    assert fingerprint_inputs(sc, "a", "record") == ({}, [])
    (tmp_path / "plain").mkdir()
    plain = load_scenario(write(tmp_path / "plain"))
    assert compose_fingerprint(sc, "a") != compose_fingerprint(plain, "a")


def test_music_bytes_rebuild_not_stale(tmp_path):
    (tmp_path / "m.wav").write_bytes(b"one")
    sc = load_scenario(write(tmp_path, audio={"music": "m.wav"}))
    before = (record_fingerprint(sc, "a"), compose_fingerprint(sc, "a"))
    (tmp_path / "m.wav").write_bytes(b"two")
    assert record_fingerprint(sc, "a") == before[0]
    assert compose_fingerprint(sc, "a") != before[1]


# --- audio -----------------------------------------------------------------------------------

def test_audio_defaults():
    assert DEFAULT_SETTINGS.audio == AudioLook(music=None, music_volume=0.25, music_fade=1.0,
                                               music_loop=True, duck=0.35, voice_volume=1.0)
    assert DEFAULT_SETTINGS.audio.tts is None


def test_tts_is_an_argv_tuple_and_a_compose_input(tmp_path):
    sc = load_scenario(write(tmp_path, audio={"tts": ["espeak-ng", "-w", "{out}", "--stdin"]}))
    assert effective_settings(sc).audio.tts == ("espeak-ng", "-w", "{out}", "--stdin")
    assert fingerprint_inputs(sc, "a", "compose") == (
        {"audio.tts": ("espeak-ng", "-w", "{out}", "--stdin")}, [])


def test_tts_in_a_base_lets_scenes_speak_captions(tmp_path):
    path = write(tmp_path, {"audio": {"tts": ["piper", "{out}"]}}, audio={"voice": "captions"})
    assert effective_settings(load_scenario(path)).audio.voice == "captions"


def test_music_path_is_relative_to_the_scenario(tmp_path):
    (tmp_path / "brand").mkdir()
    (tmp_path / "brand" / "bed.mp3").write_bytes(b"x")
    sc = load_scenario(write(tmp_path, audio={"music": "brand/bed.mp3", "music_fade": "1.5s"}))
    look = effective_settings(sc).audio
    assert look.music == (tmp_path / "brand" / "bed.mp3").resolve()
    assert look.music_fade == 1.5


def test_music_in_a_base_is_relative_to_the_base(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "bed.wav").write_bytes(b"x")
    path = write(tmp_path, {"audio": {"music": "bed.wav"}})
    assert effective_settings(load_scenario(path)).audio.music == (tmp_path / "shared" / "bed.wav").resolve()


@pytest.mark.parametrize("raw,match", [
    ({"music": "nope.mp3"}, "audio: key 'music': file not found"),
    ({"music": 3}, "audio: key 'music': must be a file path"),
    ({"music_volume": 1.5}, "audio: key 'music_volume': must be a number from 0 to 1"),
    ({"music_volume": -0.1}, "audio: key 'music_volume': must be a number from 0 to 1"),
    ({"music_fade": "11s"}, "audio: key 'music_fade': must be a number from 0 to 10"),
    ({"music_loop": "yes"}, "audio: key 'music_loop': must be true or false"),
    ({"duck": 2}, "audio: key 'duck': must be a number from 0 to 1"),
    ({"voice_volume": 2.5}, "audio: key 'voice_volume': must be a number from 0 to 2"),
    ({"volume": 1}, "unknown key 'audio.volume'"),
    ({"tts": ["piper"]}, "audio: key 'tts': needs the placeholder '{out}'"),
    ({"tts": ["piper", "{out}", "{voice}"]}, "audio: key 'tts': unknown placeholder '{voice}'"),
    ({"tts": []}, "audio: key 'tts': must not be empty"),
    ({"tts": "piper {out}"}, "audio: key 'tts': must be an argv list or a preset"),
    ({"tts": 3}, "audio: key 'tts': must be a list"),
    ({"tts": ["piper", {"x": 1}, "{out}"]}, "audio: key 'tts': must be a list of strings"),
    ({"tts": ["piper", "", "{out}"]}, "audio: key 'tts': must be a list of non-empty strings"),
])
def test_audio_errors(tmp_path, raw, match):
    with pytest.raises(ScenarioError, match=re.escape(match)):
        load_scenario(write(tmp_path, audio=raw))


def test_audio_is_not_a_scene_style_block(tmp_path):
    (tmp_path / "m.wav").write_bytes(b"x")
    with pytest.raises(ScenarioError):
        load_scenario(write(tmp_path, scenes={"a": {"steps": [{"go": "/a"}],
                                                    "style": {"audio": {"music": "m.wav"}}}}))


# --- style.caption ---------------------------------------------------------------------------

CAPTION = ["style.caption"]


@pytest.mark.parametrize("raw,match", [
    ({"position": "middle"}, "style: key 'caption.position': must be one of top, bottom"),
    ({"size": 11}, "style: key 'caption.size': must be a whole number from 12 to 96"),
    ({"size": 97}, "style: key 'caption.size': must be a whole number from 12 to 96"),
    ({"size": 20.5}, "style: key 'caption.size': must be a whole number from 12 to 96"),
    ({"margin": -1}, "style: key 'caption.margin': must be a whole number from 0 to 400"),
    ({"margin": 401}, "style: key 'caption.margin': must be a whole number from 0 to 400"),
    ({"max_width": 100}, "style: key 'caption.max_width': must be a whole number of px from 200"),
    ({"max_width": "5%"}, "style: key 'caption.max_width': must be a whole number of px from 200"),
    ({"color": "red;}"}, "style: key 'caption.color': invalid colour"),
    ({"background": "url(x)"}, "style: key 'caption.background': invalid colour"),
    ({"bogus": 1}, "style: unknown key 'caption.bogus'"),
])
def test_parse_caption_errors(raw, match):
    with pytest.raises(ScenarioError) as info:
        parse_blocks({"caption": raw}, BASE, "style", CAPTION)
    assert str(info.value).startswith(match)


def test_caption_defaults_and_resolve():
    look = DEFAULT_SETTINGS.caption
    assert (look.position, look.size, look.color, look.background, look.max_width, look.margin,
            look.template) == ("bottom", 31, "#fff", "rgba(20,16,24,.86)", None, 22, None)
    tree = parse_blocks({"caption": {"size": 40, "max_width": "70%"}}, BASE, "style", CAPTION)
    assert resolve(tree).caption.size == 40 and resolve(tree).caption.max_width == "70%"


def test_caption_template_from_style_reaches_settings(tmp_path):
    (tmp_path / "c.html").write_text("<div id=wrap>{{text}}</div>")
    sc = load_scenario(write(tmp_path, style={"caption_template": "c.html"}))
    assert effective_settings(sc, "a").caption.template == (tmp_path / "c.html").resolve()
    (tmp_path / "x").mkdir()
    assert effective_settings(load_scenario(write(tmp_path / "x")), "a").caption.template is None


@pytest.mark.parametrize("body,match", [
    ("<div id=wrap>no text</div>", "key 'caption_template': needs a {{text}} placeholder"),
    ("<div id=wrap>{{text}} {{x}}</div>", "key 'caption_template': unknown placeholder '{{x}}'"),
])
def test_caption_template_load_errors(tmp_path, body, match):
    (tmp_path / "c.html").write_text(body)
    with pytest.raises(ScenarioError) as info:
        load_scenario(write(tmp_path, style={"caption_template": "c.html"}))
    assert match in str(info.value)


def test_caption_template_must_exist_and_be_utf8(tmp_path):
    with pytest.raises(ScenarioError, match="key 'caption_template': file not found"):
        load_scenario(write(tmp_path, style={"caption_template": "nope.html"}))
    (tmp_path / "c.html").write_bytes(b"\xff\xfe{{text}}")
    with pytest.raises(ScenarioError, match="key 'caption_template': cannot read"):
        load_scenario(write(tmp_path, style={"caption_template": "c.html"}))


def test_caption_template_bytes_are_a_compose_input(tmp_path):
    (tmp_path / "c.html").write_text("<div id=wrap>{{text}}</div>")
    sc = load_scenario(write(tmp_path, style={"caption_template": "c.html"}))
    before = compose_fingerprint(sc, "a")
    (tmp_path / "c.html").write_text("<div id=wrap>{{text}}!</div>")
    assert compose_fingerprint(sc, "a") != before
    (tmp_path / "x").mkdir()
    assert before != compose_fingerprint(load_scenario(write(tmp_path / "x")), "a")


HIGHLIGHT = {"a": {"steps": [{"go": "/a"}, {"highlight": "#t"}]}}
RUNNER = {"a": {"steps": [{"go": "/a"}, {"run": "r.py"}]}}
SETUP = {"a": {"setup": "s.py", "steps": [{"go": "/a"}]}}
CLICKS = {"a": {"steps": [{"go": "/a"}, {"click": "#b"}]}}


def _hooks(tmp_path):
    for name in ("r.py", "s.py"):
        (tmp_path / name).write_text("def step(page, ctx):\n    pass\n" if name == "r.py"
                                     else "def setup(page, ctx):\n    pass\n")


@pytest.mark.parametrize("scenes,clearance", [
    (HIGHLIGHT, True), (RUNNER, True), (SETUP, True), (CLICKS, False)])
def test_caption_clearance_input_only_for_top_in_scenes_that_can_highlight(
        tmp_path, scenes, clearance):
    _hooks(tmp_path)
    sc = load_scenario(write(tmp_path, scenes=scenes, style={"caption": {"position": "top"}}))
    inputs, _ = fingerprint_inputs(sc, "a", "record")
    assert inputs == ({"caption_clearance": "top"} if clearance else {})
    (tmp_path / "b").mkdir()
    _hooks(tmp_path / "b")
    bottom = load_scenario(write(tmp_path / "b", scenes=scenes))
    assert fingerprint_inputs(bottom, "a", "record") == ({}, [])
    compose, _ = fingerprint_inputs(sc, "a", "compose")
    assert compose == {"style.caption.position": "top"}
    changed = record_fingerprint(sc, "a") != record_fingerprint(bottom, "a")
    assert changed is clearance


# --- style.cursor ----------------------------------------------------------------------------

CURSOR = ["style.cursor"]


@pytest.mark.parametrize("raw,match", [
    ({"style": "pointer"}, "style: key 'cursor.style': must be one of arrow, hand, dot, none"),
    ({"size": 0.4}, "style: key 'cursor.size': must be a number from 0.5 to 3"),
    ({"size": 3.1}, "style: key 'cursor.size': must be a number from 0.5 to 3"),
    ({"size": "big"}, "style: key 'cursor.size': must be a number from 0.5 to 3"),
    ({"ripple": "yes"}, "style: key 'cursor.ripple': must be true or false"),
    ({"ripple_color": "red;}"}, "style: key 'cursor.ripple_color': invalid colour"),
    ({"bogus": 1}, "style: unknown key 'cursor.bogus'"),
])
def test_parse_cursor_errors(raw, match):
    with pytest.raises(ScenarioError) as info:
        parse_blocks({"cursor": raw}, BASE, "style", CURSOR)
    assert str(info.value).startswith(match)


def test_cursor_defaults_and_resolve():
    look = DEFAULT_SETTINGS.cursor
    assert (look.style, look.size, look.ripple, look.ripple_color) == ("arrow", 1.0, True, None)
    tree = parse_blocks({"cursor": {"style": "dot", "size": 2, "ripple_color": "#0f0"}},
                        BASE, "style", CURSOR)
    assert resolve(tree).cursor == CursorLook(style="dot", size=2.0, ripple=True, ripple_color="#0f0")


def test_cursor_scene_override_is_per_key(tmp_path):
    sc = load_scenario(write(tmp_path, style={"cursor": {"style": "hand", "size": 2}},
                             scenes={"a": {"steps": [{"go": "/"}],
                                           "style": {"cursor": {"style": "none"}}},
                                     "b": {"steps": [{"go": "/"}]}}))
    assert effective_settings(sc, "a").cursor == CursorLook(style="none", size=2.0)
    assert effective_settings(sc, "b").cursor == CursorLook(style="hand", size=2.0)


def test_ripple_color_equal_to_the_accent_is_the_default(tmp_path):
    sc = load_scenario(write(tmp_path, style={"accent": "#f59e0b",
                                              "cursor": {"ripple_color": "#F59E0B"}}))
    assert effective_settings(sc).cursor.ripple_color is None
    sc = load_scenario(write(tmp_path, style={"cursor": {"ripple_color": "#f59e0b"}}))
    assert effective_settings(sc).cursor.ripple_color == "#f59e0b"


# --- style.highlight -------------------------------------------------------------------------

HIGHLIGHT = ["style.highlight"]


@pytest.mark.parametrize("raw,match", [
    ({"color": "red;}"}, "style: key 'highlight.color': invalid colour"),
    ({"padding": -1}, "style: key 'highlight.padding': must be a whole number from 0 to 64"),
    ({"padding": 65}, "style: key 'highlight.padding': must be a whole number from 0 to 64"),
    ({"padding": 2.5}, "style: key 'highlight.padding': must be a whole number from 0 to 64"),
    ({"ring": "no"}, "style: key 'highlight.ring': must be true or false"),
    ({"spotlight": 1}, "style: key 'highlight.spotlight': must be true or false"),
    ({"dim": 0.05}, "style: key 'highlight.dim': must be a number from 0.1 to 0.9"),
    ({"dim": 0.95}, "style: key 'highlight.dim': must be a number from 0.1 to 0.9"),
    ({"glow": 1}, "style: unknown key 'highlight.glow'"),
])
def test_parse_highlight_errors(raw, match):
    with pytest.raises(ScenarioError) as info:
        parse_blocks({"highlight": raw}, BASE, "style", HIGHLIGHT)
    assert str(info.value).startswith(match)


def test_highlight_defaults_and_resolve():
    assert DEFAULT_SETTINGS.highlight == HighlightLook(color=None, padding=6, ring=True,
                                                       spotlight=False, dim=0.55)
    tree = parse_blocks({"highlight": {"color": "#f43f5e", "padding": 10, "spotlight": True,
                                       "dim": 0.6}}, BASE, "style", HIGHLIGHT)
    assert resolve(tree).highlight == HighlightLook(color="#f43f5e", padding=10, ring=True,
                                                    spotlight=True, dim=0.6)


def test_highlight_scene_override_is_per_key(tmp_path):
    sc = load_scenario(write(tmp_path, style={"highlight": {"padding": 10, "spotlight": True}},
                             scenes={"a": {"steps": [{"go": "/"}],
                                           "style": {"highlight": {"ring": False}}},
                                     "b": {"steps": [{"go": "/"}]}}))
    assert effective_settings(sc, "a").highlight == HighlightLook(padding=10, ring=False, spotlight=True)
    assert effective_settings(sc, "b").highlight == HighlightLook(padding=10, spotlight=True)


def test_highlight_color_equal_to_the_accent_is_the_default(tmp_path):
    sc = load_scenario(write(tmp_path, style={"accent": "#f59e0b",
                                              "highlight": {"color": "#F59E0B"}}))
    assert effective_settings(sc).highlight.color is None
    sc = load_scenario(write(tmp_path, style={"highlight": {"color": "#f59e0b"}}))
    assert effective_settings(sc).highlight.color == "#f59e0b"


def test_output_scale(tmp_path):
    assert DEFAULT_SETTINGS.output.scale == 1
    sc = load_scenario(write(tmp_path, output={"scale": 2}))
    assert effective_settings(sc).output.scale == 2
    assert effective_settings(sc, "a").output.scale == 2
    assert fingerprint_inputs(sc, "a", "record") == ({"output.scale": 2}, [])
    assert fingerprint_inputs(sc, "a", "compose") == ({}, [])


@pytest.mark.parametrize("size", ["720p", "1080p", "1440p", "4k", "1280x800", "640X360"])
def test_output_size_accepts(tmp_path, size):
    sc = load_scenario(write(tmp_path, output={"size": size}))
    assert effective_settings(sc).output.size == size.replace("X", "x")


@pytest.mark.parametrize("bad", ["480p", "1281x720", "0x720", "-2x720", "1280", 1080, True, ""])
def test_output_size_rejects(tmp_path, bad):
    with pytest.raises(ScenarioError, match=r"output: key 'size': must be one of 720p"):
        load_scenario(write(tmp_path, output={"size": bad}))


@pytest.mark.parametrize("size", ["7682x720", "1280x7682", "8000x8000"])
def test_output_size_caps_each_side(tmp_path, size):
    with pytest.raises(ScenarioError, match=r"output: key 'size': each side must be at most 7680 px, "
                                            rf"got '{size}'"):
        load_scenario(write(tmp_path, output={"size": size}))


def test_output_size_at_the_cap(tmp_path):
    sc = load_scenario(write(tmp_path, output={"size": "7680x4320"}))
    assert effective_settings(sc).output.size == "7680x4320"


@pytest.mark.parametrize("aspect", ["16:9", "9:16", "1:1", "4:5"])
def test_output_aspect_accepts(tmp_path, aspect):
    sc = load_scenario(write(tmp_path, output={"aspect": aspect}))
    assert effective_settings(sc).output.aspect == aspect


def test_output_aspect_rejects(tmp_path):
    with pytest.raises(ScenarioError, match=r"output: key 'aspect': must be one of 16:9, 9:16"):
        load_scenario(write(tmp_path, output={"aspect": "3:2"}))


def test_output_explicit_size_with_aspect(tmp_path):
    with pytest.raises(ScenarioError,
                       match=r"output: key 'aspect': cannot be combined with an explicit size"):
        load_scenario(write(tmp_path, output={"size": "1280x720", "aspect": "16:9"}))
    # a preset composes with aspect
    (tmp_path / "ok").mkdir()
    sc = load_scenario(write(tmp_path / "ok", output={"size": "1080p", "aspect": "1:1"}))
    assert effective_settings(sc).output.aspect == "1:1"


def test_output_canvas_keys_are_not_hashed_by_value(tmp_path):
    sc = load_scenario(write(tmp_path, output={"size": "1080p", "aspect": "9:16"}))
    assert fingerprint_inputs(sc, "a", "compose") == ({}, [])


@pytest.mark.parametrize("bad", [3, 0, "2", 2.0, True])
def test_output_scale_rejects_other_values(tmp_path, bad):
    with pytest.raises(ScenarioError, match=r"output: key 'scale': must be one of 1, 2, got "):
        load_scenario(write(tmp_path, output={"scale": bad}))


# --- style.frame ---------------------------------------------------------------------------

def test_frame_defaults_depend_on_the_window():
    assert DEFAULT_SETTINGS.frame == FrameLook()
    assert FrameLook() == FrameLook(window="none", title=None, url=True, theme="light", padding=0,
                                    radius=12, shadow=True, background="#000")
    framed = resolve({"style.frame": {"window": "browser"}}).frame
    assert (framed.padding, framed.background) == (48, "#64748b")
    plain = resolve({"style.frame": {"window": "plain", "padding": 10, "background": "red"}}).frame
    assert (plain.padding, plain.background) == (10, "red")


def test_frame_explicit_contextual_defaults_hash_as_implicit(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    implicit = load_scenario(write(tmp_path / "a", style={"frame": {"window": "browser"}}))
    explicit = load_scenario(write(tmp_path / "b", style={"frame": {
        "window": "browser", "padding": 48, "background": "#64748b", "radius": 12,
        "url": True, "theme": "light", "shadow": True}}))
    for name in ("a",):
        assert compose_fingerprint(implicit, name) == compose_fingerprint(explicit, name)
        assert record_fingerprint(implicit, name) == record_fingerprint(explicit, name)


@pytest.mark.parametrize("raw,match", [
    ({"window": "tabs"}, "style: key 'frame.window': must be one of none, browser, plain"),
    ({"theme": "blue"}, "style: key 'frame.theme': must be one of light, dark"),
    ({"padding": 401}, "style: key 'frame.padding': must be a whole number from 0 to 400"),
    ({"radius": 41}, "style: key 'frame.radius': must be a whole number from 0 to 40"),
    ({"shadow": "yes"}, "style: key 'frame.shadow': must be true or false"),
    ({"url": [1]}, "style: key 'frame.url': must be true, false or a string"),
    ({"title": {"a": 1}}, "style: key 'frame.title': must be a string"),
    ({"background": "nope.png"}, "style: key 'frame.background': not a colour, and file not found"),
])
def test_parse_frame_errors(raw, match):
    with pytest.raises(ScenarioError) as info:
        parse_blocks({"frame": raw}, BASE, "style", ["style.frame"])
    assert str(info.value).startswith(match)


def test_frame_url_text_and_booleans():
    tree = parse_blocks({"frame": {"url": "app.example.com"}}, BASE, "style", ["style.frame"])
    assert resolve(tree).frame.url == "app.example.com"
    tree = parse_blocks({"frame": {"url": False}}, BASE, "style", ["style.frame"])
    assert resolve(tree).frame.url is False


def test_frame_is_not_a_scene_style_block(tmp_path):
    with pytest.raises(ScenarioError, match="frame"):
        load_scenario(write(tmp_path, scenes={"a": {"steps": [{"go": "/a"}],
                                                    "style": {"frame": {"window": "browser"}}}}))


def test_frame_background_image_bytes_are_a_compose_input(tmp_path):
    (tmp_path / "bg.png").write_bytes(b"one")
    sc = load_scenario(write(tmp_path, style={"frame": {"window": "browser",
                                                        "background": "bg.png"}}))
    inputs, files = fingerprint_inputs(sc, "a", "compose")
    assert inputs["style.frame.background"] == tmp_path / "bg.png"
    assert files == [tmp_path / "bg.png"]
    before = compose_fingerprint(sc, "a")
    record = record_fingerprint(sc, "a")
    (tmp_path / "bg.png").write_bytes(b"two")
    assert compose_fingerprint(sc, "a") != before
    assert record_fingerprint(sc, "a") == record


def test_frame_asset_bytes_enter_the_compose_fingerprint_only_when_a_frame_is_drawn(tmp_path, monkeypatch):
    from annai import cache
    assets = tmp_path / "assets"
    shutil.copytree(cache._ASSETS, assets)
    monkeypatch.setattr(cache, "_ASSETS", assets)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "c").mkdir()
    (tmp_path / "d").mkdir()
    # padding on black: staged, but no frame PNG is drawn
    plain = load_scenario(write(tmp_path / "a", style={"frame": {"padding": 20}}))
    framed = load_scenario(write(tmp_path / "b", style={"frame": {"window": "browser"}}))
    # no window, but a background shows around the page: the frame PNG is drawn
    backed = load_scenario(write(tmp_path / "c", style={"frame": {"padding": 20,
                                                                  "background": "#334155"}}))
    # a background that cannot show (pass-through geometry): nothing drawn
    hidden = load_scenario(write(tmp_path / "d", style={"frame": {"background": "#334155"}}))
    scs = [plain, framed, backed, hidden]
    before = [compose_fingerprint(sc, "a") for sc in scs]
    (assets / "frame.html").write_text((assets / "frame.html").read_text() + "<!-- changed -->")
    after = [compose_fingerprint(sc, "a") for sc in scs]
    assert [b != a for b, a in zip(before, after)] == [False, True, True, False]


def test_hand_cursor_asset_enters_the_compose_fingerprint_only_for_hand_scenes(tmp_path, monkeypatch):
    from annai import cache
    assets = tmp_path / "assets"
    shutil.copytree(cache._ASSETS, assets)
    monkeypatch.setattr(cache, "_ASSETS", assets)
    scenes = {"a": {"steps": [{"go": "/a"}, {"caption": "Hi"}]},
              "b": {"steps": [{"go": "/b"}], "style": {"cursor": {"style": "hand"}}},
              "c": {"steps": [{"go": "/c"}], "style": {"cursor": {"style": "dot"}}}}
    sc = load_scenario(write(tmp_path, scenes=scenes))
    (tmp_path / "h").mkdir()
    hand = load_scenario(write(tmp_path / "h", style={"cursor": {"style": "hand"}}))
    before = {n: compose_fingerprint(sc, n) for n in scenes} | {"all": compose_fingerprint(hand, "a")}
    record = record_fingerprint(sc, "b")
    svg = assets / "cursors" / "pointer.svg"
    svg.write_text(svg.read_text() + "<!-- changed -->")
    after = {n: compose_fingerprint(sc, n) for n in scenes} | {"all": compose_fingerprint(hand, "a")}
    assert {n: before[n] != after[n] for n in before} == {"a": False, "b": True, "c": False,
                                                          "all": True}
    assert record_fingerprint(sc, "b") == record


# --- style.zoom ------------------------------------------------------------------------------

ZOOM = ["style.zoom"]


def test_zoom_defaults_and_sides():
    assert DEFAULT_SETTINGS.zoom == ZoomLook(
        auto=False, scale=1.8, max_scale=2.5, ease=0.6, easing="ease-in-out", linger=1.2,
        on=("click", "fill", "select", "highlight"))
    assert {key.side for key in SCHEMA["style.zoom"].values()} == {"compose"}


@pytest.mark.parametrize("raw,match", [
    ({"auto": "yes"}, "style: key 'zoom.auto': must be true or false"),
    ({"scale": 0.5}, "style: key 'zoom.scale': must be a number from 1 to 4, got 0.5"),
    ({"scale": 5}, "style: key 'zoom.scale': must be a number from 1 to 4, got 5"),
    ({"max_scale": 4.5}, "style: key 'zoom.max_scale': must be a number from 1 to 4, got 4.5"),
    ({"ease": "50ms"}, "style: key 'zoom.ease': must be a number from 0.1 to 3, got '50ms'"),
    ({"ease": "4s"}, "style: key 'zoom.ease': must be a number from 0.1 to 3, got '4s'"),
    ({"easing": "bounce"}, "style: key 'zoom.easing': must be one of ease-in-out, ease-out, "
                           "ease-in, linear, got 'bounce'"),
    ({"linger": "11s"}, "style: key 'zoom.linger': must be a number from 0 to 10, got '11s'"),
    ({"on": ["click", "click"]}, "style: key 'zoom.on': duplicate 'click'"),
    ({"on": []}, "style: key 'zoom.on': must not be empty"),
    ({"on": ["scroll"]}, "style: key 'zoom.on': must be one of click, fill, select, hover, drag, "
                         "highlight, got 'scroll'"),
    ({"on": "click"}, "style: key 'zoom.on': must be a list"),
    ({"speed": 1}, "style: unknown key 'zoom.speed'"),
])
def test_parse_zoom_errors(raw, match):
    with pytest.raises(ScenarioError) as info:
        parse_blocks({"zoom": raw}, BASE, "style", ZOOM)
    assert str(info.value) == match


def test_zoom_on_written_unquoted_in_yaml(tmp_path):
    # YAML 1.1 parses a bare ``on:`` key as the boolean True.
    raw = yaml.safe_load("zoom:\n  on: [hover, click]\n")
    assert True in raw["zoom"]
    tree = parse_blocks(raw, tmp_path, "style", ["style.zoom"])
    assert tree == {"style.zoom": {"on": ("click", "hover")}}


def test_zoom_on_is_a_set_in_canonical_order():
    tree = parse_blocks({"zoom": {"on": ["hover", "click"]}}, BASE, "style", ZOOM)
    assert resolve(tree).zoom.on == ("click", "hover")


def test_zoom_scale_above_max_scale_after_the_merge(tmp_path):
    with pytest.raises(ScenarioError) as info:
        load_scenario(write(tmp_path, {"style": {"zoom": {"scale": 3}}},
                            style={"zoom": {"max_scale": 3.5}},
                            scenes={"add": {"steps": [{"go": "/"}],
                                            "style": {"zoom": {"max_scale": 2.5}}}}))
    assert str(info.value) == (f"scenario {tmp_path / 't.yaml'} (with bases): scene 'add': "
                               "style: key 'zoom.scale': must be from 1 to max_scale (2.5), got 3")
    with pytest.raises(ScenarioError, match=r"^style: key 'zoom\.scale': must be from 1 to "
                                            r"max_scale \(2\.5\), got 3$"):
        resolve({"style.zoom": {"scale": 3.0}})


def test_zoom_scene_override_is_per_key(tmp_path):
    sc = load_scenario(write(tmp_path, style={"zoom": {"auto": True, "scale": 2}},
                             scenes={"a": {"steps": [{"go": "/"}],
                                           "style": {"zoom": {"scale": 1.5}}},
                                     "b": {"steps": [{"go": "/"}]}}))
    assert effective_settings(sc, "a").zoom == ZoomLook(auto=True, scale=1.5)
    assert effective_settings(sc, "b").zoom == ZoomLook(auto=True, scale=2.0)
    assert fingerprint_inputs(sc, "a", "compose")[0] == {"style.zoom.auto": True,
                                                        "style.zoom.scale": 1.5}
    assert fingerprint_inputs(sc, "a", "record") == ({}, [])


def test_zoom_unset_scale_is_capped_by_max_scale(tmp_path):
    sc = load_scenario(write(tmp_path, style={"zoom": {"max_scale": 1.5}}))
    assert effective_settings(sc).zoom.scale == 1.5
    assert resolve({"style.zoom": {"max_scale": 3.0}}).zoom.scale == 1.8
    assert resolve({}).zoom.scale == 1.8 and isinstance(DEFAULT_SETTINGS.zoom.scale, float)
    assert SCHEMA["style.zoom"]["scale"].default is None


def test_zoom_written_scale_above_max_scale_errors_at_one_level_and_across(tmp_path):
    with pytest.raises(ScenarioError, match=r"^scenario .*: style: key 'zoom\.scale': must be from 1 to "
                                            r"max_scale \(1\.5\), got 2$"):
        load_scenario(write(tmp_path, style={"zoom": {"scale": 2, "max_scale": 1.5}}))
    with pytest.raises(ScenarioError) as info:
        load_scenario(write(tmp_path, style={"zoom": {"scale": 2}},
                            scenes={"a": {"steps": [{"go": "/"}],
                                          "style": {"zoom": {"max_scale": 1.5}}}}))
    assert str(info.value).endswith("scene 'a': style: key 'zoom.scale': must be from 1 to "
                                    "max_scale (1.5), got 2")


def test_output_formats_default_and_set(tmp_path):
    assert DEFAULT_SETTINGS.output.formats == ("mp4",)
    assert DEFAULT_SETTINGS.output.gif_width is None and DEFAULT_SETTINGS.output.gif_fps == 12
    sc = load_scenario(write(tmp_path, output={"formats": ["gif", "mp4", "webm"]}))
    assert effective_settings(sc).output.formats == ("mp4", "webm", "gif")  # a set, canonical order
    assert fingerprint_inputs(sc, "a", "compose") == ({"output.formats": ("mp4", "webm", "gif")}, [])
    assert fingerprint_inputs(sc, "a", "record") == ({}, [])


def test_output_formats_must_include_mp4(tmp_path):
    with pytest.raises(ScenarioError,
                       match=r"output: key 'formats': must include mp4 \(the build always writes it\)"):
        load_scenario(write(tmp_path, output={"formats": ["webm", "gif"]}))


@pytest.mark.parametrize("bad", [[], "mp4", ["mp4", "avi"], ["mp4", "mp4"], [1]])
def test_output_formats_rejects(tmp_path, bad):
    with pytest.raises(ScenarioError, match=r"output: key 'formats'"):
        load_scenario(write(tmp_path, output={"formats": bad}))


@pytest.mark.parametrize("key,bad", [
    ("gif_width", 159), ("gif_width", 1921), ("gif_width", 641), ("gif_width", 640.0),
    ("gif_width", True), ("gif_width", "640"), ("gif_fps", 4), ("gif_fps", 26),
    ("gif_fps", 12.5), ("gif_fps", "12")])
def test_output_gif_keys_reject(tmp_path, key, bad):
    with pytest.raises(ScenarioError, match=rf"output: key '{key}'"):
        load_scenario(write(tmp_path, output={key: bad}))


def test_output_gif_keys_accept(tmp_path):
    sc = load_scenario(write(tmp_path, output={"gif_width": 160, "gif_fps": 25}))
    assert effective_settings(sc).output.gif_width == 160
    assert effective_settings(sc).output.gif_fps == 25


def test_output_unknown_key_is_named(tmp_path):
    with pytest.raises(ScenarioError, match=r"output: unknown key 'gif_size'|gif_size"):
        load_scenario(write(tmp_path, output={"gif_size": 3}))


def test_zoom_on_and_quoted_on_together_is_a_duplicate(tmp_path):
    raw = yaml.safe_load('zoom:\n  on: [click]\n  "on": [hover]\n')
    with pytest.raises(ScenarioError) as info:
        parse_blocks(raw, tmp_path, "style", ["style.zoom"])
    assert str(info.value) == "style: key 'zoom.on' is duplicated"


def test_zoom_off_key_names_on(tmp_path):
    raw = yaml.safe_load("zoom:\n  off: [click]\n")
    with pytest.raises(ScenarioError) as info:
        parse_blocks(raw, tmp_path, "style", ["style.zoom"])
    assert str(info.value) == "style: unknown key 'zoom.off' (did you mean on?)"


# --- device and mail windows (internal, set per scene) ----------------------------------------

REC = {"start": "/", "steps": [{"go": "/"}]}


def load(tmp_path, data):
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", **data}, sort_keys=False))
    return load_scenario(path)


def test_frame_window_device_values_are_not_user_keys():
    for value in ("phone", "tablet", "mail"):
        with pytest.raises(ScenarioError, match="must be one of none, browser, plain"):
            parse_blocks({"frame": {"window": value}}, Path("."), "style", ["style.frame"])


def test_touch_scene_gets_its_device_window(tmp_path):
    sc = load(tmp_path, {"scenes": {"a": REC, "b": {**REC, "device": "phone"}}})
    frame = effective_settings(sc, "b").frame
    assert (frame.window, frame.padding, frame.background) == ("phone", 48, "#64748b")
    assert effective_settings(sc, "a") == effective_settings(sc, None)
    assert effective_settings(sc, None).frame.window == "none"
    sc = load(tmp_path, {"style": {"frame": {"padding": 20, "window": "browser"}},
                         "scenes": {"b": {**REC, "device": "tablet"}}})
    frame = effective_settings(sc, "b").frame
    assert (frame.window, frame.padding) == ("tablet", 20)
    assert effective_settings(sc, None).frame.window == "browser"


def test_desktop_email_scene_gets_the_mail_window(tmp_path):
    (tmp_path / "m.html").write_text("<p>hi</p>")
    (tmp_path / "n.eml").write_text("Subject: x\n\nhi\n")
    sc = load(tmp_path, {"scenes": {
        "m": {"still": "m.html", "email": {"subject": "x"}},
        "n": {"still": "n.eml"},
        "p": {"still": "m.html", "email": {"subject": "x"}, "device": "phone"},
        "s": {"still": "m.html"}}})
    assert effective_settings(sc, "m").frame.window == "mail"
    assert effective_settings(sc, "n").frame.window == "mail"
    assert effective_settings(sc, "p").frame.window == "phone"
    assert effective_settings(sc, "s") == effective_settings(sc, None)
    frame = effective_settings(sc, "m").frame
    assert (frame.padding, frame.background) == (48, "#64748b")


def test_scene_window(tmp_path):
    from annai.devices import scene_window
    (tmp_path / "m.html").write_text("<p>hi</p>")
    sc = load(tmp_path, {"device": "tablet", "scenes": {
        "a": REC, "b": {**REC, "device": "desktop"}, "c": {**REC, "device": "phone"},
        "m": {"still": "m.html", "email": {"subject": "x"}, "device": "desktop"}},
        "intro": {"card": "Hi"}})
    assert [scene_window(sc, s) for s in ("a", "b", "c", "m")] == ["tablet", None, "phone", "mail"]
    assert scene_window(sc, None) is None and scene_window(sc, "_intro") is None
    assert effective_settings(sc, "_intro") == effective_settings(sc, None)


# --- frame.host -----------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("taskboard.app", "taskboard.app"), (" app.example.com:8443 ", "app.example.com:8443"),
    ("localhost", "localhost")])
def test_frame_host_accepts_a_host_and_port(value, expected):
    tree = parse_blocks({"frame": {"host": value}}, Path("."), "style", ["style.frame"])
    assert tree["style.frame"]["host"] == expected


@pytest.mark.parametrize("value", ["https://taskboard.app", "taskboard.app/tasks", "task board.app",
                                   "", "host:99999", "host:0", "-bad.app", 8765, True])
def test_frame_host_rejects_anything_else(value):
    with pytest.raises(ScenarioError, match=re.escape("key 'frame.host': must be a host name")):
        parse_blocks({"frame": {"host": value}}, Path("."), "style", ["style.frame"])

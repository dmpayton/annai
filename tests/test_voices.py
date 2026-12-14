"""TTS presets (``audio.tts: piper:<voice>`` / ``espeak-ng[:<voice>]``), the piper voice
lookup, and the ``annai voices`` command. Nothing here touches the network."""

import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest
import yaml

from annai import voices
from annai.audio import speak, tts_command, tts_key
from annai.cache import compose_fingerprint, record_fingerprint
from annai.models import ScenarioError, load_scenario
from annai.settings import effective_settings, fingerprint_inputs
from annai.voices import TtsPreset, find_voice, parse_preset, search_dirs

FAKE_TTS = str(Path(__file__).parent / "fixtures" / "tts" / "fake_tts.py")


def put_voice(root: Path, name: str, *, quality="medium", lang="en_US", onnx=b"model",
              config: dict | None = None) -> Path:
    """A fake piper voice (``<name>.onnx`` and ``<name>.onnx.json``) under ``root``."""
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{name}.onnx").write_bytes(onnx)
    data = config if config is not None else {"language": {"code": lang},
                                              "audio": {"quality": quality, "sample_rate": 22050}}
    (root / f"{name}.onnx.json").write_text(json.dumps(data))
    return root / f"{name}.onnx"


def fake_bin(bindir: Path, name: str, body: str = "") -> Path:
    """An executable ``name`` on a private PATH dir, run by this Python."""
    bindir.mkdir(parents=True, exist_ok=True)
    path = bindir / name
    path.write_text(f"#!{sys.executable}\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated voice dirs: ANNAI_VOICES unset, XDG under tmp, the system dirs pointed at tmp,
    and a PATH holding only fake engines (created by the tests that want them)."""
    monkeypatch.delenv("ANNAI_VOICES", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(voices, "SYSTEM_DIRS", (tmp_path / "usrlocal", tmp_path / "usr"))
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setenv("PATH", str(bindir))
    return tmp_path


def write(tmp_path, audio, scenes=None):
    (tmp_path / "sites").mkdir(exist_ok=True)
    (tmp_path / "sites" / "demo.yaml").write_text(yaml.safe_dump({"base_url": "http://x"}))
    scenes = scenes or {"a": {"steps": [{"go": "/a"}, {"caption": "Hi"}]}}
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "scenes": scenes, "audio": audio}))
    return path


# --- parsing ---------------------------------------------------------------------------------

BASE = Path("/proj")


def test_parse_presets():
    p = parse_preset("piper:en_US-amy-medium", "tts", BASE)
    assert (p.spec, p.engine, p.voice, p.path, p.model) == (
        "piper:en_US-amy-medium", "piper", "en_US-amy-medium", None, None)
    e = parse_preset("espeak-ng:en-us", "tts", BASE)
    assert (e.engine, e.voice) == ("espeak-ng", "en-us")
    assert e.argv() == ("espeak-ng", "-v", "en-us", "-w", "{out}", "--stdin")
    bare = parse_preset("espeak-ng", "tts", BASE)
    assert bare.voice is None
    assert bare.argv() == ("espeak-ng", "-w", "{out}", "--stdin")
    assert str(p) == "piper:en_US-amy-medium"


def test_parse_a_piper_voice_path_resolves_against_the_file():
    p = parse_preset("piper:voices/amy.onnx", "tts", BASE)
    assert p.path == Path("/proj/voices/amy.onnx")
    assert p.spec == "piper:voices/amy.onnx"
    assert parse_preset("piper:../amy.onnx", "tts", BASE).path == Path("/amy.onnx")


@pytest.mark.parametrize("value", ["piper", "piper:", "say:hello", "espeak-ng:", "piper {out}",
                                   "", "  "])
def test_parse_bad_presets(value):
    with pytest.raises(ScenarioError, match=re.escape("key 'tts': must be an argv list or a "
                                                      "preset (piper:<voice>, espeak-ng, "
                                                      "espeak-ng:<voice>)")):
        parse_preset(value, "tts", BASE)


def test_unresolved_piper_preset_has_no_argv():
    with pytest.raises(ValueError):
        parse_preset("piper:x", "tts", BASE).argv()


# --- lookup ----------------------------------------------------------------------------------

def test_search_dirs_order(env, monkeypatch):
    usrlocal, usr = env / "usrlocal", env / "usr"
    assert search_dirs() == [env / "xdg" / "piper-voices", usrlocal, usr]
    monkeypatch.setenv("ANNAI_VOICES", os.pathsep.join([str(env / "one"), "", str(env / "two")]))
    assert search_dirs() == [env / "one", env / "two", env / "xdg" / "piper-voices", usrlocal, usr]
    monkeypatch.delenv("XDG_DATA_HOME")
    monkeypatch.delenv("ANNAI_VOICES")
    assert search_dirs()[0] == Path.home() / ".local" / "share" / "piper-voices"


def test_find_voice_is_recursive_needs_the_json_and_keeps_dir_order(env):
    first, second = env / "first", env / "second"
    (first / "deep").mkdir(parents=True)
    (first / "deep" / "amy.onnx").write_bytes(b"no json beside it")
    nested = put_voice(second / "en" / "en_US" / "amy" / "medium", "amy")
    assert find_voice("amy", [env / "missing", first, second]) == nested
    flat = put_voice(first, "amy")
    assert find_voice("amy", [first, second]) == flat
    assert find_voice("bob", [first, second]) is None


# --- load ------------------------------------------------------------------------------------

def test_preset_resolves_at_load_when_captions_are_spoken(env):
    fake_bin(env / "bin", "piper")
    model = put_voice(env / "xdg" / "piper-voices" / "en" / "en_US", "en_US-amy-medium")
    sc = load_scenario(write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"}))
    tts = effective_settings(sc).audio.tts
    assert isinstance(tts, TtsPreset)
    assert tts.model == model
    assert tts.argv() == ("piper", "--model", str(model), "--output_file", "{out}")


def test_a_scene_speaking_captions_resolves_too(env):
    fake_bin(env / "bin", "piper")
    put_voice(env / "xdg" / "piper-voices", "v")
    sc = load_scenario(write(env, {"tts": "piper:v"},
                             scenes={"a": {"steps": [{"go": "/"}], "voice": "captions"}}))
    assert effective_settings(sc).audio.tts.model is not None


def test_unused_preset_is_not_resolved(env):
    sc = load_scenario(write(env, {"tts": "piper:nowhere"}))  # no piper, no voice: fine
    assert effective_settings(sc).audio.tts.model is None


def test_unknown_voice_lists_the_dirs_searched(env, monkeypatch):
    fake_bin(env / "bin", "piper")
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    with pytest.raises(ScenarioError) as info:
        load_scenario(write(env, {"voice": "captions", "tts": "piper:nope"}))
    msg = str(info.value)
    assert msg.startswith("audio: key 'tts': piper voice 'nope' not found in ")
    for d in (env / "mine", env / "xdg" / "piper-voices", env / "usrlocal", env / "usr"):
        assert str(d) in msg
    assert msg.endswith("(run: annai voices)")


def test_missing_engine_is_a_load_error(env):
    put_voice(env / "xdg" / "piper-voices", "v")
    with pytest.raises(ScenarioError, match=re.escape(
            "audio: key 'tts': 'piper' not found on PATH (install it: uv tool install piper-tts)")):
        load_scenario(write(env, {"voice": "captions", "tts": "piper:v"}))
    with pytest.raises(ScenarioError, match=re.escape("audio: key 'tts': 'espeak-ng' not found on PATH")):
        load_scenario(write(env, {"voice": "captions", "tts": "espeak-ng:en-us"}))
    fake_bin(env / "bin", "espeak-ng")
    sc = load_scenario(write(env, {"voice": "captions", "tts": "espeak-ng:en-us"}))
    assert effective_settings(sc).audio.tts.argv()[:3] == ("espeak-ng", "-v", "en-us")


def test_voice_path_preset(env):
    fake_bin(env / "bin", "piper")
    model = put_voice(env / "voices", "amy")
    sc = load_scenario(write(env, {"voice": "captions", "tts": "piper:voices/amy.onnx"}))
    assert effective_settings(sc).audio.tts.model == model
    (env / "voices" / "amy.onnx.json").unlink()
    with pytest.raises(ScenarioError, match=re.escape(
            f"audio: key 'tts': piper voice file not found: {model}.json")):
        load_scenario(write(env, {"voice": "captions", "tts": "piper:voices/amy.onnx"}))


def test_preset_in_the_site_resolves_against_the_site(env):
    fake_bin(env / "bin", "piper")
    model = put_voice(env / "sites" / "v", "amy")
    (env / "sites").mkdir(exist_ok=True)
    (env / "sites" / "demo.yaml").write_text(yaml.safe_dump(
        {"base_url": "http://x", "audio": {"tts": "piper:v/amy.onnx"}}))
    path = env / "t.yaml"
    path.write_text(yaml.safe_dump({"site": "demo", "audio": {"voice": "captions"},
                                    "scenes": {"a": {"steps": [{"go": "/"}]}}}))
    assert effective_settings(load_scenario(path)).audio.tts.model == model


# --- fingerprints and the voice cache --------------------------------------------------------

def project(root: Path, voice_dir: Path, monkeypatch, config=None):
    """A project speaking captions with piper:amy, the voice under ``voice_dir``."""
    monkeypatch.setenv("ANNAI_VOICES", str(voice_dir))
    fake_bin(root / "bin", "piper")
    monkeypatch.setenv("PATH", str(root / "bin"))
    put_voice(voice_dir, "amy", config=config)
    root.mkdir(parents=True, exist_ok=True)
    return load_scenario(write(root, {"voice": "captions", "tts": "piper:amy"}))


def test_preset_fingerprint_is_the_string_and_the_json_digest(env, monkeypatch):
    sc = project(env / "p", env / "v1", monkeypatch)
    inputs, files = fingerprint_inputs(sc, "a", "compose")
    assert inputs == {"audio.voice": "captions", "audio.tts": "piper:amy"}
    assert files == [env / "v1" / "amy.onnx.json"]


def test_preset_fingerprint_is_machine_independent(env, monkeypatch):
    one = project(env / "p1", env / "v1", monkeypatch)
    fp1 = compose_fingerprint(one, "a")
    two = project(env / "p2", env / "elsewhere" / "deeper", monkeypatch)
    assert compose_fingerprint(two, "a") == fp1
    # other voice files: rebuild, never re-record
    record = record_fingerprint(two, "a")
    (env / "elsewhere" / "deeper" / "amy.onnx.json").write_text('{"changed": 1}')
    assert compose_fingerprint(two, "a") != fp1
    assert record_fingerprint(two, "a") == record


def test_preset_voice_cache_key_ignores_the_path(env, monkeypatch):
    one = effective_settings(project(env / "p1", env / "v1", monkeypatch)).audio.tts
    two = effective_settings(project(env / "p2", env / "v2", monkeypatch)).audio.tts
    argv1, ident1 = tts_command(one)
    argv2, ident2 = tts_command(two)
    assert argv1 != argv2 and str(env / "v1" / "amy.onnx") in argv1
    assert ident1 == ident2
    assert ident1[:2] == ["preset", "piper:amy"]
    (env / "v2" / "amy.onnx.json").write_text("{}")
    assert tts_command(two)[1] != ident1


def test_argv_tts_command_is_unchanged():
    argv = ("espeak-ng", "-w", "{out}", "--stdin")
    assert tts_command(argv) == (list(argv), list(argv))


def test_speak_keys_by_ident(tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_TTS_MODE", raising=False)
    argv = [sys.executable, FAKE_TTS, "--out", "{out}"]
    wav = speak(argv, "Hi", tmp_path / "c", ident=["preset", "piper:x", "abc"])
    assert wav.name == f"{tts_key(['preset', 'piper:x', 'abc'], 'Hi')}.wav"
    assert speak(argv, "Hi", tmp_path / "c") != wav  # keyed by argv without an ident

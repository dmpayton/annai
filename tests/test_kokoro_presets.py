"""Kokoro presets (``kokoro:<voice>`` / ``kokoro-torch:<voice>``): parse, resolve, argv,
cache identity, model downloads and the ``annai voices`` listing. No network, and neither
Kokoro library is needed."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from annai import kokoro_voices, voices
from annai.models import ScenarioError
from annai.voices import parse_preset, resolve_preset


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Isolated voice dirs, and both Kokoro libraries reported as installed."""
    monkeypatch.delenv("ANNAI_VOICES", raising=False)
    monkeypatch.delenv("ANNAI_OFFLINE", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(voices, "SYSTEM_DIRS", (tmp_path / "usrlocal", tmp_path / "usr"))
    monkeypatch.setattr(voices, "kokoro_installed", lambda engine: True)
    return tmp_path


def put_model(root: Path, engine: str, voice: str = "af_heart", size: int = 3) -> Path:
    here = root / engine
    for name in kokoro_voices.required(engine, voice):
        (here / name).parent.mkdir(parents=True, exist_ok=True)
        (here / name).write_bytes(b"x" * size)
    return here


def test_parse_kokoro_presets(tmp_path):
    one = parse_preset("kokoro:af_heart", "audio.tts", tmp_path)
    assert (one.engine, one.voice) == ("kokoro", "af_heart")
    two = parse_preset("kokoro-torch:am_adam", "audio.tts", tmp_path)
    assert (two.engine, two.voice) == ("kokoro-torch", "am_adam")


def test_kokoro_rejects_speaker_and_unknown_voice(tmp_path):
    with pytest.raises(ScenarioError):
        parse_preset("kokoro:af_heart@1", "audio.tts", tmp_path)
    with pytest.raises(ScenarioError, match="af_heart"):
        parse_preset("kokoro:af_hart", "audio.tts", tmp_path)
    with pytest.raises(ScenarioError):
        parse_preset("kokoro:", "audio.tts", tmp_path)
    with pytest.raises(ScenarioError):
        parse_preset("kokoro", "audio.tts", tmp_path)


def test_voice_list_has_54_voices():
    assert len(kokoro_voices.VOICES) == 54 == len(set(kokoro_voices.VOICES))
    assert {v[0] for v in kokoro_voices.VOICES} == set(kokoro_voices.LANG_NAME)


@pytest.mark.parametrize("spec,module,hint", [
    ("kokoro:af_heart", "kokoro_onnx", "uv tool install 'annai[kokoro]'"),
    ("kokoro-torch:af_heart", "kokoro", "uv tool install 'annai[kokoro-torch]'")])
def test_kokoro_not_installed(tmp_path, monkeypatch, spec, module, hint):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a: None if name == module else real(name, *a))
    with pytest.raises(ScenarioError) as info:
        resolve_preset(parse_preset(spec, "audio.tts", tmp_path))
    assert hint in str(info.value)


def test_kokoro_argv(home):
    here = put_model(home / "xdg" / "piper-voices", "kokoro")
    preset = resolve_preset(parse_preset("kokoro:af_heart", "audio.tts", home))
    assert preset.argv() == (sys.executable, "-m", "annai.kokoro", "--engine", "onnx",
                             "--voice", "af_heart", "--model-dir", str(here), "--out", "{out}")
    torch = put_model(home / "xdg" / "piper-voices", "kokoro-torch")
    preset = resolve_preset(parse_preset("kokoro-torch:af_heart", "audio.tts", home))
    assert preset.argv()[3:5] == ("--engine", "torch")
    assert preset.model == torch


def test_kokoro_ident_has_no_path(home):
    root = home / "xdg" / "piper-voices"
    put_model(root, "kokoro", size=3)
    preset = resolve_preset(parse_preset("kokoro:af_heart", "audio.tts", home))
    sizes = ",".join(["3"] * len(kokoro_voices.required("kokoro", "af_heart")))
    assert preset.ident() == ["preset", "kokoro:af_heart", "", sizes]
    assert not any(str(home) in part for part in preset.ident())
    assert preset.fingerprint() == ["kokoro:af_heart", sizes]
    unresolved = parse_preset("kokoro:af_heart", "audio.tts", home)
    assert unresolved.fingerprint() == "kokoro:af_heart"


def test_base_import_stays_light():
    code = ("import annai.cli, sys; "
            "assert not {'kokoro','kokoro_onnx','torch','misaki'} & set(sys.modules)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr

"""The Kokoro runner: pure helpers always; synthesis only with the engine and model present."""

import importlib.util
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from annai.kokoro import ipa_to_misaki, split_markup


def test_ipa_to_misaki():
    assert ipa_to_misaki("vaɪsˈɛɪljə") == "vIsˈɛɪljə"
    assert ipa_to_misaki("oʊzoʊn") == "OzOn"
    assert ipa_to_misaki("dʒʌdʒ") == "ʤʌʤ"
    assert ipa_to_misaki("ˈeɪː") == "ˈAː"
    assert ipa_to_misaki("aʊ ɔɪ tʃ") == "W Y ʧ"


def test_split_markup():
    assert split_markup("Go to [Visalia](/vaɪˈsɛɪljə/) now") == [
        ("Go to ", False), ("vaɪˈsɛɪljə", True), (" now", False)]
    assert split_markup("plain") == [("plain", False)]
    assert split_markup("[A](/a/)[B](/b/)") == [("a", True), ("b", True)]


@pytest.mark.skipif(importlib.util.find_spec("kokoro_onnx") is not None,
                    reason="kokoro_onnx is installed")
def test_runner_missing_library_exits_nonzero(tmp_path):
    r = subprocess.run([sys.executable, "-m", "annai.kokoro", "--engine", "onnx", "--voice",
                        "af_heart", "--model-dir", str(tmp_path), "--out",
                        str(tmp_path / "o.wav")], input="hi", capture_output=True, text=True)
    assert r.returncode != 0
    assert "annai[kokoro]" in r.stderr


def _model_root() -> Path:
    root = os.environ.get("ANNAI_KOKORO_TEST_DIR")
    if not root:
        pytest.skip("ANNAI_KOKORO_TEST_DIR not set")
    return Path(root)


def _speak(engine: str, text: str, tmp_path: Path) -> tuple[float, int]:
    sub = "kokoro" if engine == "onnx" else "kokoro-torch"
    mdir = _model_root() / sub
    if not mdir.is_dir():
        pytest.skip(f"{mdir} is absent")
    out = tmp_path / "o.wav"
    r = subprocess.run([sys.executable, "-m", "annai.kokoro", "--engine", engine, "--voice",
                        "af_heart", "--model-dir", str(mdir), "--out", str(out)],
                       input=text, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    with wave.open(str(out)) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        return w.getnframes() / w.getframerate(), w.getframerate()


@pytest.mark.parametrize("engine,module", [("onnx", "kokoro_onnx"), ("torch", "kokoro")])
def test_speaks(engine, module, tmp_path):
    pytest.importorskip(module)
    secs, rate = _speak(engine, "Hello from Fresno.", tmp_path)
    assert secs > 0.5 and rate == 24000


@pytest.mark.parametrize("engine,module", [("onnx", "kokoro_onnx"), ("torch", "kokoro")])
def test_speaks_markup(engine, module, tmp_path):
    pytest.importorskip(module)
    secs, _ = _speak(engine, "Welcome to [Visalia](/vaɪˈsɛɪljə/) today.", tmp_path)
    assert secs > 0.5

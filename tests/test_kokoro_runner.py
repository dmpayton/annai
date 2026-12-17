"""The Kokoro runner: pure helpers always; synthesis only with the engine and model present."""

import importlib.util
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from annai.kokoro import ipa_to_misaki, onnx_phonemes, possessive, split_markup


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
    assert "'.[kokoro]'" in r.stderr


def _model_root() -> Path:
    root = os.environ.get("ANNAI_KOKORO_TEST_DIR")
    if not root:
        pytest.skip("ANNAI_KOKORO_TEST_DIR not set")
    return Path(root)


def _speak_to(engine: str, text: str, out: Path) -> None:
    sub = "kokoro" if engine == "onnx" else "kokoro-torch"
    mdir = _model_root() / sub
    if not mdir.is_dir():
        pytest.skip(f"{mdir} is absent")
    r = subprocess.run([sys.executable, "-m", "annai.kokoro", "--engine", engine, "--voice",
                        "af_heart", "--model-dir", str(mdir), "--out", str(out)],
                       input=text, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _speak(engine: str, text: str, tmp_path: Path) -> tuple[float, int]:
    out = tmp_path / "o.wav"
    _speak_to(engine, text, out)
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


def fake(part: str) -> str:
    return "<" + part + ">"


def test_onnx_phonemes_joins_only_where_the_text_has_space():
    v = "[Visalia](/vaɪˈsɛɪljə/)"
    assert onnx_phonemes(f"Go to {v} now", fake) == "<Go to> vaɪˈsɛɪljə <now>"
    assert onnx_phonemes(f"Go to {v}.", fake) == "<Go to> vaɪˈsɛɪljə<.>"
    assert onnx_phonemes(f"({v})", fake) == "<(>vaɪˈsɛɪljə<)>"
    assert onnx_phonemes(f"{v}, then", fake) == "vaɪˈsɛɪljə<, then>"
    assert onnx_phonemes(v, fake) == "vaɪˈsɛɪljə"


def test_onnx_phonemes_possessive():
    assert onnx_phonemes("In [Visalia](/vaɪˈsɛɪljə/)'s air", fake) == "<In> vaɪˈsɛɪljəz <air>"
    assert onnx_phonemes("[Fresno](/fɹˈɛznoʊ/)’s.", fake) == "fɹˈɛznoʊz<.>"
    assert onnx_phonemes("[Bap](/bˈæp/)'s", fake) == "bˈæps"
    assert onnx_phonemes("[Bus](/bˈʌs/)'s", fake) == "bˈʌsɪz"
    assert onnx_phonemes("[Bob](/bˈɑb/)'sky", fake) == "bˈɑb<'sky>"  # not a possessive


def test_possessive_forms():
    assert possessive("vaɪˈsɛɪljə") == "z"
    assert possessive("kæt") == "s"
    assert possessive("ˈbʌs") == "ɪz"


def test_ipa_ascii_g_becomes_script_g():
    assert onnx_phonemes("[x](/gɹ/)", fake) == "ɡɹ"


def test_british_schwa_diphthong():
    assert ipa_to_misaki("ˈəʊ") == "ˈQ"


def test_runner_ignores_the_working_directory(tmp_path):
    """-P: a kokoro_onnx.py in the current directory must not shadow the library."""
    (tmp_path / "kokoro_onnx.py").write_text("raise SystemExit('shadowed')\n")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-P", "-m", "annai.kokoro", "--engine", "onnx",
                        "--voice", "af_heart", "--model-dir", str(tmp_path), "--out",
                        str(tmp_path / "o.wav")], input="hi", capture_output=True, text=True,
                       cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(root)})
    assert "shadowed" not in r.stderr + r.stdout


def test_runner_rejects_unknown_voice(tmp_path):
    r = subprocess.run([sys.executable, "-m", "annai.kokoro", "--engine", "onnx", "--voice",
                        "af_nope", "--model-dir", str(tmp_path), "--out",
                        str(tmp_path / "o.wav")], input="hi", capture_output=True, text=True)
    assert r.returncode == 1 and "unknown voice" in r.stderr and "Traceback" not in r.stderr


def test_torch_runs_are_repeatable(tmp_path):
    """eval mode: dropout is off, so the same text gives (nearly) the same audio twice."""
    pytest.importorskip("kokoro")
    import numpy as np
    runs = []
    for i in range(2):
        out = tmp_path / f"{i}.wav"
        _speak_to("torch", "Ozone is up today.", out)
        with wave.open(str(out)) as w:
            runs.append(np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768)
    a, b = runs
    assert len(a) == len(b)
    assert np.sqrt(np.mean((a - b) ** 2)) < 0.2 * np.sqrt(np.mean(a ** 2))

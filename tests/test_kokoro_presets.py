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
    ("kokoro:af_heart", "kokoro_onnx", kokoro_voices.INSTALL["kokoro"]),
    ("kokoro-torch:af_heart", "kokoro", kokoro_voices.INSTALL["kokoro-torch"])])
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
    assert preset.argv() == (sys.executable, "-P", "-m", "annai.kokoro", "--engine", "onnx",
                             "--voice", "af_heart", "--model-dir", str(here), "--out", "{out}")
    torch = put_model(home / "xdg" / "piper-voices", "kokoro-torch")
    preset = resolve_preset(parse_preset("kokoro-torch:af_heart", "audio.tts", home))
    assert preset.argv()[4:6] == ("--engine", "torch")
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


# --- downloads and `annai voices` --------------------------------------------------------------

import yaml  # noqa: E402
from typer.testing import CliRunner  # noqa: E402

import annai.cli as cli  # noqa: E402

runner = CliRunner()


def fake_fetch(monkeypatch, calls):
    def fetch(url, dest, size, check, out):
        calls.append((url, dest, size, check))
        dest.write_bytes(b"x")  # small: the real files are hundreds of MB
    monkeypatch.setattr(voices, "fetch_file", fetch)


def test_get_kokoro_fetches_pinned_files(home, monkeypatch):
    calls = []
    fake_fetch(monkeypatch, calls)
    dest = home / "dest"
    got = voices.get(["kokoro"], dest, voices.Progress(sys.stderr))
    assert got == [dest / "kokoro"]
    assert [(u.rsplit("/", 1)[1], d, s) for u, d, s, _ in calls] == [
        ("kokoro-v1.0.onnx", dest / "kokoro" / "kokoro-v1.0.onnx", 325532387),
        ("voices-v1.0.bin", dest / "kokoro" / "voices-v1.0.bin", 28214398)]
    assert all(u.startswith("https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
                            "model-files-v1.0/") for u, *_ in calls)
    bad = home / "bad"
    bad.write_bytes(b"not the model")
    for *_, check in calls:  # a sha256 check: wrong bytes are refused
        with pytest.raises(voices.VoiceError, match="sha256 mismatch"):
            check(bad)
    assert all(f.sha256 and len(f.sha256) == 64 for f in kokoro_voices.MODEL_FILES["kokoro"])


def test_get_kokoro_torch_fetches_pinned_commit_and_all_voices(home, monkeypatch):
    calls = []
    fake_fetch(monkeypatch, calls)
    voices.get(["kokoro-torch"], home / "dest", voices.Progress(sys.stderr))
    urls = [u for u, *_ in calls]
    assert all(f"/resolve/{kokoro_voices.TORCH_COMMIT}/" in u for u in urls)
    assert len(urls) == 2 + 54
    assert any(u.endswith("/kokoro-v1_0.pth") for u in urls)
    assert (home / "dest" / "kokoro-torch" / "voices" / "zm_yunyang.pt").is_file()
    calls.clear()
    voices.get(["kokoro-torch"], home / "dest", voices.Progress(sys.stderr))
    # the voices are present and kept; the sized files fail their size check (fake stubs)
    assert not any("/voices/" in u for u, *_ in calls)


def test_kokoro_offline_missing(home, monkeypatch):
    monkeypatch.setenv("ANNAI_OFFLINE", "1")
    with pytest.raises(ScenarioError, match="annai voices --get kokoro"):
        resolve_preset(parse_preset("kokoro:af_heart", "audio.tts", home), fetch=True)


def test_kokoro_missing_left_for_build(home):
    preset = resolve_preset(parse_preset("kokoro:af_heart", "audio.tts", home), fetch=False)
    assert preset.missing and preset.model is None


def test_kokoro_fetch_downloads_then_resolves(home, monkeypatch):
    calls = []
    fake_fetch(monkeypatch, calls)
    preset = resolve_preset(parse_preset("kokoro:af_heart", "audio.tts", home), fetch=True)
    assert not preset.missing
    assert preset.model == home / "xdg" / "piper-voices" / "kokoro"
    assert len(calls) == 2


def test_status_reports_kokoro_download(home):
    path = home / "t.yaml"
    path.write_text(yaml.safe_dump({
        "base_url": "http://x", "audio": {"voice": "captions", "tts": "kokoro:af_heart"},
        "scenes": {"a": {"steps": [{"go": "/a"}, {"caption": "Hi"}]}}}))
    result = runner.invoke(cli.app, ["status", str(path)])
    assert result.exit_code == 0, result.output
    assert "missing voice kokoro:af_heart (downloads on build)" in result.output
    assert not (home / "xdg").exists()


def test_voices_report_lists_kokoro(home, monkeypatch):
    result = runner.invoke(cli.app, ["voices"])
    assert result.exit_code == 0, result.output
    assert "American English: af_alloy, af_aoede" in result.output
    assert "annai voices --get kokoro" in result.output
    monkeypatch.setattr(voices, "kokoro_installed", lambda engine: False)
    out = runner.invoke(cli.app, ["voices"]).output
    assert "uv tool install --reinstall '.[kokoro]' --with-executables-from playwright" in out
    assert "uv tool install --reinstall '.[kokoro-torch]' --with-executables-from playwright" in out


def test_allowed_github_release_hosts():
    for host in ("github.com", "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com", "huggingface.co"):
        assert voices.allowed_host(host)
    for host in ("evil.github.com", "githubusercontent.com", "gist.githubusercontent.com",
                 "notgithub.com"):
        assert not voices.allowed_host(host)


def test_kokoro_ident_ignores_argv_and_has_no_config(home):
    put_model(home / "xdg" / "piper-voices", "kokoro")
    preset = resolve_preset(parse_preset("kokoro:af_heart", "audio.tts", home))
    assert preset.config is None
    assert not any("annai.kokoro" in str(x) or "-P" == x for x in preset.ident())

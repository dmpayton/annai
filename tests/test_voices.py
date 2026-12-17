"""TTS presets (``audio.tts: piper:<voice>`` / ``espeak-ng[:<voice>]``), the piper voice
lookup, and the ``annai voices`` command. Nothing here touches the network."""

import json
import os
import re
import stat
import sys
import time
from pathlib import Path

import pytest
import yaml

from annai import piperhub, voices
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
    for module, name in ((voices, "VOICES_URL"), (piperhub, "CATALOG_URL"),
                         (piperhub, "FILES_URL")):  # never the network, even by mistake
        monkeypatch.setattr(module, name, "http://127.0.0.1:9/")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setenv("PATH", str(bindir))
    return tmp_path


def write(tmp_path, audio, scenes=None):
    scenes = scenes or {"a": {"steps": [{"go": "/a"}, {"caption": "Hi"}]}}
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", "scenes": scenes, "audio": audio}))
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
                                   "", "  ", "piper:\tamy", "piper:a my", "espeak-ng:en\u00a0us"])
def test_parse_bad_presets(value):
    with pytest.raises(ScenarioError, match=re.escape("key 'tts': must be an argv list or a "
                                                      "preset (piper:<voice>, hub:<slug>, "
                                                      "espeak-ng, espeak-ng:<voice>, "
                                                      "kokoro:<voice>, kokoro-torch:<voice>)")):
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


def test_offline_unknown_voice_lists_the_dirs_searched(env, monkeypatch):
    fake_bin(env / "bin", "piper")
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    monkeypatch.setenv("ANNAI_OFFLINE", "1")
    for fetch in (False, True):
        with pytest.raises(ScenarioError) as info:
            load_scenario(write(env, {"voice": "captions", "tts": "piper:nope@2"}),
                          fetch_voices=fetch)
        msg = re.sub(r"^scenario \S+: ", "", str(info.value))
        assert msg.startswith("audio: key 'tts': piper voice 'nope' not found in ")
        for d in (env / "mine", env / "xdg" / "piper-voices", env / "usrlocal", env / "usr"):
            assert str(d) in msg
        assert msg.endswith("(run: annai voices --get nope)")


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


def test_preset_in_a_base_resolves_against_the_base(env):
    fake_bin(env / "bin", "piper")
    model = put_voice(env / "shared" / "v", "amy")
    (env / "shared").mkdir(exist_ok=True)
    (env / "shared" / "base.yaml").write_text(yaml.safe_dump(
        {"base_url": "http://x", "audio": {"tts": "piper:v/amy.onnx"}}))
    path = env / "t.yaml"
    path.write_text(yaml.safe_dump({"extends": "shared/base.yaml", "audio": {"voice": "captions"},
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


def test_preset_fingerprint_is_the_string_the_onnx_size_and_the_json_digest(env, monkeypatch):
    sc = project(env / "p", env / "v1", monkeypatch)
    inputs, files = fingerprint_inputs(sc, "a", "compose")
    assert inputs == {"audio.voice": "captions", "audio.tts": ["piper:amy", 5]}  # b"model"
    assert files == [env / "v1" / "amy.onnx.json"]
    # an unresolved (never spoken) preset is just its string
    unspoken = load_scenario(write(env / "p", {"tts": "piper:amy"}))
    assert fingerprint_inputs(unspoken, "a", "compose") == ({"audio.tts": "piper:amy"}, [])


def test_preset_fingerprint_tracks_the_onnx_size(env, monkeypatch):
    sc = project(env / "p", env / "v1", monkeypatch)
    before = compose_fingerprint(sc, "a")
    ident = tts_command(effective_settings(sc).audio.tts)[1]
    (env / "v1" / "amy.onnx").write_bytes(b"MODEL")  # same size: not noticed (by design)
    assert compose_fingerprint(sc, "a") == before
    (env / "v1" / "amy.onnx").write_bytes(b"a bigger model")
    assert compose_fingerprint(sc, "a") != before
    assert tts_command(effective_settings(sc).audio.tts)[1] != ident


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
    assert ident1[:2] == ["preset", "piper:amy"] and ident1[3] == "5"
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


# --- annai voices ----------------------------------------------------------------------------

from typer.testing import CliRunner  # noqa: E402

import annai.cli as cli  # noqa: E402

runner = CliRunner()

ESPEAK_VOICES = '''Pty Language       Age/Gender VoiceName          File                 Other Languages
 5  af              --/M      Afrikaans          gmw/af
 2  en-us           --/M      English_(America)  gmw/en-US            (en 3)
'''


def test_voices_lists_piper_voices_by_dir_and_engines(env, monkeypatch):
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    put_voice(env / "mine", "en_US-amy-medium", onnx=b"x" * 3_000_000)
    put_voice(env / "usr" / "de" / "de_DE" / "thorsten" / "high", "de_DE-thorsten-high",
              quality="high", lang="de_DE")
    fake_bin(env / "bin", "piper")
    result = runner.invoke(cli.app, ["voices"])
    assert result.exit_code == 0, result.output
    out = result.output
    assert re.search(r"piper\s+installed", out)
    assert re.search(r"espeak-ng\s+not found", out)
    assert str(env / "mine") in out and str(env / "usr") in out
    assert re.search(r"en_US-amy-medium\s+en_US\s+medium\s+1 spk\s+3\.0 MB\s+\.", out)
    assert re.search(r"de_DE-thorsten-high\s+de_DE\s+high\s+.*de/de_DE/thorsten/high", out)
    assert out.index(str(env / "mine")) < out.index("en_US-amy-medium") < out.index(str(env / "usr"))
    assert f"annai voices --get NAME (or hub:SLUG) downloads to {env / 'mine'};" in out
    assert "espeak-ng voices" not in out


def test_voices_lists_espeak_voices_when_installed(env):
    fake_bin(env / "bin", "espeak-ng",
             "import sys\nassert sys.argv[1:] == ['--voices']\n"
             f"print({ESPEAK_VOICES!r}, end='')")
    result = runner.invoke(cli.app, ["voices"])
    assert result.exit_code == 0, result.output
    assert re.search(r"espeak-ng\s+installed", result.output)
    assert re.search(r"piper\s+not found \(install it: uv tool install piper-tts\)", result.output)
    assert "English_(America)" in result.output and "espeak-ng:<name>" in result.output
    assert "no piper voices" in result.output.lower()




# --- annai voices --get (a local server, never the network) ----------------------------------

import functools  # noqa: E402
import hashlib  # noqa: E402
import threading  # noqa: E402
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402


class _Quiet(SimpleHTTPRequestHandler):
    """Serves files quietly. Tests can make it misbehave: ``truncate`` (suffixes whose body is
    cut short of the announced Content-Length) and ``redirect`` (path -> Location)."""
    truncate: tuple[str, ...] = ()
    redirect: dict[str, str] = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in self.redirect:
            self.send_response(302)
            self.send_header("Location", self.redirect[path])
            self.end_headers()
            return
        if self.truncate and path.endswith(self.truncate):
            body = Path(self.translate_path(path)).read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: len(body) // 2])
            self.close_connection = True
            return
        super().do_GET()


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """A local stand-in for the piper-voices repo: voices.json plus two voices' files, with
    ``voices.VOICES_URL`` pointed at it. Returns (served dir, catalog)."""
    root = tmp_path / "hub"
    catalog = {}
    for name, lang, quality in (("en_US-amy-medium", "en_US", "medium"),
                                ("en_GB-alba-medium", "en_GB", "medium")):
        family, speaker = lang.split("_")[0], name.split("-")[1]
        rel = f"{family}/{lang}/{speaker}/{quality}"
        files = {}
        for suffix, body in ((".onnx", name.encode() * 50_000),
                             (".onnx.json", json.dumps({"language": {"code": lang}}).encode()),
                             ("MODEL_CARD", b"card")):
            fname = suffix if suffix == "MODEL_CARD" else name + suffix
            (root / rel).mkdir(parents=True, exist_ok=True)
            (root / rel / fname).write_bytes(body)
            files[f"{rel}/{fname}"] = {"size_bytes": len(body),
                                       "md5_digest": hashlib.md5(body).hexdigest()}
        catalog[name] = {"key": name, "name": speaker, "language": {"code": lang},
                         "quality": quality, "files": files, "aliases": []}
    (root / "voices.json").write_text(json.dumps(catalog))
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(voices, "VOICES_URL", f"http://127.0.0.1:{server.server_port}/")
    yield root, catalog
    server.shutdown()
    server.server_close()


def test_get_downloads_into_the_first_search_dir(env, hub, monkeypatch):
    root, _ = hub
    monkeypatch.setenv("ANNAI_VOICES", os.pathsep.join([str(env / "mine"), str(env / "other")]))
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium", "en_GB-alba-medium"])
    assert result.exit_code == 0, result.output
    for name, rel in (("en_US-amy-medium", "en/en_US/amy/medium"),
                      ("en_GB-alba-medium", "en/en_GB/alba/medium")):
        for suffix in (".onnx", ".onnx.json"):
            got = env / "mine" / f"{name}{suffix}"
            assert got.read_bytes() == (root / rel / f"{name}{suffix}").read_bytes()
    assert not (env / "mine" / "MODEL_CARD").exists()
    assert sorted(p.name for p in (env / "mine").iterdir()) == sorted(  # no part files left
        f"{n}{s}" for n in ("en_US-amy-medium", "en_GB-alba-medium") for s in (".onnx", ".onnx.json"))
    assert "en_US-amy-medium.onnx" in result.output and "MB" in result.output
    assert find_voice("en_US-amy-medium", search_dirs()) == env / "mine" / "en_US-amy-medium.onnx"
    # again: present and verified, nothing fetched
    again = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert again.exit_code == 0 and "already" in again.output


def test_get_defaults_to_the_xdg_dir(env, hub):
    result = runner.invoke(cli.app, ["voices", "--get", "en_GB-alba-medium"])
    assert result.exit_code == 0, result.output
    assert (env / "xdg" / "piper-voices" / "en_GB-alba-medium.onnx.json").is_file()


def test_get_unknown_name_lists_close_matches_and_fetches_nothing(env, hub):
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium", "en_US-ammy-medium"])
    assert result.exit_code == 1
    assert "unknown piper voice 'en_US-ammy-medium'" in result.output
    assert "en_US-amy-medium" in result.output.split("did you mean", 1)[1]
    assert not (env / "xdg" / "piper-voices").exists()


def test_get_bad_md5_leaves_nothing(env, hub):
    root, catalog = hub
    entry = catalog["en_US-amy-medium"]
    entry["files"]["en/en_US/amy/medium/en_US-amy-medium.onnx"]["md5_digest"] = "0" * 32
    (root / "voices.json").write_text(json.dumps(catalog))
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1
    assert "md5 mismatch" in result.output
    dest = env / "xdg" / "piper-voices"
    assert not dest.exists() or list(dest.iterdir()) == []


def test_get_unreachable_server_is_a_clean_error(env, monkeypatch):
    monkeypatch.setattr(voices, "VOICES_URL", "http://127.0.0.1:9/")
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1
    assert "cannot fetch" in result.output and "voices.json" in result.output


def test_get_needs_names(env):
    result = runner.invoke(cli.app, ["voices", "--get"])
    assert result.exit_code == 2


def _no_files(env):
    dest = env / "xdg" / "piper-voices"
    return not dest.exists() or not any(  # the cached PiperHub catalog is not a voice
        p.is_file() and p != dest / "hub" / "models.json" for p in dest.rglob("*"))


def test_get_truncated_download_is_an_error_even_without_a_checksum_check(env, hub, monkeypatch):
    monkeypatch.setattr(_Quiet, "truncate", (".onnx",))
    _, catalog = hub
    files = catalog["en_US-amy-medium"]["files"]
    monkeypatch.setattr(_AnyMd5, "want", files["en/en_US/amy/medium/en_US-amy-medium.onnx"]["md5_digest"])
    monkeypatch.setattr(voices.hashlib, "md5", _AnyMd5)  # only the length can catch it
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1, result.output
    assert "incomplete" in result.output
    assert _no_files(env)


class _AnyMd5:
    """An md5 whose digest always matches the catalog's, to isolate the length check."""
    want = ""

    def __init__(self, *a):
        pass

    def update(self, b):
        pass

    def hexdigest(self):
        return _AnyMd5.want


def test_get_truncated_catalog_is_a_clean_error(env, hub, monkeypatch):
    monkeypatch.setattr(_Quiet, "truncate", ("voices.json",))
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1, result.output
    assert "cannot fetch" in result.output and "voices.json" in result.output


def test_get_needs_an_md5_in_the_catalog(env, hub):
    root, catalog = hub
    del catalog["en_US-amy-medium"]["files"]["en/en_US/amy/medium/en_US-amy-medium.onnx"]["md5_digest"]
    (root / "voices.json").write_text(json.dumps(catalog))
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1
    assert "lists no md5" in result.output
    assert _no_files(env)


def test_get_refuses_a_redirect_to_plain_http(env, hub, monkeypatch):
    monkeypatch.setattr(_Quiet, "redirect", {"/voices.json": "http://127.0.0.1:9/voices.json"})
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1
    assert "refusing a redirect to a non-https URL" in result.output


def test_https_only_redirect_handler():
    import urllib.request
    handler = voices._HttpsOnly()
    req = urllib.request.Request("https://huggingface.co/x")
    with pytest.raises(urllib.error.URLError, match="non-https"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://cdn.example/x")
    for good in ("https://us.aws.cdn.hf.co/xet-bridge-us/x", "https://cas-bridge.xethub.hf.co/x",
                 "https://cdn-lfs.huggingface.co/x", "https://huggingface.co/api/resolve-cache/x",
                 "https://hf.co/x", "https://raw.githubusercontent.com/a/b/main/models.json"):
        assert handler.redirect_request(req, None, 302, "Found", {}, good).full_url == good
    for bad in ("https://cdn.example/x", "https://huggingface.co.evil.com/x", "https://evilhf.co/x",
                "https://user@evil.example/x", "https://evil.example/huggingface.co/x"):
        with pytest.raises(urllib.error.URLError, match="not an allowed host"):
            handler.redirect_request(req, None, 302, "Found", {}, bad)


def test_get_into_an_unwritable_dir_is_a_clean_error(env, hub, monkeypatch):
    locked = env / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        for dest in (locked, locked / "sub"):  # mkstemp fails; mkdir fails
            monkeypatch.setenv("ANNAI_VOICES", str(dest))
            result = runner.invoke(cli.app, ["voices", "--get", "en_GB-alba-medium"])
            assert result.exit_code == 1, result.output
            assert "cannot write" in result.output and str(dest) in result.output
            assert result.exception is None or isinstance(result.exception, SystemExit)
    finally:
        locked.chmod(0o700)


def test_voices_marks_shadowed_copies(env, monkeypatch):
    monkeypatch.setenv("ANNAI_VOICES", os.pathsep.join([str(env / "a"), str(env / "b")]))
    put_voice(env / "a" / "deep", "v")
    put_voice(env / "a" / "zz", "v")
    put_voice(env / "b", "v")
    put_voice(env / "b", "w")
    lines = runner.invoke(cli.app, ["voices"]).output.splitlines()
    rows = [line for line in lines if line.strip().startswith(("v ", "w "))]
    assert len(rows) == 4
    assert "shadowed" not in rows[0] and rows[0].rstrip().endswith("deep")
    assert "(shadowed)" in rows[1] and "zz" in rows[1]
    assert "(shadowed)" in rows[2]  # v in b
    assert "shadowed" not in rows[3]  # w


# --- speakers (@<speaker>) and the sid check -------------------------------------------------

def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb_field(num: int, payload: bytes) -> bytes:
    return _pb_varint(num << 3 | 2) + _pb_varint(len(payload)) + payload


def fake_onnx(inputs: list[str]) -> bytes:
    """A minimal ONNX ModelProto: ir_version, a graph with a node, an initializer and the
    named inputs (only what the scanner reads is real)."""
    graph = (_pb_field(1, b"\x0a\x01x" * 3)  # a node
             + _pb_field(5, b"\x00" * 300)  # an initializer's bytes
             + b"".join(_pb_field(11, _pb_field(1, name.encode()) + _pb_field(2, b"\x0a\x00"))
                        for name in inputs)
             + _pb_field(12, _pb_field(1, b"output")))
    return _pb_varint(1 << 3 | 0) + _pb_varint(8) + _pb_field(7, graph)


ARCTIC = {"awb": 0, "rms": 1, "slt": 2, "ksp": 3}
SPEAKS = ["input", "input_lengths", "scales", "sid"]
SILENT = ["input", "input_lengths", "scales"]


def multi_voice(root: Path, name: str, speakers: dict[str, int] | int, inputs=SPEAKS) -> Path:
    """A voice whose json lists ``speakers`` (a name -> id map, or just a count)."""
    count = speakers if isinstance(speakers, int) else len(speakers)
    config = {"language": {"code": "en_US"}, "audio": {"quality": "medium"},
              "num_speakers": count,
              "speaker_id_map": {} if isinstance(speakers, int) else speakers}
    return put_voice(root, name, onnx=fake_onnx(inputs), config=config)


def test_onnx_inputs_reads_the_graph_input_names(tmp_path):
    path = tmp_path / "m.onnx"
    path.write_bytes(fake_onnx(SPEAKS))
    assert voices.onnx_inputs(path) == SPEAKS
    path.write_bytes(b"model")  # not an onnx graph: unknown, never an error
    assert voices.onnx_inputs(path) is None
    path.write_bytes(fake_onnx(SPEAKS)[:-20])  # truncated
    assert voices.onnx_inputs(path) is None
    assert voices.onnx_inputs(tmp_path / "missing.onnx") is None


def test_parse_speakers():
    p = parse_preset("piper:en_US-arctic-medium@slt", "tts", BASE)
    assert (p.spec, p.voice, p.speaker) == ("piper:en_US-arctic-medium@slt",
                                            "en_US-arctic-medium", "slt")
    assert parse_preset("piper:amy", "tts", BASE).speaker is None
    path = parse_preset("piper:voices/amy.onnx@2", "tts", BASE)
    assert (path.path, path.speaker) == (Path("/proj/voices/amy.onnx"), "2")
    odd = parse_preset("piper:voices/a@b/amy.onnx", "tts", BASE)  # an @ inside a path
    assert (odd.path, odd.speaker) == (Path("/proj/voices/a@b/amy.onnx"), None)
    for bad in ("piper:amy@", "piper:@slt", "espeak-ng:en-us@x"):
        with pytest.raises(ScenarioError, match="must be an argv list or a preset"):
            parse_preset(bad, "tts", BASE)


def speak_with(env, tts: str):
    fake_bin(env / "bin", "piper")
    sc = load_scenario(write(env, {"voice": "captions", "tts": tts}))
    return effective_settings(sc).audio.tts


def test_speaker_by_name_or_id_passes_speaker_to_piper(env):
    model = multi_voice(env / "xdg" / "piper-voices", "arctic", ARCTIC)
    tts = speak_with(env, "piper:arctic@slt")
    assert tts.argv() == ("piper", "--model", str(model), "--output_file", "{out}",
                          "--speaker", "2")
    assert speak_with(env, "piper:arctic@3").argv()[-2:] == ("--speaker", "3")
    assert speak_with(env, "piper:arctic").argv()[-2:] == ("--speaker", "0")  # the first


def test_a_name_wins_over_an_id_that_looks_the_same(env):
    multi_voice(env / "xdg" / "piper-voices", "aru", {"03": 0, "06": 1, "01": 2})
    assert speak_with(env, "piper:aru@01").argv()[-1] == "2"
    assert speak_with(env, "piper:aru@1").argv()[-1] == "1"


def test_single_speaker_voice_gets_no_speaker_flag(env):
    put_voice(env / "xdg" / "piper-voices", "amy")
    assert "--speaker" not in speak_with(env, "piper:amy").argv()
    assert "--speaker" not in speak_with(env, "piper:amy@0").argv()
    with pytest.raises(ScenarioError, match=re.escape(
            "audio: key 'tts': speaker 1 is out of range: piper:amy@1 has 1 speaker (id 0)")):
        speak_with(env, "piper:amy@1")


def test_unknown_speaker_lists_up_to_20(env):
    many = {f"p{i:03}": i for i in range(25)}
    multi_voice(env / "xdg" / "piper-voices", "lots", many)
    with pytest.raises(ScenarioError) as info:
        speak_with(env, "piper:lots@bob")
    msg = re.sub(r"^scenario \S+: ", "", str(info.value))
    assert msg.startswith("audio: key 'tts': unknown speaker 'bob' for piper:lots@bob; "
                          "its 25 speakers: 0 p000, 1 p001, ")
    assert "19 p019" in msg and "20 p020" not in msg
    assert msg.endswith("19 p019 (and 5 more)")
    with pytest.raises(ScenarioError, match=re.escape(
            "speaker 25 is out of range: piper:lots@25 has 25 speakers (ids 0-24): 0 p000")):
        speak_with(env, "piper:lots@25")
    multi_voice(env / "xdg" / "piper-voices", "few", ARCTIC)
    with pytest.raises(ScenarioError) as few:
        speak_with(env, "piper:few@bob")
    assert str(few.value).endswith("its 4 speakers: 0 awb, 1 rms, 2 slt, 3 ksp")


def test_speakers_without_names_are_ids(env):
    multi_voice(env / "xdg" / "piper-voices", "anon", 3)
    assert speak_with(env, "piper:anon@2").argv()[-1] == "2"
    with pytest.raises(ScenarioError, match=re.escape("its 3 speakers: 0, 1, 2")):
        speak_with(env, "piper:anon@x")


def test_json_speakers_without_a_sid_input_is_a_clear_load_error(env):
    model = multi_voice(env / "xdg" / "piper-voices", "bad", ARCTIC, inputs=SILENT)
    config = f"{model}.json"
    with pytest.raises(ScenarioError) as info:
        speak_with(env, "piper:bad")
    msg = re.sub(r"^scenario \S+: ", "", str(info.value))
    assert msg.startswith(f"audio: key 'tts': {config} says num_speakers is 4, but ")
    assert "has no 'sid' input" in msg and '"num_speakers": 1' in msg
    # a model the scanner cannot read is not judged
    (env / "xdg" / "piper-voices" / "bad.onnx").write_bytes(b"model")
    assert speak_with(env, "piper:bad").argv()[-1] == "0"


def test_speaker_is_in_the_compose_fingerprint_and_voice_cache_key_only(env, monkeypatch):
    multi_voice(env / "v", "arctic", ARCTIC)
    monkeypatch.setenv("ANNAI_VOICES", str(env / "v"))
    fake_bin(env / "bin", "piper")
    one = load_scenario(write(env, {"voice": "captions", "tts": "piper:arctic@slt"}))
    compose, record = compose_fingerprint(one, "a"), record_fingerprint(one, "a")
    ident = tts_command(effective_settings(one).audio.tts)[1]
    two = load_scenario(write(env, {"voice": "captions", "tts": "piper:arctic@awb"}))
    assert compose_fingerprint(two, "a") != compose
    assert record_fingerprint(two, "a") == record
    assert tts_command(effective_settings(two).audio.tts)[1] != ident


# --- hub:<slug> (PiperHub voices) ------------------------------------------------------------

def put_hub_voice(root: Path, slug: str, **kw) -> Path:
    return put_voice(root / "hub", slug, **kw)


def test_parse_hub_presets():
    p = parse_preset("hub:glados-english-us-high-quality", "tts", BASE)
    assert (p.engine, p.voice, p.path, p.speaker, p.hub) == (
        "piper", "glados-english-us-high-quality", None, None, True)
    assert parse_preset("hub:arctic-english-us-medium@slt", "tts", BASE).speaker == "slt"
    assert parse_preset("hub:voice-1", "tts", BASE).voice == "voice-1"
    assert parse_preset("piper:amy", "tts", BASE).hub is False
    for bad in ("hub:", "hub:Glados", "hub:a_b", "hub:a--b", "hub:-a", "hub:a/b", "hub:a.onnx"):
        with pytest.raises(ScenarioError, match="must be an argv list or a preset"):
            parse_preset(bad, "tts", BASE)


def test_hub_voices_live_in_the_hub_subdir_of_each_voices_dir(env, monkeypatch):
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    later = put_hub_voice(env / "usr", "glados")
    assert speak_with(env, "hub:glados").model == later
    first = put_hub_voice(env / "mine", "glados")
    assert speak_with(env, "hub:glados").model == first
    # a hub voice is not a piper:<name> voice
    assert speak_with(env, "piper:glados").missing


def test_unknown_hub_voice_names_the_hub_dirs(env, monkeypatch):
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    monkeypatch.setenv("ANNAI_OFFLINE", "1")
    with pytest.raises(ScenarioError) as info:
        speak_with(env, "hub:nope")
    msg = re.sub(r"^scenario \S+: ", "", str(info.value))
    assert msg.startswith("audio: key 'tts': hub voice 'nope' not found in "
                          f"{env / 'mine' / 'hub'}, {env / 'xdg' / 'piper-voices' / 'hub'}")
    assert msg.endswith("(run: annai voices --get hub:nope)")


class _Files(SimpleHTTPRequestHandler):
    """A local stand-in for Hugging Face: GET serves files; HEAD answers like HF's resolve
    URLs (a 302 carrying X-Linked-Etag/X-Linked-Size), or per ``heads`` (path -> (status,
    headers)). ``truncate`` cuts bodies short as in ``_Quiet``."""
    heads: dict[str, tuple[int, dict[str, str]]] = {}
    truncate: tuple[str, ...] = ()
    moves: dict[str, str] = {}  # GET path -> a 302 Location

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        path = self.path.split("?", 1)[0]
        file = Path(self.translate_path(path))
        if path in self.heads:
            code, headers = self.heads[path]
        elif file.is_file():
            body = file.read_bytes()
            etag = (hashlib.sha256(body).hexdigest() if path.endswith(".onnx")
                    else hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest())
            code, headers = 302, {"Location": "https://us.aws.cdn.hf.co/x", "Content-Length": "12",
                                  "X-Linked-Etag": f'"{etag}"', "X-Linked-Size": str(len(body))}
        else:
            code, headers = 404, {}
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in self.moves:
            self.send_response(302)
            self.send_header("Location", self.moves[path])
            self.end_headers()
            return
        if self.truncate and path.endswith(self.truncate):
            body = Path(self.translate_path(path)).read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: len(body) // 2])
            self.close_connection = True
            return
        super().do_GET()


GLADOS = "glados-english-us-high-quality"


@pytest.fixture
def phub(tmp_path, monkeypatch):
    """A local PiperHub: the catalog (models.json) and Hugging Face files, served from
    ``tmp_path/ph``. Returns (served dir, catalog list, base URL)."""
    root = tmp_path / "ph"
    entries = []
    for slug, repo, onnx, config, licence, extra in (
            (GLADOS, "systemofapwne/piper-en_US-glados-high", "model.onnx", "config.json", "", {}),
            ("arctic-english-us-medium", "someone/arctic", "en/arctic.onnx", "en/arctic.onnx.json",
             "MIT", {"num_speakers": 2, "speaker_id_map": {"awb": 0, "slt": 1}}),
            ("nc-voice", "someone/nc", "nc.onnx", "nc.onnx.json", "CC BY-NC-SA 4.0", {}),
            ("broken-voice", "someone/broken", "b.onnx", "b.onnx.json", "MIT", {})):
        (root / repo / "resolve" / "main" / onnx).parent.mkdir(parents=True, exist_ok=True)
        (root / repo / "resolve" / "main" / onnx).write_bytes(
            fake_onnx(SPEAKS if extra else SILENT) + slug.encode() * 30_000)
        (root / repo / "resolve" / "main" / config).write_text(json.dumps(
            {"language": {"code": "en_US"}, "audio": {"quality": "high"}, **extra}))
        entries.append({"slug": slug, "name": slug.title(), "repo": repo, "onnx": onnx,
                        "json": config, "license": licence, "lang": "en", "quality": "high",
                        "usable": slug != "broken-voice", "piperPlus": False,
                        "voices": 2 if extra else 1})
    (root / "models.json").write_text(json.dumps(entries))
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Files, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    monkeypatch.setattr(piperhub, "CATALOG_URL", base + "models.json")
    monkeypatch.setattr(piperhub, "FILES_URL", base)
    yield root, entries, base
    server.shutdown()
    server.server_close()


def _hub_files(env, slug, where="xdg/piper-voices"):
    d = env / where / "hub"
    return [d / f"{slug}{s}" for s in (".onnx", ".onnx.json", ".source.json")]


def test_get_hub_voice_verifies_and_records_its_source(env, phub):
    root, _, base = phub
    result = runner.invoke(cli.app, ["voices", "--get", f"hub:{GLADOS}"])
    assert result.exit_code == 0, result.output
    onnx, config, source = _hub_files(env, GLADOS)
    served = root / "systemofapwne/piper-en_US-glados-high/resolve/main"
    assert onnx.read_bytes() == (served / "model.onnx").read_bytes()
    assert config.read_bytes() == (served / "config.json").read_bytes()
    assert sorted(p.name for p in onnx.parent.iterdir()) == sorted(
        [*(p.name for p in (onnx, config, source)), "models.json"])  # + the cached catalog
    meta = json.loads(source.read_text())
    assert meta["page"] == f"https://piperhub.org/model/{GLADOS}/"
    assert meta["license"] == "not specified"
    assert meta["files"]["onnx"] == {
        "url": f"{base}systemofapwne/piper-en_US-glados-high/resolve/main/model.onnx",
        "sha256": hashlib.sha256(onnx.read_bytes()).hexdigest(), "size": onnx.stat().st_size}
    assert meta["files"]["json"]["sha256"] == hashlib.sha256(config.read_bytes()).hexdigest()
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", meta["fetched"])
    out = result.output
    assert "licence: not specified" in out and "warning:" in out
    assert f"{GLADOS}.onnx" in out and "MB" in out
    assert f"audio.tts: hub:{GLADOS}" in out
    assert speak_with(env, f"hub:{GLADOS}").model == onnx
    again = runner.invoke(cli.app, ["voices", "--get", f"hub:{GLADOS}"])
    assert again.exit_code == 0 and "already present" in again.output


def test_get_hub_licence_warnings(env, phub):
    ok = runner.invoke(cli.app, ["voices", "--get", "hub:arctic-english-us-medium"])
    assert ok.exit_code == 0, ok.output
    assert "licence: MIT" in ok.output and "warning:" not in ok.output
    nc = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert nc.exit_code == 0, nc.output
    assert "licence: CC BY-NC-SA 4.0" in nc.output
    assert "warning:" in nc.output and "non-commercial" in nc.output


def test_get_hub_and_piper_voices_together(env, phub, hub):
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium", "piper:en_GB-alba-medium",
                                     "hub:nc-voice@0"])
    assert result.exit_code == 0, result.output
    for path in (env / "xdg/piper-voices/en_US-amy-medium.onnx",
                 env / "xdg/piper-voices/en_GB-alba-medium.onnx", *_hub_files(env, "nc-voice")):
        assert path.is_file(), path


def test_get_hub_unknown_slug_lists_close_matches_and_writes_nothing(env, phub):
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice", "hub:glados-english-us-high"])
    assert result.exit_code == 1
    assert "unknown PiperHub voice 'glados-english-us-high'" in result.output
    assert GLADOS in result.output.split("did you mean", 1)[1]
    assert _no_files(env)


def test_get_hub_refuses_unusable_and_off_site_files(env, phub):
    root, entries, _ = phub
    result = runner.invoke(cli.app, ["voices", "--get", "hub:broken-voice"])
    assert result.exit_code == 1 and "unusable" in result.output
    cache = env / "xdg" / "piper-voices" / "hub" / "models.json"
    entries[2]["onnx"] = "https://evil.example/nc.onnx"
    (root / "models.json").write_text(json.dumps(entries))
    cache.unlink()
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1 and "not on Hugging Face" in result.output
    entries[2]["onnx"] = "../../etc/passwd"
    (root / "models.json").write_text(json.dumps(entries))
    cache.unlink()
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1 and "bad file path" in result.output
    assert _no_files(env)


@pytest.mark.parametrize("headers", [
    {},  # nothing at all
    {"X-Linked-Size": "10"},  # a size but no hash
    {"ETag": 'W/"0123456789abcdef0123456789abcdef01234567"'},  # a weak etag
])
def test_get_hub_refuses_a_file_without_a_checksum(env, phub, monkeypatch, headers):
    monkeypatch.setattr(_Files, "heads", {"/someone/nc/resolve/main/nc.onnx": (302, headers)})
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1, result.output
    assert "no checksum" in result.output
    assert _no_files(env)


def test_get_hub_uses_etag_and_length_of_a_plain_200(env, phub, monkeypatch):
    root, _, _ = phub
    body = (root / "someone/nc/resolve/main/nc.onnx.json").read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest()
    monkeypatch.setattr(_Files, "heads", {"/someone/nc/resolve/main/nc.onnx.json": (
        200, {"ETag": f'"{blob}"', "Content-Length": str(len(body))})})
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 0, result.output


def test_get_hub_bad_hash_or_truncation_leaves_nothing(env, phub, monkeypatch):
    size = (phub[0] / "someone/nc/resolve/main/nc.onnx").stat().st_size
    monkeypatch.setattr(_Files, "heads", {"/someone/nc/resolve/main/nc.onnx": (
        302, {"X-Linked-Etag": '"' + "0" * 64 + '"', "X-Linked-Size": str(size)})})
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1 and "sha256 mismatch" in result.output
    assert _no_files(env)
    monkeypatch.setattr(_Files, "heads", {})
    monkeypatch.setattr(_Files, "truncate", (".onnx",))
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1 and "incomplete" in result.output
    assert _no_files(env)


def test_get_hub_unreachable_catalog_is_a_clean_error(env):
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1
    assert "cannot fetch" in result.output and "127.0.0.1:9" in result.output


# --- download on first use -------------------------------------------------------------------

def test_a_missing_voice_is_left_for_the_build_by_default(env, hub):
    fake_bin(env / "bin", "piper")
    for tts in ("piper:en_US-amy-medium", f"hub:{GLADOS}@1"):
        sc = load_scenario(write(env, {"voice": "captions", "tts": tts}))
        preset = effective_settings(sc).audio.tts
        assert preset.missing and preset.model is None
        assert fingerprint_inputs(sc, "a", "compose")[0]["audio.tts"] == tts
    assert not (env / "xdg").exists()  # nothing fetched


def test_fetch_voices_downloads_a_missing_piper_voice(env, hub, capsys, monkeypatch):
    fake_bin(env / "bin", "piper")
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    sc = load_scenario(write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"}),
                       fetch_voices=True)
    preset = effective_settings(sc).audio.tts
    assert preset.model == env / "mine" / "en_US-amy-medium.onnx" and not preset.missing
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if ".onnx" in line]
    assert len(lines) == 2 and "en_US-amy-medium.onnx  " in lines[0] and "md5 ok" in lines[0]
    assert "use it with" not in err
    # installed now: a second load downloads nothing
    load_scenario(write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"}),
                  fetch_voices=True)
    assert capsys.readouterr().err == ""


def test_fetch_voices_downloads_a_missing_hub_voice(env, phub, capsys):
    fake_bin(env / "bin", "piper")
    sc = load_scenario(write(env, {"voice": "captions", "tts": "hub:arctic-english-us-medium@slt"}),
                       fetch_voices=True)
    preset = effective_settings(sc).audio.tts
    assert preset.model == env / "xdg" / "piper-voices" / "hub" / "arctic-english-us-medium.onnx"
    assert preset.argv()[-2:] == ("--speaker", "1")
    assert "licence: MIT" in capsys.readouterr().err


def test_fetch_voices_failure_is_a_clean_load_error(env, hub):
    fake_bin(env / "bin", "piper")
    with pytest.raises(ScenarioError) as info:
        load_scenario(write(env, {"voice": "captions", "tts": "piper:en_US-amyy-medium"}),
                      fetch_voices=True)
    msg = re.sub(r"^scenario \S+: ", "", str(info.value))
    assert msg.startswith("audio: key 'tts': cannot download piper:en_US-amyy-medium: "
                          "unknown piper voice 'en_US-amyy-medium'; did you mean en_US-amy-medium")
    with pytest.raises(ScenarioError, match="cannot download hub:x: cannot fetch http://127.0.0.1:9/"):
        load_scenario(write(env, {"voice": "captions", "tts": "hub:x"}), fetch_voices=True)


def test_no_download_without_the_engine(env, hub):
    with pytest.raises(ScenarioError, match="'piper' not found on PATH"):
        load_scenario(write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"}),
                      fetch_voices=True)
    assert not (env / "xdg").exists()


def test_status_reports_a_missing_voice_and_downloads_nothing(env, hub):
    fake_bin(env / "bin", "piper")
    path = write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"})
    result = runner.invoke(cli.app, ["status", str(path)])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[0] == "missing voice piper:en_US-amy-medium (downloads on build)"
    assert not (env / "xdg").exists()


def test_build_downloads_a_missing_voice_at_load(env, hub, monkeypatch):
    fake_bin(env / "bin", "piper")
    seen = []

    def build(sc, **kw):
        seen.append(effective_settings(sc).audio.tts)
        raise cli.BuildError("stop here")

    monkeypatch.setattr(cli, "build", build)
    path = write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"})
    result = runner.invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 1 and "stop here" in result.output
    assert seen[0].model == env / "xdg" / "piper-voices" / "en_US-amy-medium.onnx"
    monkeypatch.setenv("ANNAI_OFFLINE", "1")
    (env / "xdg" / "piper-voices" / "en_US-amy-medium.onnx").unlink()
    result = runner.invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 2
    assert "(run: annai voices --get en_US-amy-medium)" in result.output


def test_builder_refuses_a_voice_that_was_never_downloaded(env, hub):
    from annai.builder import BuildError, build
    fake_bin(env / "bin", "piper")
    sc = load_scenario(write(env, {"voice": "captions", "tts": "piper:en_US-amy-medium"}))
    with pytest.raises(BuildError, match=re.escape(
            "voice piper:en_US-amy-medium is not installed (run: annai voices --get "
            "en_US-amy-medium)")):
        build(sc)


def test_get_offline_downloads_nothing(env, monkeypatch):
    monkeypatch.setenv("ANNAI_OFFLINE", "1")
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1
    assert "ANNAI_OFFLINE" in result.output


@pytest.mark.parametrize("value, offline", [("1", True), ("yes", True), ("0", False), ("", False)])
def test_offline_values(monkeypatch, value, offline):
    monkeypatch.setenv("ANNAI_OFFLINE", value)
    assert voices.offline() is offline


# --- remote text is cleaned before it reaches the terminal -----------------------------------

ESC = "\x1b[2J\x1b]0;pwned\x07"


@pytest.mark.parametrize("value, shown, warned", [
    (f"MIT{ESC}", "MIT[2J]0;pwned", False),
    ("\x1b\x07\x9b", "not specified", True),  # nothing printable left
    ("x" * 500, "x" * 199 + "…", False),
])
def test_hub_licence_is_cleaned(env, phub, value, shown, warned):
    root, entries, _ = phub
    entries[1]["license"] = value
    (root / "models.json").write_text(json.dumps(entries))
    result = runner.invoke(cli.app, ["voices", "--get", "hub:arctic-english-us-medium"])
    assert result.exit_code == 0, result.output
    assert "\x1b" not in result.output and "\x07" not in result.output
    assert f"licence: {shown}  (" in result.output
    assert ("warning:" in result.output) is warned
    meta = json.loads(_hub_files(env, "arctic-english-us-medium")[2].read_text())
    assert meta["license"] == shown


def test_speaker_names_are_cleaned_in_errors(env):
    multi_voice(env / "xdg" / "piper-voices", "evil", {f"a{ESC}": 0, "b": 1})
    with pytest.raises(ScenarioError) as info:
        speak_with(env, "piper:evil@zz")
    assert "\x1b" not in str(info.value) and "\x07" not in str(info.value)
    assert "0 a[2J]0;pwned, 1 b" in str(info.value)


def test_catalog_close_matches_are_cleaned(env, phub):
    root, entries, _ = phub
    entries[0]["slug"] = "nc-voic\x1b[1m"
    (root / "models.json").write_text(json.dumps(entries))
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voic"])
    assert result.exit_code == 1 and "nc-voic[1m" in result.output.split("did you mean")[1]
    assert "\x1b" not in result.output and "\x07" not in result.output


def test_clean():
    assert voices.clean("a\x1bb\tc​d") == "abcd"
    assert voices.clean(None) == ""
    assert voices.clean("é漢") == "é漢"
    assert len(voices.clean("y" * 1000)) == 200


# --- the PiperHub catalog is cached for a day ------------------------------------------------

def test_hub_catalog_is_cached_in_the_hub_dir_for_a_day(env, phub):
    root, entries, _ = phub
    assert runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"]).exit_code == 0
    cache = env / "xdg" / "piper-voices" / "hub" / "models.json"
    assert json.loads(cache.read_text()) == entries
    (root / "models.json").write_text("[]")  # the cached copy still answers
    result = runner.invoke(cli.app, ["voices", "--get", f"hub:{GLADOS}"])
    assert result.exit_code == 0, result.output
    # a slug the cached copy does not know refetches once before giving up
    result = runner.invoke(cli.app, ["voices", "--get", "hub:brand-new"])
    assert result.exit_code == 1 and "unknown PiperHub voice" in result.output
    assert json.loads(cache.read_text()) == []
    (root / "models.json").write_text(json.dumps(entries))
    old = time.time() - 2 * 86400
    os.utime(cache, (old, old))  # stale: fetched again
    result = runner.invoke(cli.app, ["voices", "--get", "hub:arctic-english-us-medium"])
    assert result.exit_code == 0, result.output
    assert json.loads(cache.read_text()) == entries


def test_offline_uses_the_cached_catalog(env, phub, monkeypatch):
    assert runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"]).exit_code == 0
    cache = env / "xdg" / "piper-voices" / "hub" / "models.json"
    old = time.time() - 30 * 86400
    os.utime(cache, (old, old))
    monkeypatch.setenv("ANNAI_OFFLINE", "1")
    monkeypatch.setattr(piperhub, "CATALOG_URL", "http://127.0.0.1:9/models.json")
    assert [e["slug"] for e in piperhub.fetch_catalog(cache)][0] == GLADOS
    cache.unlink()
    with pytest.raises(voices.VoiceError, match="ANNAI_OFFLINE"):
        piperhub.fetch_catalog(cache)


def test_hub_source_records_the_catalog_metadata(env, phub):
    assert runner.invoke(cli.app, ["voices", "--get", "hub:arctic-english-us-medium"]).exit_code == 0
    meta = json.loads(_hub_files(env, "arctic-english-us-medium")[2].read_text())
    assert (meta["quality"], meta["lang"], meta["speakers"]) == ("high", "en", 2)


# --- annai voices <name>, and the listing's speakers and hub section -------------------------

def test_voice_details_with_speakers_paged_to_50(env, monkeypatch):
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    model = multi_voice(env / "mine", "en_US-libritts-high", {f"p{i}": i for i in range(60)})
    result = runner.invoke(cli.app, ["voices", "piper:en_US-libritts-high@p3"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == "piper:en_US-libritts-high"
    assert re.fullmatch(r"\s+path\s+" + re.escape(str(model)), lines[1])
    assert re.search(r"language\s+en_US", result.output) and re.search(r"quality\s+medium", result.output)
    assert re.search(r"speakers\s+60", result.output)
    rows = [line for line in lines if re.fullmatch(r"\s+\d+\s+p\d+", line)]
    assert len(rows) == 50 and rows[0].split() == ["0", "p0"] and rows[-1].split() == ["49", "p49"]
    assert lines[-1].strip() == "(the first 50 of 60)"
    bare = runner.invoke(cli.app, ["voices", "en_US-libritts-high"])
    assert bare.exit_code == 0 and bare.output == result.output


def test_voice_details_single_speaker_and_hub_licence(env, monkeypatch):
    put_voice(env / "xdg" / "piper-voices", "amy")
    one = runner.invoke(cli.app, ["voices", "amy"])
    assert one.exit_code == 0, one.output
    assert re.search(r"speakers\s+1$", one.output, re.M) and "licence" not in one.output
    onnx = put_hub_voice(env / "xdg" / "piper-voices", "evil-voice")
    onnx.with_name("evil-voice.source.json").write_text(json.dumps(
        {"license": f"MIT{ESC}", "page": "https://piperhub.org/model/evil-voice/"}))
    hub = runner.invoke(cli.app, ["voices", "hub:evil-voice"])
    assert hub.exit_code == 0, hub.output
    assert hub.output.splitlines()[0] == "hub:evil-voice"
    assert re.search(r"licence\s+MIT\[2J\]0;pwned$", hub.output, re.M)
    assert "\x1b" not in hub.output and "piperhub.org/model/evil-voice/" in hub.output


def test_voice_details_speaker_names_are_cleaned(env):
    multi_voice(env / "xdg" / "piper-voices", "evil", {f"a{ESC}": 0, "b": 1})
    result = runner.invoke(cli.app, ["voices", "evil"])
    assert result.exit_code == 0 and "\x1b" not in result.output and "a[2J]0;pwned" in result.output


def test_voice_details_of_a_voice_not_installed(env):
    for name, get in (("en_US-amy-medium", "en_US-amy-medium"), ("hub:x-y", "hub:x-y")):
        result = runner.invoke(cli.app, ["voices", name])
        assert result.exit_code == 1
        assert f"(run: annai voices --get {get})" in result.output
    bad = runner.invoke(cli.app, ["voices", "hub:Bad"])
    assert bad.exit_code == 2


def test_voices_lists_speakers_and_hub_voices(env, monkeypatch):
    monkeypatch.setenv("ANNAI_VOICES", str(env / "mine"))
    multi_voice(env / "mine", "arctic", ARCTIC)
    put_voice(env / "mine", "amy", onnx=b"x" * 3_000_000)
    onnx = put_hub_voice(env / "mine", "glados-voice")
    onnx.with_name("glados-voice.source.json").write_text(json.dumps({"license": "MIT"}))
    put_hub_voice(env / "usr", "other-voice")
    out = runner.invoke(cli.app, ["voices"]).output
    assert re.search(r"amy\s+en_US\s+medium\s+1 spk\s+3\.0 MB\s+\.", out)
    assert re.search(r"arctic\s+en_US\s+medium\s+4 spk", out)
    piper_part, hub_part = out.split("PiperHub voices", 1)
    assert "glados-voice" not in piper_part
    assert re.search(r"glados-voice\s+en_US\s+medium\s+1 spk\s+[\d.]+ MB\s+MIT", hub_part)
    assert re.search(r"other-voice\s+.*not specified", hub_part)
    assert str(env / "mine" / "hub") in hub_part and str(env / "usr" / "hub") in hub_part


def test_a_huge_num_speakers_is_bounded(env, monkeypatch):
    import tracemalloc
    model = multi_voice(env / "xdg" / "piper-voices", "huge", {"a": 0, "b": 5})
    config = json.loads(Path(f"{model}.json").read_text())
    config["num_speakers"] = 10**9
    Path(f"{model}.json").write_text(json.dumps(config))
    assert voices.speaker_count(config) == voices.MAX_SPEAKERS
    tracemalloc.start()
    try:
        assert speak_with(env, "piper:huge@b").argv()[-1] == "5"
        assert speak_with(env, "piper:huge@9999").argv()[-1] == "9999"
        with pytest.raises(ScenarioError, match="its 10000 speakers: 0 a, 1, 2"):
            speak_with(env, "piper:huge@zz")
        out = runner.invoke(cli.app, ["voices", "huge"]).output
        assert re.search(r"speakers\s+10000", out) and "(the first 50 of 10000)" in out
        assert re.search(r"huge\s+en_US\s+medium\s+10000 spk", runner.invoke(cli.app, ["voices"]).output)
        assert tracemalloc.get_traced_memory()[1] < 50_000_000
    finally:
        tracemalloc.stop()


# --- review round 1 --------------------------------------------------------------------------

OSC, C1 = "\x1b]0;pwned\x07", "\x9b31m"


def _set_catalog(root, entries, env):
    (root / "models.json").write_text(json.dumps(entries))
    (env / "xdg" / "piper-voices" / "hub" / "models.json").unlink(missing_ok=True)


def test_get_hub_redirect_to_an_off_list_host_is_refused(env, phub, monkeypatch):
    monkeypatch.setattr(_Quiet, "redirect", {})
    # GET of the catalog redirects off the allowlist (https) and to plain http
    for target in ("https://evil.example/models.json", "http://raw.githubusercontent.com/x"):
        root, entries, base = phub
        monkeypatch.setattr(piperhub, "CATALOG_URL", base + "moved/models.json")
        monkeypatch.setattr(_Files, "moves", {"/moved/models.json": target})
        result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
        assert result.exit_code == 1, result.output
        assert "refusing a redirect" in result.output
        assert _no_files(env)


@pytest.mark.parametrize("bad", [OSC, C1])
def test_catalog_urls_and_paths_are_cleaned_in_errors(env, phub, hub, bad):
    root, entries, _ = phub
    entries[2]["onnx"] = f"https://huggingface.co/x/{bad}y.onnx"  # an absolute URL
    _set_catalog(root, entries, env)
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1
    assert "\x1b" not in result.output and "\x9b" not in result.output and "\x07" not in result.output
    hroot, catalog = hub  # a piper catalog path
    files = catalog["en_US-amy-medium"]["files"]
    rel = "en/en_US/amy/medium/en_US-amy-medium.onnx"
    files[f"en/{bad}x.onnx"] = files.pop(rel)
    (hroot / "voices.json").write_text(json.dumps(catalog))
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1
    assert "\x1b" not in result.output and "\x9b" not in result.output and "\x07" not in result.output
    del files[f"en/{bad}x.onnx"]["md5_digest"]  # the "no md5" error names the path too
    (hroot / "voices.json").write_text(json.dumps(catalog))
    result = runner.invoke(cli.app, ["voices", "--get", "en_US-amy-medium"])
    assert result.exit_code == 1 and "lists no md5" in result.output
    assert "\x1b" not in result.output and "\x9b" not in result.output and "\x07" not in result.output
    assert _no_files(env)


def test_build_exits_1_when_its_voice_download_fails(env, hub):
    fake_bin(env / "bin", "piper")
    path = write(env, {"voice": "captions", "tts": "piper:en_US-nope-medium"})
    result = runner.invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 1, result.output
    assert "cannot download piper:en_US-nope-medium" in result.output
    path = write(env, {"voice": "captions", "tts": "hub:x"})  # unreachable catalog: same
    result = runner.invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 1 and "cannot fetch" in result.output


def test_get_hub_needs_a_size_and_stops_at_it(env, phub, monkeypatch):
    root, _, _ = phub
    body = (root / "someone/nc/resolve/main/nc.onnx").read_bytes()
    sha = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(_Files, "heads", {"/someone/nc/resolve/main/nc.onnx": (
        302, {"X-Linked-Etag": f'"{sha}"'})})
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1 and "no size" in result.output
    monkeypatch.setattr(_Files, "heads", {"/someone/nc/resolve/main/nc.onnx": (
        302, {"X-Linked-Etag": f'"{sha}"', "X-Linked-Size": "1000"})})
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1 and "larger than" in result.output
    assert _no_files(env)


def test_a_redirect_without_a_checksum_says_where_it_went(env, phub, monkeypatch):
    monkeypatch.setattr(_Files, "heads", {"/someone/nc/resolve/main/nc.onnx": (
        307, {"Location": f"/someone/renamed/{OSC}nc.onnx"})})
    result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
    assert result.exit_code == 1
    assert "redirects to /someone/renamed/]0;pwnednc.onnx" in result.output


def test_an_expired_catalog_is_used_when_the_refresh_fails(env, phub, monkeypatch):
    assert runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"]).exit_code == 0
    cache = env / "xdg" / "piper-voices" / "hub" / "models.json"
    old = time.time() - 5 * 86400
    os.utime(cache, (old, old))
    monkeypatch.setattr(piperhub, "CATALOG_URL", "http://127.0.0.1:9/models.json")
    result = runner.invoke(cli.app, ["voices", "--get", f"hub:{GLADOS}"])
    assert result.exit_code == 0, result.output
    assert "using the cached PiperHub catalog" in result.output


def test_an_unreadable_existing_file_is_a_clean_error(env, phub):
    onnx = put_hub_voice(env / "xdg" / "piper-voices", "nc-voice")
    onnx.chmod(0)
    try:
        result = runner.invoke(cli.app, ["voices", "--get", "hub:nc-voice"])
        assert result.exit_code == 1 and "cannot read" in result.output
        assert result.exception is None or isinstance(result.exception, SystemExit)
    finally:
        onnx.chmod(0o600)


@pytest.mark.parametrize("licence", ["Non Commercial use", "research only", "personal use only"])
def test_more_restrictive_licences_warn(licence):
    assert piperhub.licence_warning(licence)


def test_source_json_strings_are_cleaned(env, phub):
    root, entries, _ = phub
    entries[1]["repo_note"] = "x"
    entries[1]["name"] = f"Arctic{OSC}"
    _set_catalog(root, entries, env)
    assert runner.invoke(cli.app, ["voices", "--get", "hub:arctic-english-us-medium"]).exit_code == 0
    raw = _hub_files(env, "arctic-english-us-medium")[2].read_text()
    assert "\\u001b" not in raw and "\\u0007" not in raw


def test_onnx_reader_is_bounded(tmp_path):
    path = tmp_path / "m.onnx"
    graph = _pb_field(11, _pb_field(1, b"n" * 5000))  # a 5000-byte input name
    path.write_bytes(_pb_varint(8) + _pb_varint(8) + _pb_field(7, graph))
    assert voices.onnx_inputs(path) is None
    many = b"".join(_pb_field(1, b"") for _ in range(300_000))  # a flood of tiny nodes
    path.write_bytes(_pb_field(7, many + _pb_field(11, _pb_field(1, b"sid"))))
    started = time.monotonic()
    assert voices.onnx_inputs(path) is None
    assert time.monotonic() - started < 2


def test_huge_json_files_are_not_read(env, monkeypatch):
    monkeypatch.setattr(voices, "MAX_JSON", 1000)
    model = multi_voice(env / "xdg" / "piper-voices", "big", ARCTIC)
    Path(f"{model}.json").write_text(json.dumps({"num_speakers": 4, "pad": "x" * 2000}))
    assert voices._config(model) == {}

"""``audio.say``: respelling, phoneme markup, parsing, load checks, fingerprint side and the
spoken text of a build."""

import pytest
import yaml

from annai.cache import compose_fingerprint, record_fingerprint
from annai.models import ScenarioError, load_scenario
from annai.say import is_phonemes, respell
from annai.settings import effective_settings


def entries(**kw):
    return tuple(sorted(kw.items()))


def test_is_phonemes():
    assert is_phonemes("/a/") and is_phonemes("/vaɪˈsɛɪljə/")
    assert not is_phonemes("//") and not is_phonemes("/") and not is_phonemes("a/b")


def test_respell_word_boundaries():
    say = entries(SJVAir="S J V Air")
    assert respell("SJVAir's data", say) == "S J V Air's data"
    assert respell("SJVAirport", say) == "SJVAirport"
    assert respell("(SJVAir)", say) == "(S J V Air)"
    assert respell("mySJVAir", say) == "mySJVAir"
    assert respell("PM2.5.", (("PM2.5", "P M two point five"),)) == "P M two point five."
    assert respell("sjvair", say) == "sjvair"  # case-sensitive
    assert respell("anything", ()) == "anything"


def test_respell_longest_first_single_pass():
    say = (("PM", "pee em"), ("PM2.5", "P M two point five"))
    assert respell("PM2.5 and PM", say) == "P M two point five and pee em"
    again = (("A", "B"), ("B", "C"))
    assert respell("A B", again) == "B C"  # a replacement is never replaced again


def test_respell_phonemes():
    say = (("Visalia", "/vaɪˈsɛɪljə/"),)
    assert respell("Visalia is hot", say) == "[Visalia](/vaɪˈsɛɪljə/) is hot"


# --- loading ---------------------------------------------------------------------------------

SCENES = {"a": {"steps": [{"go": "/"}, {"caption": "Hi"}]}}


def write(root, name="t.yaml", **data):
    data = {"base_url": "http://x", "scenes": SCENES, **data}
    path = root / name
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


@pytest.mark.parametrize("say", [
    ["a"], "x", {"": "x"}, {" a": "x"}, {"a ": "x"}, {"a": ""}, {"a": "  "}, {"a": "/"},
    {"a": "//"}, {"a": "/ /"}, {"a": "/a/b/"}, {"a": " /x/"}, {"a": "x "}, {"a": "/abc"},
    {"a": "abc/"}, {"a[": "/x/"}, {"a": True}, {"a": ["x"]},
])
def test_say_parse_errors(tmp_path, say):
    with pytest.raises(ScenarioError, match="audio: key 'say'"):
        load_scenario(write(tmp_path, audio={"say": say}))


def test_say_parses_sorted(tmp_path):
    sc = load_scenario(write(tmp_path, audio={"say": {"b": "B", "a": "/x/", "n": 5}}))
    assert effective_settings(sc).audio.say == (("a", "/x/"), ("b", "B"), ("n", "5"))


TTS_KOKORO = "kokoro:af_heart"


def test_phoneme_entry_needs_kokoro(tmp_path, monkeypatch):
    from annai import voices
    monkeypatch.setattr(voices, "kokoro_installed", lambda engine: True)
    for tts in ("piper:en_US-amy-medium", "espeak-ng", ["tts", "--out", "{out}"]):
        path = write(tmp_path, audio={"tts": tts, "say": {"Visalia": "/vaɪˈsɛɪljə/"}})
        with pytest.raises(ScenarioError, match="Visalia"):
            load_scenario(path)
    ok = write(tmp_path, "ok.yaml", audio={"tts": ["tts", "--out", "{out}"],
                                          "say": {"Visalia": "vy sail ya"}})
    load_scenario(ok)


def test_say_merges_across_bases(tmp_path):
    (tmp_path / "base.yaml").write_text(yaml.safe_dump({"audio": {"say": {"SJVAir": "S J V Air"}}}))
    path = write(tmp_path, extends="base.yaml", audio={"say": {"PM2.5": "P M two point five"}})
    sc = load_scenario(path)
    assert effective_settings(sc).audio.say == (("PM2.5", "P M two point five"),
                                                ("SJVAir", "S J V Air"))


def test_say_is_compose_input(tmp_path):
    plain = load_scenario(write(tmp_path, "p.yaml"))
    empty = load_scenario(write(tmp_path, "e.yaml", audio={"say": {}}))
    said = load_scenario(write(tmp_path, "s.yaml", audio={"say": {"SJVAir": "S J V Air"}}))
    assert compose_fingerprint(empty, "a") == compose_fingerprint(plain, "a")
    assert compose_fingerprint(said, "a") != compose_fingerprint(plain, "a")
    assert record_fingerprint(said, "a") == record_fingerprint(plain, "a")


def test_phoneme_entry_needs_an_english_torch_voice(tmp_path, monkeypatch):
    from annai import voices
    monkeypatch.setattr(voices, "kokoro_installed", lambda engine: True)
    monkeypatch.setenv("ANNAI_VOICES", str(tmp_path / "v"))
    for engine, voice in (("kokoro-torch", "af_heart"), ("kokoro-torch", "bf_emma"),
                          ("kokoro", "ef_dora")):
        from annai import kokoro_voices
        here = tmp_path / "v" / engine
        for name in kokoro_voices.required(engine, voice):
            (here / name).parent.mkdir(parents=True, exist_ok=True)
            (here / name).write_bytes(b"x")
        load_scenario(write(tmp_path, audio={"tts": f"{engine}:{voice}", "voice": "captions",
                                             "say": {"Visalia": "/vaɪˈsɛɪljə/"}}))
    here = tmp_path / "v" / "kokoro-torch"
    for name in kokoro_voices.required("kokoro-torch", "ef_dora"):
        (here / name).parent.mkdir(parents=True, exist_ok=True)
        (here / name).write_bytes(b"x")
    with pytest.raises(ScenarioError, match=r"Visalia.*English kokoro-torch voice.*kokoro:"):
        load_scenario(write(tmp_path, audio={"tts": "kokoro-torch:ef_dora", "voice": "captions",
                                             "say": {"Visalia": "/vaɪˈsɛɪljə/"}}))


def test_phoneme_entry_per_language_only_counts_the_resolved_tts(tmp_path):
    path = write(tmp_path, languages=["en-us", "es-us"],
                 audio={"tts": {"en-us": ["tts", "--out", "{out}"], "es-us": ["tts", "--out", "{out}"]},
                        "say": {"Visalia": {"en-us": "Visalia", "es-us": "Visalia"}}})
    load_scenario(path, lang="es-us")


def test_whitespace_in_a_caption_is_collapsed_before_respelling():
    from annai.say import respell
    assert respell(" ".join("San\nJoaquin  Valley".split()), (("San Joaquin", "sahn wah-keen"),)) \
        == "sahn wah-keen Valley"

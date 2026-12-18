import textwrap
from pathlib import Path

import pytest

from annai.models import Locator, ScenarioError, load_scenario, scenario_languages
from annai.cache import clip_dir, manifest_path, output_path
from annai import voices
from annai.settings import effective_settings


def project(tmp_path, scenario_yaml: str, base_yaml: str | None = None):
    """A plain scenario, or with ``base_yaml`` one whose ``base_url`` line becomes
    ``extends: shared/base.yaml`` (that base holding ``base_yaml``)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    scenario_yaml = textwrap.dedent(scenario_yaml)
    if base_yaml is not None:
        (tmp_path / "shared").mkdir(exist_ok=True)
        (tmp_path / "shared" / "base.yaml").write_text(base_yaml)
        scenario_yaml = scenario_yaml.replace("base_url: http://x\n", "extends: shared/base.yaml\n")
    path = tmp_path / "s.yaml"
    path.write_text(scenario_yaml)
    return path


BASE_TWO_LANG = """\
base_url:
  en-us: http://x/en
  es-us: http://x/es
"""

TWO_LANG = """\
base_url: http://x
languages: [en-us, es-us]
title: {en-us: Tour, es-us: Recorrido}
intro: {card: {en-us: Hello, es-us: Hola}}
style:
  caption_font: {en-us: Inter, es-us: Noto Sans}
audio:
  tts: {en-us: [a, "{out}"], es-us: [b, "{out}"]}
scenes:
  overview:
    start: {en-us: /en/, es-us: /es/}
    caption: {en-us: Overview, es-us: Resumen}
    steps:
      - click: {role: button, name: {en-us: Add task, es-us: Agregar tarea}}
        caption: {en-us: Add a task., es-us: Agrega una tarea.}
      - fill: {css: "#t", value: {en-us: Water the plants, es-us: Regar las plantas}}
        hold: {en-us: 2, es-us: 4}
"""

PLAIN = """\
base_url: http://x
scenes:
  overview:
    steps:
      - caption: hi
"""

MISSING_ES = """\
base_url: http://x
languages: [en-us, es-us]
scenes:
  overview:
    steps:
      - caption: {en-us: Hi}
"""

PLAIN_WITH_SET = """\
base_url: http://x
scenes:
  overview:
    steps:
      - caption: {en-us: Hi, es-us: Hola}
"""

TWO_LANG_WITH_FR_STEP = """\
base_url: http://x
languages: [en-us, es-us]
scenes:
  overview:
    steps:
      - {fr-fr: x, en-us: y}
"""

ES_CAPTION_IS_A_LIST = """\
base_url: http://x
languages: [en-us, es-us]
scenes:
  overview:
    steps:
      - caption: {en-us: Hi, es-us: [a, b]}
"""


def test_each_language_resolves_every_field_kind(tmp_path):
    path = project(tmp_path, TWO_LANG, BASE_TWO_LANG)
    en, es = (load_scenario(path, lang=t) for t in ("en-us", "ES-US"))
    assert (en.lang, es.lang) == ("en-US", "es-US")
    assert es.title == "Recorrido" and es.intro.card == "Hola"
    s = es.scenes["overview"]
    assert s.start == "/es/" and s.caption == "Resumen"
    assert s.steps[0].arg == Locator(role="button", name="Agregar tarea")
    assert s.steps[0].caption == "Agrega una tarea."
    assert s.steps[1].arg["value"] == "Regar las plantas" and s.steps[1].hold == 4.0
    assert es.style.caption_font == "Noto Sans"
    assert effective_settings(es).audio.tts == ("b", "{out}")
    assert es.site.base_url == "http://x/es"
    assert en.title == "Tour" and en.site.base_url == "http://x/en"


def test_scenario_languages(tmp_path):
    assert scenario_languages(project(tmp_path, TWO_LANG)) == ["en-US", "es-US"]
    assert scenario_languages(project(tmp_path / "b", PLAIN)) == []


def test_scenario_languages_bad_list(tmp_path):
    with pytest.raises(ScenarioError, match=r"^scenario s\.yaml: languages: "):
        scenario_languages(project(tmp_path, "base_url: http://x\nlanguages: []\nscenes: {a: {steps: []}}\n"))


def test_plain_scenario_unchanged(tmp_path):
    sc = load_scenario(project(tmp_path, PLAIN))
    assert sc.lang is None
    assert clip_dir(sc) == sc.root / ".build" / sc.name / "clips"
    assert output_path(sc) == sc.root / "out" / f"{sc.name}.mp4"
    assert manifest_path(sc) == sc.root / ".build" / sc.name / "manifest.json"


@pytest.mark.parametrize("lang, msg", [
    (None, r"lists languages \(en-us, es-us\): load one of them"),
    ("fr", r"language 'fr' is not listed in languages: \(en-us, es-us\)"),
])
def test_lang_must_be_listed(tmp_path, lang, msg):
    with pytest.raises(ScenarioError, match=msg):
        load_scenario(project(tmp_path, TWO_LANG), lang=lang)


def test_lang_without_languages_list(tmp_path):
    with pytest.raises(ScenarioError, match=r"has no top-level languages: list"):
        load_scenario(project(tmp_path, PLAIN), lang="en-us")


def test_missing_language_is_a_scenario_error_naming_the_file_and_path(tmp_path):
    with pytest.raises(ScenarioError,
                       match=r"^scenario s\.yaml: scenes\.overview\.steps\[0\]\.caption: no value for es-us$"):
        load_scenario(project(tmp_path, MISSING_ES), lang="en-us")


def test_set_without_languages_names_the_rule(tmp_path):
    with pytest.raises(ScenarioError, match=r"per-language text needs a top-level languages: list"):
        load_scenario(project(tmp_path, PLAIN_WITH_SET))


def test_undeclared_tags_in_a_step_are_not_an_unknown_verb(tmp_path):
    with pytest.raises(ScenarioError, match=r"key 'fr-fr' is not one of the languages"):
        load_scenario(project(tmp_path, TWO_LANG_WITH_FR_STEP), lang="en-us")


def test_base_set_errors_are_found_after_the_merge(tmp_path):
    with pytest.raises(ScenarioError,
                       match=r"^scenario s\.yaml \(with bases\): base_url: no value for es-us$"):
        load_scenario(project(tmp_path, TWO_LANG, "base_url: {en-us: http://x}\n"), lang="en-us")


def test_resolved_values_get_the_existing_validation(tmp_path):
    with pytest.raises(ScenarioError,
                       match=r"scene 'overview', step 1: key 'caption': must be a string"):
        load_scenario(project(tmp_path, ES_CAPTION_IS_A_LIST), lang="es-us")


def test_scene_names_that_look_like_tags_are_not_sets(tmp_path):
    # Carry-over from the language-set review: scene names are the only user-chosen mapping
    # keys; a name such as ab-cde must not trip the undeclared-set rule.
    plain = "base_url: http://x\nscenes:\n  ab-cde: {steps: [{caption: hi}]}\n  fg-hij: {steps: [{caption: yo}]}\n"
    assert list(load_scenario(project(tmp_path, plain)).scenes) == ["ab-cde", "fg-hij"]
    declared = plain.replace("base_url: http://x\n", "base_url: http://x\nlanguages: [en-us]\n")
    sc = load_scenario(project(tmp_path / "b", declared), lang="en-us")
    assert list(sc.scenes) == ["ab-cde", "fg-hij"]


EXAMPLE = Path(__file__).parents[1] / "examples" / "demo" / "languages.yaml"


def test_languages_example_loads_each_language(monkeypatch):
    monkeypatch.setattr(voices.shutil, "which", lambda name: f"/usr/bin/{name}")  # piper need not be installed
    monkeypatch.delenv("ANNAI_OFFLINE", raising=False)
    langs = scenario_languages(EXAMPLE)
    assert langs == ["en-US", "es-US"]
    titles = {load_scenario(EXAMPLE, lang=t).title for t in langs}
    assert len(titles) == 2
    es = load_scenario(EXAMPLE, lang="es-US")
    assert es.scenes["add_task"].steps[0].caption == "Añade una tarea desde el tablero."


def test_scenario_text_is_read_as_utf8_whatever_the_locale(tmp_path, monkeypatch):
    import builtins
    import io
    real = io.open

    def cp1252_open(file, mode="r", *args, **kw):  # what a Windows locale would do by default
        args = list(args)
        if "b" not in mode:
            if len(args) >= 2 and args[1] in (None, "locale"):  # pathlib passes encoding positionally
                args[1] = "cp1252"
            elif len(args) < 2 and kw.get("encoding") in (None, "locale"):
                kw["encoding"] = "cp1252"
        return real(file, mode, *args, **kw)

    monkeypatch.setattr(io, "open", cp1252_open)
    monkeypatch.setattr(builtins, "open", cp1252_open)
    path = project(tmp_path, "base_url: http://x\n")
    path.write_bytes("base_url: http://x\ntitle: Recorrido por sincronización\nscenes:\n  a: {steps: [{caption: título ñ}]}\n".encode("utf-8"))
    sc = load_scenario(path)
    assert sc.title == "Recorrido por sincronización"
    assert sc.scenes["a"].steps[0].arg == "título ñ"

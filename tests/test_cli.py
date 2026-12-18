import shutil
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

import annai.cli as cli
from annai.builder import BuildError
from annai.recorder import RecordError

FIXTURES = Path(__file__).parent / "fixtures"
runner = CliRunner()


def scenario(tmp_path):
    root = tmp_path / "proj"
    shutil.copytree(FIXTURES, root)
    return root / "tour.yaml"


def test_unknown_scene_exits_2_and_records_nothing(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: called.append(name))
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path)), "overview", "nosuch"])
    assert result.exit_code == 2
    assert "nosuch" in result.output
    for name in ("_intro", "overview", "calendar", "email", "_outro"):
        assert name in result.output
    assert called == []


def test_record_all_in_order_continues_past_failure(tmp_path, monkeypatch):
    called = []

    def fake(sc, name):
        called.append(name)
        if name == "calendar":
            raise RecordError("calendar", 3, RuntimeError("boom"))

    monkeypatch.setattr(cli, "record_scene", fake)
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path))])
    assert called == ["overview", "calendar"]
    assert result.exit_code == 1
    assert "✓ overview" in result.output
    assert "✗ calendar" in result.output and "step 3" in result.output


def test_record_named_scenes_only(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: called.append(name))
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path)), "email", "_intro"])
    assert result.exit_code == 0
    assert called == []  # cards and stills are rendered at build


def test_record_skips_cards_and_stills(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: called.append(name))
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path))])
    assert result.exit_code == 0
    assert called == ["overview", "calendar"]
    for name in ("_intro", "email", "_outro"):
        assert f"- {name} (rendered at build)" in result.output
    assert "✓ overview" in result.output


def test_status_lists_scenes_from_other_cwd(tmp_path, monkeypatch):
    path = scenario(tmp_path)
    monkeypatch.chdir(tmp_path)
    rel = path.relative_to(tmp_path)
    result = runner.invoke(cli.app, ["status", str(rel)])
    assert result.exit_code == 0
    lines = result.output.strip().splitlines()
    assert [l.split()[0] for l in lines] == ["_intro", "overview", "calendar", "email", "_outro"]
    states = {l.split()[0]: l.split()[1] for l in lines}
    assert states == {"_intro": "rebuild", "overview": "missing", "calendar": "missing",
                      "email": "rebuild", "_outro": "rebuild"}


def test_status_hints(tmp_path, monkeypatch):
    states = {"_intro": "ok", "overview": "missing", "calendar": "stale", "email": "rebuild"}
    monkeypatch.setattr(cli, "status", lambda sc: states)
    result = runner.invoke(cli.app, ["status", str(scenario(tmp_path))])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        "_intro    ok",
        "overview  missing  run annai record",
        "calendar  stale    re-record",
        "email     rebuild  run annai build (no re-record needed)",
    ]


def test_status_caption_edit_end_to_end(tmp_path):
    """Record (faked) and build (faked), then edit only a caption: rebuild, not stale."""
    from annai.cache import (
        clip_path, manifest_entry, record_fingerprint, recorded, timeline_path, write_manifest,
        write_sidecar,
    )
    from annai.models import load_scenario
    from annai.timeline import Timeline, save_timeline

    path = scenario(tmp_path)
    sc = load_scenario(path)
    for name in sc.ordered_scene_names():
        if recorded(sc, name):
            clip_path(sc, name).parent.mkdir(parents=True, exist_ok=True)
            clip_path(sc, name).write_bytes(b"x")
            save_timeline(Timeline(viewport=sc.viewport, start=0.0, end=1.0, steps=[], captions=[],
                                   cursor=[], clicks=[], highlights=[]), timeline_path(sc, name))
            write_sidecar(sc, name, fingerprint=record_fingerprint(sc, name))
    out = sc.root / "out" / f"{sc.name}.mp4"
    out.parent.mkdir()
    out.write_bytes(b"mp4")
    write_manifest(sc, {n: manifest_entry(sc, n) for n in sc.ordered_scene_names()})

    def states():
        result = runner.invoke(cli.app, ["status", str(path)])
        assert result.exit_code == 0
        return {l.split()[0]: l.split()[1] for l in result.output.strip().splitlines()}

    assert set(states().values()) == {"ok"}
    text = path.read_text()
    assert 'caption: "Everything due."' in text
    path.write_text(text.replace('caption: "Everything due."', 'caption: "All of it."'))
    assert states() == {"_intro": "ok", "overview": "rebuild", "calendar": "ok",
                        "email": "ok", "_outro": "ok"}


def test_build_passes_max_size_and_prints_path(tmp_path, monkeypatch):
    seen = {}

    def fake(sc, *, strict, max_size):
        seen.update(strict=strict, max_size=max_size)
        return Path("/x/out/tour.mp4")

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path)), "--max-size", "10M", "--strict"])
    assert result.exit_code == 0
    assert seen == {"strict": True, "max_size": 10485760}
    assert "/x/out/tour.mp4" in result.output


def test_build_prints_every_output_path_mp4_first(tmp_path, monkeypatch):
    sc_path = scenario(tmp_path)
    text = sc_path.read_text() + "output:\n  formats: [gif, webm, mp4]\n"
    sc_path.write_text(text)
    monkeypatch.setattr(cli, "build", lambda sc, **kw: tmp_path / "out" / f"{sc.name}.mp4")
    result = runner.invoke(cli.app, ["build", str(sc_path)])
    assert result.exit_code == 0, result.output
    lines = result.output.split()
    assert [Path(p).suffix for p in lines] == [".mp4", ".webm", ".gif"]


def test_build_default_prints_one_line(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "build", lambda sc, **kw: Path("/x/out/tour.mp4"))
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path))])
    assert result.output.strip().splitlines() == ["/x/out/tour.mp4"]


def test_build_error_exits_1(tmp_path, monkeypatch):
    def fake(sc, **kw):
        raise BuildError("missing scenes: a")

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path))])
    assert result.exit_code == 1
    assert "missing scenes: a" in result.output


def test_build_warning_to_stderr(tmp_path, monkeypatch):
    import warnings

    def fake(sc, **kw):
        warnings.warn("stale scenes: a")
        return Path("/o.mp4")

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path))])
    assert result.exit_code == 0
    assert "warning: stale scenes: a" in result.stderr


def test_build_hides_library_deprecation_and_resource_warnings(tmp_path, monkeypatch):
    import warnings

    def fake(sc, **kw):
        warnings.warn("Setting the shape on a NumPy array has been deprecated", DeprecationWarning)
        warnings.warn("unclosed file <_io.BufferedReader name=6>", ResourceWarning)
        warnings.warn("stale scenes: a")
        return Path("/o.mp4")

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path))])
    assert result.exit_code == 0
    assert "warning: stale scenes: a" in result.stderr
    assert "NumPy" not in result.stderr
    assert "unclosed file" not in result.stderr


def test_bad_max_size_exits_2(tmp_path):
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path)), "--max-size", "lots"])
    assert result.exit_code == 2
    assert "invalid size" in result.output


def test_scenario_error_exits_2_no_traceback(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("scenes: {a: {steps: [{go: /}]}}\n")
    result = runner.invoke(cli.app, ["status", str(bad)])
    assert result.exit_code == 2
    assert "base_url" in result.output
    assert "Traceback" not in result.output


def test_site_key_exits_2_with_hint(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("site: demo\nscenes: {a: {steps: [{go: /}]}}\n")
    result = runner.invoke(cli.app, ["status", str(bad)])
    assert result.exit_code == 2
    assert "site files are gone" in result.output
    assert "Traceback" not in result.output


def test_version():
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip().startswith("annai ")


def test_scenario_error_during_record_is_per_scene(tmp_path, monkeypatch):
    from annai.models import ScenarioError
    called = []

    def fake(sc, name):
        called.append(name)
        if name == "overview":
            raise ScenarioError("hook file x.py not found")

    monkeypatch.setattr(cli, "record_scene", fake)
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path))])
    assert result.exit_code == 1
    assert "✗ overview hook file x.py not found" in result.output
    assert called == ["overview", "calendar"]


def test_unexpected_exception_is_per_scene(tmp_path, monkeypatch):
    called = []

    def fake(sc, name):
        called.append(name)
        if name == "overview":
            raise KeyError("oops")

    monkeypatch.setattr(cli, "record_scene", fake)
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path))])
    assert result.exit_code == 1
    assert "✗ overview KeyError: 'oops'" in result.output
    assert called == ["overview", "calendar"]


def test_failure_lines_go_to_stderr(tmp_path, monkeypatch):
    def fake(sc, name):
        if name == "calendar":
            raise RecordError("calendar", 3, RuntimeError("boom"))

    monkeypatch.setattr(cli, "record_scene", fake)
    result = runner.invoke(cli.app, ["record", str(scenario(tmp_path))])
    assert result.exit_code == 1
    assert "✗ calendar" in result.stderr
    assert "✗ calendar" not in result.stdout
    assert "✓ overview" in result.stdout


def test_build_max_size_inf_exits_2(tmp_path):
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path)), "--max-size", "infM"])
    assert result.exit_code == 2


def test_missing_still_exits_2_naming_key(tmp_path):
    path = scenario(tmp_path)
    (path.parent / "emails" / "reminder.html").unlink()
    result = runner.invoke(cli.app, ["build", str(path)])
    assert result.exit_code == 2
    assert "scene 'email': key 'still': file not found" in result.output
    assert "Traceback" not in result.output


def test_build_shows_only_user_warning_categories(tmp_path, monkeypatch):
    """annai's own build warnings must be UserWarning (or a subclass) to reach the user."""
    import warnings

    class StaleWarning(UserWarning):
        pass

    def fake(sc, **kw):
        warnings.warn("subclass shown", StaleWarning)
        warnings.warn("runtime hidden", RuntimeWarning)
        return Path("/o.mp4")

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(scenario(tmp_path))])
    assert result.exit_code == 0
    assert "warning: subclass shown" in result.stderr
    assert "runtime hidden" not in result.stderr


# ---- languages ----

def two_lang(tmp_path, es_caption="Todo vencido."):
    """The fixture tour with languages: [en-us, es-us] and a per-language first caption."""
    path = scenario(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["languages"] = ["en-us", "es-us"]
    data["scenes"]["overview"]["steps"][0]["caption"] = {
        "en-us": "Everything due.", "es-us": es_caption}
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def bad_es(tmp_path):
    return two_lang(tmp_path, es_caption=["not", "text"])  # es-us caption is a list: fails to load


def test_set_error_is_about_the_set_not_a_language(tmp_path):
    path = two_lang(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["scenes"]["overview"]["steps"][0]["caption"] = {"en-us": "Hi"}  # es-us missing
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    result = runner.invoke(cli.app, ["status", str(path)])
    assert result.exit_code == 2
    assert result.output.strip() == (
        f"scenario {path.name} (with bases): scenes.overview.steps[0].caption: no value for es-us")


def test_validation_error_names_its_language_once(tmp_path):
    result = runner.invoke(cli.app, ["status", str(bad_es(tmp_path))])
    assert result.exit_code == 2
    assert result.output.count("scenario") == 1
    assert "(es-us): scene 'overview', step 1: key 'caption': must be a string" in result.output


def test_full_path_error_gets_the_tag_after_the_path():
    path = Path("/x/s.yaml")
    assert cli._name_language("scenario /x/s.yaml: 'style' must be a mapping", path, "es-US") == \
        "scenario /x/s.yaml (es-us): 'style' must be a mapping"
    assert cli._name_language("scenario s.yaml: a: no value for es-us", path, "es-US") == \
        "scenario s.yaml: a: no value for es-us"
    assert cli._name_language("boom", path, None) == "boom"


def test_with_bases_errors_get_the_tag_once():
    path = Path("/x/s.yaml")
    assert cli._name_language("scenario /x/s.yaml (with bases): 'style' must be a mapping",
                              path, "es-US") == \
        "scenario /x/s.yaml (with bases) (es-us): 'style' must be a mapping"
    assert cli._name_language("scenario s.yaml (with bases): a: no value for es-us", path,
                              "es-US") == "scenario s.yaml (with bases): a: no value for es-us"


def test_record_runs_every_language_in_listed_order(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: called.append((sc.lang, name)))
    result = runner.invoke(cli.app, ["record", str(two_lang(tmp_path))])
    assert result.exit_code == 0
    assert called == [("en-US", "overview"), ("en-US", "calendar"),
                      ("es-US", "overview"), ("es-US", "calendar")]
    assert result.output.startswith("en-us\n  - _intro (rendered at build)\n")
    assert "  ✓ overview" in result.output and "\n\nes-us\n" in result.output


def test_lang_limits_and_dedupes(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: called.append(sc.lang))
    result = runner.invoke(cli.app, ["record", str(two_lang(tmp_path)),
                                     "--lang", "ES-us", "--lang", "es-US"])
    assert result.exit_code == 0 and set(called) == {"es-US"} and len(called) == 2


def test_unknown_lang_exits_2_naming_the_listed_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: pytest.fail("recorded"))
    result = runner.invoke(cli.app, ["record", str(two_lang(tmp_path)), "--lang", "fr"])
    assert result.exit_code == 2
    assert "--lang fr: not one of the scenario's languages (en-us, es-us)" in result.output


def test_malformed_lang_exits_2(tmp_path):
    result = runner.invoke(cli.app, ["status", str(two_lang(tmp_path)), "--lang", "en_US"])
    assert result.exit_code == 2
    assert "--lang en_US: not one of the scenario's languages (en-us, es-us)" in result.output


def test_lang_without_languages_exits_2(tmp_path):
    result = runner.invoke(cli.app, ["status", str(scenario(tmp_path)), "--lang", "en-us"])
    assert result.exit_code == 2 and "needs a top-level languages: list" in result.output


def test_scenario_error_in_a_later_language_records_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: pytest.fail("recorded"))
    result = runner.invoke(cli.app, ["record", str(bad_es(tmp_path))])
    assert result.exit_code == 2
    assert "(es-us): scene 'overview', step 1: key 'caption': must be a string" in result.output


def test_scenario_error_in_a_later_language_builds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "build", lambda sc, **kw: pytest.fail("built"))
    result = runner.invoke(cli.app, ["build", str(bad_es(tmp_path))])
    assert result.exit_code == 2
    assert "(es-us): scene 'overview', step 1: key 'caption': must be a string" in result.output


def test_record_failure_stops_after_that_language(tmp_path, monkeypatch):
    called = []

    def fake(sc, name):
        called.append((sc.lang, name))
        if sc.lang == "en-US" and name == "overview":
            raise RecordError("overview", 1, RuntimeError("boom"))

    monkeypatch.setattr(cli, "record_scene", fake)
    result = runner.invoke(cli.app, ["record", str(two_lang(tmp_path))])
    assert result.exit_code == 1 and called == [("en-US", "overview"), ("en-US", "calendar")]


def test_requested_scene_missing_from_one_language_exits_2(tmp_path, monkeypatch):
    path = two_lang(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["intro"] = {"en-us": {"card": "Hello"}, "es-us": None}  # _intro in en-us only
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    monkeypatch.setattr(cli, "record_scene", lambda sc, name: pytest.fail("recorded"))
    result = runner.invoke(cli.app, ["record", str(path), "overview", "_intro"])
    assert result.exit_code == 2
    assert "es-us" in result.output and "_intro" in result.output


def test_build_each_language_and_stop_on_failure(tmp_path, monkeypatch):
    built = []

    def fake(sc, **kw):
        built.append(sc.lang)
        if sc.lang == "es-US":
            raise BuildError("nope")
        return tmp_path / "out" / "tour.en-us.mp4"

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(two_lang(tmp_path))])
    assert built == ["en-US", "es-US"] and result.exit_code == 1
    assert "tour.en-us.mp4" in result.output and "es-us: nope" in result.output


def test_build_warning_names_the_language(tmp_path, monkeypatch):
    import warnings

    def fake(sc, **kw):
        warnings.warn("stale scenes: a")
        return Path("/o.mp4")

    monkeypatch.setattr(cli, "build", fake)
    result = runner.invoke(cli.app, ["build", str(two_lang(tmp_path)), "--lang", "es-us"])
    assert result.exit_code == 0
    assert "warning: es-us: stale scenes: a" in result.stderr


PLAIN = ["_intro    rebuild  run annai build (no re-record needed)",
         "overview  missing  run annai record",
         "calendar  missing  run annai record",
         "email     rebuild  run annai build (no re-record needed)",
         "_outro    rebuild  run annai build (no re-record needed)"]


def test_status_one_block_per_language(tmp_path):
    result = runner.invoke(cli.app, ["status", str(two_lang(tmp_path))])
    assert result.exit_code == 0
    assert result.output.splitlines() == (
        ["en-us"] + ["  " + l for l in PLAIN] + [""] + ["es-us"] + ["  " + l for l in PLAIN])


def test_plain_status_output_unchanged(tmp_path):
    result = runner.invoke(cli.app, ["status", str(scenario(tmp_path))])
    assert result.exit_code == 0
    assert result.output.splitlines() == PLAIN


def test_with_bases_value_error_names_its_language_once(tmp_path):
    path = two_lang(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["timing"] = {"fade": {"en-us": 0.5, "es-us": "zz"}}
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    result = runner.invoke(cli.app, ["status", str(path)])
    assert result.exit_code == 2
    assert result.output.count("scenario") == 1 and result.output.count("es-us") == 1
    assert f"{path.name} (with bases) (es-us): timing: key 'fade': " in result.output


def test_status_reports_a_failed_migration_cleanly(tmp_path, monkeypatch):
    from annai import cli
    from annai.cache import MigrationError

    def boom(sc):
        raise MigrationError("cannot move clips/t to .build/t: nope; move it by hand")
    monkeypatch.setattr(cli, "status", boom)
    path = tmp_path / "t.yaml"
    path.write_text("base_url: http://x\nscenes:\n  a:\n    steps: [{go: /a}]\n")
    result = CliRunner().invoke(cli.app, ["status", str(path)])
    assert result.exit_code == 1 and "cannot move clips/t" in result.output
    assert "Traceback" not in result.output

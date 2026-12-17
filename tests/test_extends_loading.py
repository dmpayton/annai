"""Loading scenarios that inherit from base files through ``extends``."""

import os
import re
from pathlib import Path

import pytest
import yaml

from annai.cache import compose_fingerprint, record_fingerprint
from annai.models import ScenarioError, effective_style, load_scenario, scenario_languages
from annai.settings import effective_settings

SCENES = {"a": {"steps": [{"go": "/"}]}}
SITE_HINT = ("key 'site': site files are gone: move sites/demo.yaml into a base file and add "
             "\"extends: <base>.yaml\" (see README \"Sharing settings\")")


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def touch(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")


def test_base_supplies_site_keys(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "auth": {"hook": "hook.py"},
                                  "browser": {"executable": "./chrome"}, "blur": [".k"],
                                  "style": {"accent": "#111111"}})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.site.base_url == "http://x"
    assert sc.site.auth_hook == (tmp_path / "hook.py").resolve()
    assert sc.site.browser_executable == (tmp_path / "chrome").resolve()
    assert sc.site.blur == [".k"]
    assert sc.blur == []
    assert effective_style(sc).accent == "#111111"


def test_keys_may_live_in_the_scenario(tmp_path):
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "auth": {"hook": "hook.py"},
                                      "browser": {"executable": "./chrome"}, "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.site.base_url == "http://x"
    assert sc.site.auth_hook == (tmp_path / "hook.py").resolve()
    assert sc.site.browser_executable == (tmp_path / "chrome").resolve()


def test_extends_list_later_wins_file_wins_over_all(tmp_path):
    write(tmp_path, "a.yaml", {"base_url": "http://a", "title": "A",
                               "style": {"accent": "#aaaaaa"}})
    write(tmp_path, "b.yaml", {"title": "B"})
    path = write(tmp_path, "t.yaml", {"extends": ["a.yaml", "b.yaml"],
                                      "style": {"accent": "#cccccc"}, "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.title == "B"
    assert sc.site.base_url == "http://a"
    assert effective_style(sc).accent == "#cccccc"


def test_base_extends_base_paths_relative_to_each_file(tmp_path):
    write(tmp_path, "core.yaml", {"base_url": "http://x"})
    shared = tmp_path / "shared"
    touch(shared, "logo.svg", "bed.wav", "hook.py", "setup.py", "run.py", "page.html")
    (shared / "card.html").write_text("<h1>{{title}}</h1>")
    write(tmp_path, "shared/base.yaml", {
        "extends": "../core.yaml",
        "style": {"logo": "logo.svg", "card_template": "card.html"},
        "audio": {"music": "bed.wav"},
        "auth": {"hook": "hook.py"},
        "scenes": {"s": {"setup": "setup.py", "steps": [{"run": "run.py"}]},
                   "t": {"still": "page.html"}},
    })
    path = write(tmp_path, "t.yaml", {"extends": "shared/base.yaml"})
    sc = load_scenario(path)
    at = lambda name: (shared / name).resolve()  # noqa: E731
    style = effective_style(sc)
    assert style.logo == at("logo.svg")
    assert style.card_template == at("card.html")
    assert effective_settings(sc).audio.music == at("bed.wav")
    assert sc.site.auth_hook == at("hook.py")
    assert sc.scenes["s"].setup == at("setup.py")
    assert sc.scenes["s"].steps[0].arg == at("run.py")
    assert sc.scenes["t"].still == at("page.html")


def test_paths_in_a_base_with_languages_resolve_against_the_base(tmp_path):
    shared = tmp_path / "shared"
    touch(shared, "en.wav", "es.wav", "logo.svg")
    write(tmp_path, "shared/base.yaml", {
        "base_url": "http://x",
        "languages": ["en-us", "es-us"],
        "style": {"logo": "logo.svg"},
        "audio": {"music": {"en-us": "en.wav", "es-us": "es.wav"}},
    })
    path = write(tmp_path, "t.yaml", {"extends": "shared/base.yaml", "scenes": SCENES})
    for lang, music in (("en-us", "en.wav"), ("es-us", "es.wav")):
        sc = load_scenario(path, lang=lang)
        assert effective_settings(sc).audio.music == (shared / music).resolve()
        assert effective_style(sc).logo == (shared / "logo.svg").resolve()


def test_scenes_merge_by_name(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "scenes": {
        "a": {"steps": [{"go": "/a"}]}, "b": {"steps": [{"go": "/b"}]}}})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": {
        "c": {"steps": [{"go": "/c"}]}, "a": {"steps": [{"go": "/new"}]}}})
    sc = load_scenario(path)
    assert list(sc.scenes) == ["a", "b", "c"]
    assert sc.scenes["a"].steps[0].arg == "/new"


def test_scenario_blur_adds_to_base_blur(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "blur": [".api-key"]})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "blur": [".secret"],
                                      "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.site.blur == [".api-key"]
    assert sc.blur == [".secret"]


def test_blur_accumulates_along_a_chain(tmp_path):
    write(tmp_path, "core.yaml", {"base_url": "http://x", "blur": [".token"]})
    write(tmp_path, "shared/base.yaml", {"extends": "../core.yaml", "blur": [".api-key"]})
    path = write(tmp_path, "t.yaml", {"extends": "shared/base.yaml", "blur": [".secret"],
                                      "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.site.blur == [".token", ".api-key"]
    assert sc.blur == [".secret"]


def test_blur_duplicates_are_removed(tmp_path):
    write(tmp_path, "a.yaml", {"base_url": "http://x", "blur": [".api-key", ".k"]})
    write(tmp_path, "b.yaml", {"blur": [".k", ".api-key"]})
    path = write(tmp_path, "t.yaml", {"extends": ["a.yaml", "b.yaml"],
                                      "blur": [".api-key", ".secret", ".secret"], "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.site.blur == [".api-key", ".k"]
    assert sc.blur == [".secret"]


def test_empty_blur_keeps_base_blur(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "blur": [".api-key"]})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "blur": [], "scenes": SCENES})
    sc = load_scenario(path)
    assert (sc.site.blur, sc.blur) == ([".api-key"], [])


def test_per_language_blur_adds_to_base_blur(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "languages": ["en-us", "es-us"],
                                  "blur": [".api-key"]})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": SCENES,
                                      "blur": {"en-us": [".en"], "es-us": [".es"]}})
    sc = load_scenario(path, lang="es-us")
    assert (sc.site.blur, sc.blur) == ([".api-key"], [".es"])


def test_null_in_scenario_keeps_base_value(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "timing": {"fade": 0.6}})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "timing": {"fade": None},
                                      "scenes": SCENES})
    assert effective_settings(load_scenario(path)).timing.fade == 0.6


def test_languages_declared_in_base(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "languages": ["en-us", "es-us"],
                                  "title": {"en-us": "Tour", "es-us": "Recorrido"}})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "title": {"es-us": "Gira"},
                                      "scenes": SCENES})
    assert scenario_languages(path) == ["en-US", "es-US"]
    assert load_scenario(path, lang="es-us").title == "Gira"
    assert load_scenario(path, lang="en-us").title == "Tour"


def test_base_url_required_after_merge(tmp_path):
    write(tmp_path, "base.yaml", {"title": "T"})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": SCENES})
    with pytest.raises(ScenarioError, match="missing key 'base_url'"):
        load_scenario(path)


def test_base_file_without_scenes_fails_with_missing_scenes(tmp_path):
    path = write(tmp_path, "base.yaml", {"base_url": "http://x"})
    with pytest.raises(ScenarioError, match="missing key 'scenes'"):
        load_scenario(path)


def test_scenes_checked_before_base_url(tmp_path):
    path = write(tmp_path, "base.yaml", {"title": "T"})
    with pytest.raises(ScenarioError, match="missing key 'scenes'"):
        load_scenario(path)


def test_site_key_gives_migration_hint(tmp_path):
    path = write(tmp_path, "t.yaml", {"site": "demo", "scenes": SCENES})
    with pytest.raises(ScenarioError) as exc:
        load_scenario(path)
    assert str(exc.value) == SITE_HINT

    write(tmp_path, "base.yaml", {"site": "demo"})
    path = write(tmp_path, "u.yaml", {"extends": "base.yaml", "base_url": "http://x",
                                      "scenes": SCENES})
    with pytest.raises(ScenarioError) as exc:
        load_scenario(path)
    assert str(exc.value).startswith("base file ")
    assert "key 'site': site files are gone" in str(exc.value)


def test_site_key_that_is_not_a_name_keeps_placeholder(tmp_path):
    path = write(tmp_path, "t.yaml", {"site": 3, "scenes": SCENES})
    with pytest.raises(ScenarioError, match=re.escape("move sites/<name>.yaml")):
        load_scenario(path)


def test_unknown_key_in_base_names_the_base(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "x", "colour": "red"})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": SCENES})
    with pytest.raises(ScenarioError, match=r"base file .*base.yaml: unknown key 'colour'"):
        load_scenario(path)


@pytest.mark.parametrize("value", [3, ["a.yaml", 3]])
def test_extends_wrong_type(tmp_path, value):
    write(tmp_path, "a.yaml", {"base_url": "http://x"})
    path = write(tmp_path, "t.yaml", {"extends": value, "scenes": SCENES})
    with pytest.raises(ScenarioError, match="key 'extends': must be a path or a list of paths"):
        load_scenario(path)


def test_missing_base_file(tmp_path):
    path = write(tmp_path, "t.yaml", {"extends": "nope.yaml", "base_url": "http://x",
                                      "scenes": SCENES})
    with pytest.raises(ScenarioError, match=r"cannot read base file .*nope.yaml"):
        load_scenario(path)


def test_cycle_names_the_files(tmp_path):
    write(tmp_path, "a.yaml", {"extends": "b.yaml"})
    write(tmp_path, "b.yaml", {"extends": "a.yaml"})
    path = write(tmp_path, "t.yaml", {"extends": "a.yaml", "base_url": "http://x",
                                      "scenes": SCENES})
    with pytest.raises(ScenarioError, match=re.escape("a.yaml -> b.yaml -> a.yaml")):
        load_scenario(path)


def test_base_that_extends_the_scenario_is_a_cycle(tmp_path):
    write(tmp_path, "base.yaml", {"extends": "tour.yaml"})
    path = write(tmp_path, "tour.yaml", {"extends": "base.yaml", "base_url": "http://x",
                                         "scenes": SCENES})
    with pytest.raises(ScenarioError,
                       match=re.escape("extends: cycle: tour.yaml -> base.yaml -> tour.yaml")):
        load_scenario(path)


def test_diamond_is_not_a_cycle(tmp_path):
    write(tmp_path, "core.yaml", {"base_url": "http://x"})
    write(tmp_path, "left.yaml", {"extends": "core.yaml", "title": "L"})
    write(tmp_path, "right.yaml", {"extends": "core.yaml"})
    path = write(tmp_path, "t.yaml", {"extends": ["left.yaml", "right.yaml"], "scenes": SCENES})
    sc = load_scenario(path)
    assert sc.site.base_url == "http://x"
    assert sc.title == "L"


def test_extends_outside_project_is_refused(tmp_path):
    proj = tmp_path / "proj"
    write(tmp_path, "out.yaml", {"base_url": "http://x"})
    path = write(proj, "t.yaml", {"extends": "../out.yaml", "scenes": SCENES})
    with pytest.raises(ScenarioError, match="outside the project folder"):
        load_scenario(path)

    os.symlink(tmp_path / "out.yaml", proj / "link.yaml")
    path = write(proj, "u.yaml", {"extends": "link.yaml", "scenes": SCENES})
    with pytest.raises(ScenarioError, match="outside the project folder"):
        load_scenario(path)


def test_extends_dotdot_inside_project_is_allowed(tmp_path):
    proj = tmp_path / "proj"
    write(proj, "core.yaml", {"base_url": "http://x"})
    write(proj, "shared/base.yaml", {"extends": "../core.yaml"})
    path = write(proj, "t.yaml", {"extends": "shared/base.yaml", "scenes": SCENES})
    assert load_scenario(path).site.base_url == "http://x"


def test_symlinked_base_resolves_paths_against_its_target(tmp_path):
    real = tmp_path / "real"
    touch(real, "logo.svg")
    write(real, "base.yaml", {"base_url": "http://x", "style": {"logo": "logo.svg"}})
    os.symlink(real / "base.yaml", tmp_path / "link.yaml")
    path = write(tmp_path, "t.yaml", {"extends": "link.yaml", "scenes": SCENES})
    assert effective_style(load_scenario(path)).logo == (real / "logo.svg").resolve()


SHARED_KEYS = {"base_url": "http://x", "auth": {"hook": "hook.py"},
               "timing": {"glide_speed": 1200}, "style": {"accent": "#123456"}}
FP_SCENES = {"a": {"steps": [{"go": "/"}, {"click": ".b", "caption": "Hi"}]},
             "e": {"still": "page.html", "caption": "Mail"}}


def test_fingerprints_same_whether_key_in_base_or_scenario(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        touch(root, "hook.py", "page.html")
    write(a, "base.yaml", SHARED_KEYS)
    path_a = write(a, "t.yaml", {"extends": "base.yaml", "scenes": FP_SCENES})
    path_b = write(b, "t.yaml", {**SHARED_KEYS, "scenes": FP_SCENES})
    sa, sb = load_scenario(path_a), load_scenario(path_b)
    for scene in sa.ordered_scene_names():
        assert record_fingerprint(sa, scene) == record_fingerprint(sb, scene)
        assert compose_fingerprint(sa, scene) == compose_fingerprint(sb, scene)


def test_per_language_null_survives_the_merge(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "languages": ["en-us", "es-us"]})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": SCENES,
                                      "intro": {"en-us": {"card": "Hi"}, "es-us": None}})
    assert load_scenario(path, lang="en-us").intro.card == "Hi"
    assert load_scenario(path, lang="es-us").intro is None


def test_bad_blur_in_a_base_set_is_an_error_not_replaced(tmp_path):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "languages": ["en-us", "es-us"],
                                  "blur": {"en-us": ".api-key", "es-us": [".api-key"]}})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "blur": [".secret"],
                                      "scenes": SCENES})
    with pytest.raises(ScenarioError,
                       match=r"^base file .*base\.yaml: key 'blur': must be a list of selectors$"):
        load_scenario(path, lang="en-us")


@pytest.mark.parametrize("blur", [".secret", [".a", 3], {"en-us": [None]}, 5])
def test_bad_blur_in_the_scenario_names_it(tmp_path, blur):
    write(tmp_path, "base.yaml", {"base_url": "http://x", "blur": [".api-key"]})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "blur": blur, "scenes": SCENES})
    with pytest.raises(ScenarioError,
                       match=r"^scenario .*t\.yaml: key 'blur': must be a list of selectors$"):
        load_scenario(path)


@pytest.mark.parametrize("bad, said", [
    ({"timing": {"fade": "zz"}}, "timing: key 'fade': "),
    ({"intro": {"card": "Hi", "hold": "q"}}, "intro: key 'hold': "),
    ({"scenes": {"b": {"steps": [{"clik": ".x"}]}}}, "scene 'b', step 1: unknown verb 'clik'"),
    ({"viewport": "7x7"}, "viewport: width and height must be"),
    ({"style": {"accent": "url(x)"}}, "style: key 'accent': invalid colour"),
])
def test_value_errors_from_a_base_say_with_bases(tmp_path, bad, said):
    write(tmp_path, "base.yaml", {"base_url": "http://x", **bad})
    path = write(tmp_path, "t.yaml", {"extends": "base.yaml", "scenes": SCENES})
    with pytest.raises(ScenarioError,
                       match=rf"^scenario .*t\.yaml \(with bases\): {re.escape(said)}"):
        load_scenario(path)


def test_empty_bases_still_say_with_bases(tmp_path):
    (tmp_path / "empty.yaml").write_text("{}\n")
    path = write(tmp_path, "t.yaml", {"extends": "empty.yaml", "base_url": "http://x",
                                      "timing": {"fade": "zz"}, "scenes": SCENES})
    with pytest.raises(ScenarioError, match=r"^scenario .*t\.yaml \(with bases\): timing: "):
        load_scenario(path)


def test_value_errors_in_a_plain_scenario_name_the_file(tmp_path):
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "timing": {"fade": "zz"},
                                      "scenes": SCENES})
    with pytest.raises(ScenarioError, match=r"^scenario .*t\.yaml: timing: key 'fade': "):
        load_scenario(path)


def test_missing_bare_executable_still_loads(tmp_path):
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "scenes": SCENES,
                                      "browser": {"executable": "no-such-chrome-xyz"}})
    assert load_scenario(path).site.browser_executable == Path("no-such-chrome-xyz")


def test_bare_executable_searches_path_at_launch(tmp_path, monkeypatch):
    import annai.browser as browser
    monkeypatch.delenv("ANNAI_CHROMIUM", raising=False)
    monkeypatch.setattr(browser.shutil, "which", lambda name: f"/opt/bin/{name}")
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "scenes": SCENES,
                                      "browser": {"executable": "chromium"}})
    assert browser.executable(load_scenario(path).site) == "/opt/bin/chromium"


def test_bare_executable_not_on_path_errors_at_launch(tmp_path, monkeypatch):
    import annai.browser as browser
    monkeypatch.setattr(browser.shutil, "which", lambda name: None)
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "scenes": SCENES,
                                      "browser": {"executable": "nochrome"}})
    with pytest.raises(ScenarioError, match=r"t\.yaml: key 'browser.executable': 'nochrome'.*PATH"):
        browser.executable(load_scenario(path).site, path)


@pytest.mark.parametrize("value", ["", ".", ".."])
def test_empty_executable_is_rejected(tmp_path, value):
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "scenes": SCENES,
                                      "browser": {"executable": value}})
    with pytest.raises(ScenarioError, match="browser.executable.*program name"):
        load_scenario(path)


def test_executable_with_separator_is_a_path(tmp_path):
    path = write(tmp_path, "t.yaml", {"base_url": "http://x", "scenes": SCENES,
                                      "browser": {"executable": "bin/chrome"}})
    assert load_scenario(path).site.browser_executable == (tmp_path / "bin" / "chrome").resolve()

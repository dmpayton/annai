"""The documentation site: its examples load, match the repository, and it builds with --strict.

Every ```yaml block in docs/ (outside the internal specs/ and plans/) must be a scenario
(has ``scenes``) or a site file (has ``base_url``), or be marked as a fragment with
``<!-- fragment -->`` on the line just before it. Full blocks are loaded as they are;
fragments are wrapped into a minimal scenario first. Both go through annai's loader, so
an unknown or misspelt key fails here.
"""

import importlib.util
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from annai.models import is_safe_color, load_scenario, load_site

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
INTERNAL = ("specs", "plans")
FRAGMENT = "<!-- fragment -->"
FENCE = re.compile(r"^(?P<indent>[ \t]*)```(?P<lang>[\w-]*)[^\n]*$")
# Scenario keys a fragment may show at top level; a bare `steps:` list goes into a scene.
SCENARIO_LEVEL = ("title", "site", "viewport", "intro", "outro", "scenes", "blur", "style")


def _doc_pages() -> list[Path]:
    return sorted(p for p in DOCS.rglob("*.md")
                  if p.relative_to(DOCS).parts[0] not in INTERNAL)


def _blocks(path: Path, language: str):
    """Yield (line number, text, is_fragment) for each fenced block of ``language``."""
    lines = path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        indent, lang, start = m["indent"], m["lang"], i
        body = []
        i += 1
        while i < len(lines) and lines[i].strip() != "```":
            body.append(lines[i])
            i += 1
        i += 1
        if lang != language:
            continue
        before = start - 1
        while before >= 0 and not lines[before].strip():
            before -= 1
        fragment = before >= 0 and lines[before].strip() == FRAGMENT
        text = textwrap.dedent("\n".join(body)) if indent else "\n".join(body)
        yield start + 1, text, fragment


def _collect(language: str, fragments: bool | None):
    return [(p, line, text) for p in _doc_pages()
            for line, text, fragment in _blocks(p, language)
            if fragments is None or fragment == fragments]


def _ids(blocks):
    return [f"{p.relative_to(DOCS)}:{line}" for p, line, _ in blocks]


BLOCKS = _collect("yaml", fragments=False)
FRAGMENTS = _collect("yaml", fragments=True)
PYTHON = _collect("python", fragments=None)


def _touch(path: Path, content: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(content)


def _stub_style_files(style, base: Path) -> None:
    if not isinstance(style, dict):
        return
    if isinstance(style.get("logo"), str):
        _touch(base / style["logo"])
    if isinstance(style.get("card_template"), str):
        _touch(base / style["card_template"], "<html>{{title}}</html>")


def _stub_referenced_files(data: dict, root: Path) -> None:
    """Create placeholder files for every path a scenario checks at load."""
    _stub_style_files(data.get("style"), root)
    for key in ("intro", "outro"):
        card = data.get(key)
        if not isinstance(card, dict):
            continue
        for path_key in ("logo", "html"):
            if isinstance(card.get(path_key), str):
                _touch(root / card[path_key])
        bg = card.get("background")
        if isinstance(bg, str) and not is_safe_color(bg):
            _touch(root / bg.strip())
    for scene in (data.get("scenes") or {}).values():
        if isinstance(scene, dict) and isinstance(scene.get("still"), str):
            _touch(root / scene["still"])


def _load_scenario_text(text: str, data: dict, root: Path) -> None:
    _touch(root / "sites" / f"{data.get('site')}.yaml", "base_url: http://localhost:8000\n")
    _stub_referenced_files(data, root)
    scenario = root / "scenario.yaml"
    scenario.write_text(text)
    load_scenario(scenario)


def _load_site_text(text: str, data: dict, root: Path) -> None:
    site = root / "sites" / "site.yaml"
    site.parent.mkdir(parents=True, exist_ok=True)
    _stub_style_files(data.get("style"), site.parent)
    site.write_text(text)
    load_site(site)


@pytest.mark.parametrize("page,line,text", BLOCKS, ids=_ids(BLOCKS))
def test_yaml_block_loads(page, line, text, tmp_path):
    data = yaml.safe_load(text)
    assert isinstance(data, dict), (
        f"{page}:{line}: not a scenario or site file; mark it with {FRAGMENT}")
    if "scenes" in data:
        _load_scenario_text(text, data, tmp_path)
    elif "base_url" in data:
        _load_site_text(text, data, tmp_path)
    else:
        pytest.fail(f"{page}:{line}: not a scenario or site file; mark it with {FRAGMENT}")


def _wrap_fragment(data: dict) -> dict:
    """A minimal scenario around a fragment: its keys stay top-level, ``steps`` go in a scene."""
    wrapped: dict = {"site": "demo"}
    for key, value in data.items():
        if key == "steps":
            wrapped["scenes"] = {"s": {"start": "/", "steps": value}}
        elif key in SCENARIO_LEVEL:
            wrapped[key] = value
        else:
            pytest.fail(f"fragment key {key!r} is not a scenario key (or 'steps')")
    wrapped.setdefault("scenes", {"s": {"start": "/", "steps": [{"hold": 1}]}})
    return wrapped


@pytest.mark.parametrize("page,line,text", FRAGMENTS, ids=_ids(FRAGMENTS))
def test_yaml_fragment_loads(page, line, text, tmp_path):
    """Fragments are wrapped into a scenario and loaded, so their keys are checked too."""
    data = yaml.safe_load(text)
    assert isinstance(data, dict), f"{page}:{line}: fragment is not a mapping"
    if "base_url" in data:
        _load_site_text(text, data, tmp_path)
        return
    wrapped = _wrap_fragment(data)
    _load_scenario_text(yaml.safe_dump(wrapped, sort_keys=False), wrapped, tmp_path)


@pytest.mark.parametrize("page,line,text", PYTHON, ids=_ids(PYTHON))
def test_python_block_compiles(page, line, text):
    compile(text, f"{page}:{line}", "exec")


# Blocks that start with a "# examples/..." comment show a file from the repository.
SHOWN = [(p, line, text) for p, line, text in
         _collect("yaml", fragments=None) + PYTHON
         if text.startswith("# examples/")]


@pytest.mark.parametrize("page,line,text", SHOWN, ids=_ids(SHOWN))
def test_shown_example_matches_repository(page, line, text):
    first, _, rest = text.partition("\n")
    source = ROOT / first.removeprefix("# ").strip()
    assert source.is_file(), f"{page}:{line}: {source} does not exist"
    actual = source.read_text(encoding="utf-8").rstrip("\n")
    if source.parent.name == "sites":  # the docs leave out a site file's header comments
        actual = actual[actual.index("base_url"):]
    assert rest.rstrip("\n") == actual, f"{page}:{line} differs from {source}"


def test_docs_have_examples():
    assert len(BLOCKS) >= 10
    assert len(FRAGMENTS) >= 10
    assert {p.name for p, _, _ in SHOWN} >= {"task-board.md", "cards.md", "blur.md", "follow.md"}


@pytest.mark.skipif(importlib.util.find_spec("mkdocs") is None,
                    reason="mkdocs not installed (uv run --group docs ...)")
def test_mkdocs_build_strict(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "--site-dir", str(tmp_path / "site")],
        cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "site" / "index.html").is_file()
    assert not (tmp_path / "site" / "specs").exists()
    assert not (tmp_path / "site" / "plans").exists()

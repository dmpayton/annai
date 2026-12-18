"""The documentation site: its examples load, match the repository, and it builds with --strict.

Every ```yaml block in docs/ (outside the internal specs/ and plans/) must be a scenario
(has ``scenes``) or a base file (has ``base_url``), or be marked as a fragment with
``<!-- fragment -->`` on the line just before it. Full blocks are loaded as they are;
fragments are wrapped into a minimal scenario first. Both go through annai's loader, so
an unknown or misspelt key fails here. Files a block refers to are created empty as the
loader asks for them; a block that shows a file of the repository (first line
``# examples/...``) is loaded from that file instead.

A block that needs something this machine may not have (a text-to-speech engine and its
voice) is marked ``<!-- unchecked -->`` and only has to be valid YAML; there are only a few.
"""

import importlib.util
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from annai.models import ScenarioError, load_scenario, scenario_languages

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
INTERNAL = ("specs", "plans")
FRAGMENT = "<!-- fragment -->"
UNCHECKED = "<!-- unchecked -->"
FENCE = re.compile(r"^(?P<indent>[ \t]*)```(?P<lang>[\w-]*)[^\n]*$")
# Scenario keys a fragment may show at top level; a bare `steps:` list goes into a scene.
SCENARIO_LEVEL = ("title", "extends", "base_url", "viewport", "intro", "outro", "scenes", "blur",
                  "style", "timing", "output", "audio", "languages", "device", "devices", "auth",
                  "browser")


def _doc_pages() -> list[Path]:
    return sorted(p for p in DOCS.rglob("*.md")
                  if p.relative_to(DOCS).parts[0] not in INTERNAL)


def _blocks(path: Path, language: str):
    """Yield (line number, text, marker) for each fenced block of ``language``; the marker is
    ``fragment``, ``unchecked`` or ``""`` (taken from the line just before the fence)."""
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
        prev = lines[before].strip() if before >= 0 else ""
        marker = {FRAGMENT: "fragment", UNCHECKED: "unchecked"}.get(prev, "")
        text = textwrap.dedent("\n".join(body)) if indent else "\n".join(body)
        yield start + 1, text, marker


def _collect(language: str, kind: str | None):
    """Blocks of ``language`` whose marker is ``kind`` (``None``: every block)."""
    return [(p, line, text) for p in _doc_pages()
            for line, text, marker in _blocks(p, language)
            if kind is None or marker == kind]


def _ids(blocks):
    return [f"{p.relative_to(DOCS)}:{line}" for p, line, _ in blocks]


BLOCKS = _collect("yaml", "")
FRAGMENTS = _collect("yaml", "fragment")
UNCHECKED_BLOCKS = _collect("yaml", "unchecked")
PYTHON = _collect("python", None)

MISSING = re.compile(r"(?:file not found: |hook file |cannot read base file )(/[^\n]*?)(?: not found|: No such file.*)?$")


def _load_creating_files(scenario: Path) -> None:
    """Load a scenario, creating each file the loader says is missing (empty, or a minimal
    template) until it loads or fails for another reason."""
    for _ in range(60):
        try:
            for lang in scenario_languages(scenario) or [None]:  # every language must load
                if lang is None:
                    load_scenario(scenario)
                else:
                    load_scenario(scenario, lang=lang)
            return
        except ScenarioError as exc:
            found = MISSING.search(str(exc).splitlines()[0])
            if not found:
                raise
            path = Path(found.group(1).strip())
            if path.exists():
                raise
            path.parent.mkdir(parents=True, exist_ok=True)
            content = "base_url: http://localhost:8000\n" if path.name == "base.yaml" else ""
            if path.name.endswith((".html", ".htm")):
                content = "<html>{{text}}</html>" if "caption" in path.name else "<html>{{title}}</html>"
            path.write_text(content)
    raise AssertionError("too many missing files")


def _load_scenario_text(text: str, root: Path) -> None:
    scenario = root / "scenario.yaml"
    scenario.write_text(text)
    _load_creating_files(scenario)


def _load_base_text(text: str, root: Path) -> None:
    """A base file: load it through a scenario that extends it and adds one scene."""
    (root / "base.yaml").write_text(text)
    scenario = root / "scenario.yaml"
    scenario.write_text("title: t\nextends: base.yaml\nscenes:\n  s: {start: /, steps: [{hold: 1}]}\n")
    _load_creating_files(scenario)


def _repository_file(text: str) -> Path | None:
    first = text.partition("\n")[0]
    if first.startswith("# examples/"):
        return ROOT / first.removeprefix("# ").strip()
    return None


@pytest.mark.parametrize("page,line,text", BLOCKS, ids=_ids(BLOCKS))
def test_yaml_block_loads(page, line, text, tmp_path):
    data = yaml.safe_load(text)
    assert isinstance(data, dict), (
        f"{page}:{line}: not a scenario or base file; mark it with {FRAGMENT}")
    source = _repository_file(text)
    if source is not None and "scenes" in data:
        assert source.is_file(), f"{page}:{line}: {source} does not exist"
        load_scenario(source)  # loaded where it lives, with its base files and assets
    elif "scenes" in data:
        _load_scenario_text(text, tmp_path)
    elif "base_url" in data:
        _load_base_text(text, tmp_path)
    else:
        pytest.fail(f"{page}:{line}: not a scenario or base file; mark it with {FRAGMENT}")


def _wrap_fragment(data: dict) -> dict:
    """A minimal scenario around a fragment: its keys stay top-level, ``steps`` go in a scene."""
    wrapped: dict = {"base_url": "http://localhost:8000"}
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
    wrapped = _wrap_fragment(data)
    _load_scenario_text(yaml.safe_dump(wrapped, sort_keys=False), tmp_path)


@pytest.mark.parametrize("page,line,text", UNCHECKED_BLOCKS, ids=_ids(UNCHECKED_BLOCKS))
def test_unchecked_block_is_yaml(page, line, text):
    assert isinstance(yaml.safe_load(text), dict), f"{page}:{line}: not a mapping"


@pytest.mark.parametrize("page,line,text", PYTHON, ids=_ids(PYTHON))
def test_python_block_compiles(page, line, text):
    compile(text, f"{page}:{line}", "exec")


# Blocks that start with a "# examples/..." comment show a file from the repository.
SHOWN = [(p, line, text) for p, line, text in
         _collect("yaml", None) + PYTHON
         if text.startswith("# examples/")]


@pytest.mark.parametrize("page,line,text", SHOWN, ids=_ids(SHOWN))
def test_shown_example_matches_repository(page, line, text):
    first, _, rest = text.partition("\n")
    source = ROOT / first.removeprefix("# ").strip()
    assert source.is_file(), f"{page}:{line}: {source} does not exist"
    actual = source.read_text(encoding="utf-8").rstrip("\n")
    assert rest.rstrip("\n") == actual, f"{page}:{line} differs from {source}"


def test_docs_have_examples():
    assert len(BLOCKS) >= 10
    assert len(FRAGMENTS) >= 10
    assert len(UNCHECKED_BLOCKS) <= 7  # only blocks that need a TTS engine
    assert {p.name for p, _, _ in SHOWN} >= {"task-board.md", "cards.md", "blur.md", "follow.md"}


@pytest.mark.skipif(importlib.util.find_spec("zensical") is None,
                    reason="zensical not installed (uv run --group docs ...)")
def test_zensical_build_strict():
    # zensical keeps docs_dir and site_dir inside the project root and has no --site-dir flag,
    # so this builds into the (gitignored) site/ directory.
    site = ROOT / "site"
    shutil.rmtree(site, ignore_errors=True)
    result = subprocess.run([sys.executable, "-m", "zensical", "build", "--strict"],
                            cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (site / "index.html").is_file()
    assert not (site / "specs").exists()
    assert not (site / "plans").exists()

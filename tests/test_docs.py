"""The documentation site: its YAML examples load, and it builds with --strict.

Every ```yaml block in docs/ (outside the internal specs/ and plans/) must be either a
scenario (has ``scenes``), a site file (has ``base_url``), or be marked as an
intentional fragment with ``<!-- fragment -->`` on the line(s) just before it.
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


def _doc_pages() -> list[Path]:
    return sorted(p for p in DOCS.rglob("*.md")
                  if p.relative_to(DOCS).parts[0] not in INTERNAL)


def _yaml_blocks(path: Path):
    """Yield (line number, text, is_fragment) for each ```yaml block in ``path``."""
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
        if lang != "yaml":
            continue
        before = start - 1
        while before >= 0 and not lines[before].strip():
            before -= 1
        fragment = before >= 0 and lines[before].strip() == FRAGMENT
        text = textwrap.dedent("\n".join(body)) if indent else "\n".join(body)
        yield start + 1, text, fragment


BLOCKS = [(p, line, text) for p in _doc_pages()
          for line, text, fragment in _yaml_blocks(p) if not fragment]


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


@pytest.mark.parametrize(
    "page,line,text", BLOCKS,
    ids=[f"{p.relative_to(DOCS)}:{line}" for p, line, _ in BLOCKS])
def test_yaml_block_loads(page, line, text, tmp_path):
    data = yaml.safe_load(text)
    assert isinstance(data, dict), (
        f"{page}:{line}: not a scenario or site file; mark it with {FRAGMENT}")
    if "scenes" in data:
        site = tmp_path / "sites" / f"{data.get('site')}.yaml"
        _touch(site, "base_url: http://localhost:8000\n")
        _stub_referenced_files(data, tmp_path)
        scenario = tmp_path / "scenario.yaml"
        scenario.write_text(text)
        load_scenario(scenario)
    elif "base_url" in data:
        site = tmp_path / "sites" / "site.yaml"
        site.parent.mkdir()
        _stub_style_files(data.get("style"), site.parent)
        site.write_text(text)
        load_site(site)
    else:
        pytest.fail(f"{page}:{line}: not a scenario or site file; mark it with {FRAGMENT}")


FRAGMENTS = [(p, line, text) for p in _doc_pages()
             for line, text, fragment in _yaml_blocks(p) if fragment]


@pytest.mark.parametrize(
    "page,line,text", FRAGMENTS,
    ids=[f"{p.relative_to(DOCS)}:{line}" for p, line, _ in FRAGMENTS])
def test_yaml_fragment_parses(page, line, text):
    """Fragments are not loaded by annai, but must still be valid YAML."""
    yaml.safe_load(text)


def test_docs_have_yaml_examples():
    assert len(BLOCKS) >= 10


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

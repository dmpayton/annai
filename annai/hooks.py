"""Load user hook functions (setup, run, auth) from Python files by path."""

import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from typing import Callable

from annai.models import ScenarioError


class _FreshLoader(importlib.machinery.SourceFileLoader):
    """Compile from source on every load: never reads or writes __pycache__,
    so an edited hook can't be shadowed by stale bytecode (same-second mtime)."""

    def get_code(self, fullname):
        source = self.get_data(self.get_filename(fullname))
        return compile(source, self.get_filename(fullname), "exec", dont_inherit=True)


def load_hook(path: Path, func: str) -> Callable:
    """Import ``path`` as a fresh module and return its ``func``."""
    path = Path(path)
    if not path.is_file():
        raise ScenarioError(f"hook file {path} not found")
    name = f"annai_hook_{abs(hash(str(path.resolve())))}"
    loader = _FreshLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    if spec is None:
        raise ScenarioError(f"hook file {path}: cannot be imported")
    module = importlib.util.module_from_spec(spec)
    # Let the hook import siblings next to it.
    sys.path.insert(0, str(path.parent))
    try:
        loader.exec_module(module)
    except Exception as exc:
        raise ScenarioError(f"hook file {path}: import failed: {exc}") from exc
    finally:
        if str(path.parent) in sys.path:
            sys.path.remove(str(path.parent))
    fn = getattr(module, func, None)
    if not callable(fn):
        raise ScenarioError(f"hook file {path}: no function {func!r}")
    return fn

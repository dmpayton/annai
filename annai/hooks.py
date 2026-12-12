"""Load user hook functions (setup, run, auth) from Python files by path."""

import importlib.util
import sys
from pathlib import Path
from typing import Callable

from annai.models import ScenarioError


def load_hook(path: Path, func: str) -> Callable:
    """Import ``path`` as a fresh module and return its ``func``."""
    path = Path(path)
    if not path.is_file():
        raise ScenarioError(f"hook file {path} not found")
    name = f"annai_hook_{abs(hash(str(path.resolve())))}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ScenarioError(f"hook file {path}: cannot be imported")
    module = importlib.util.module_from_spec(spec)
    # Let the hook import siblings next to it.
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise ScenarioError(f"hook file {path}: import failed: {exc}") from exc
    finally:
        if str(path.parent) in sys.path:
            sys.path.remove(str(path.parent))
    fn = getattr(module, func, None)
    if not callable(fn):
        raise ScenarioError(f"hook file {path}: no function {func!r}")
    return fn

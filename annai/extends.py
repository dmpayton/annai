"""Scenario inheritance helpers: merge rules, string origin and the blur split.

Imports nothing from annai, so models and settings can use it freely.
"""

import copy
from pathlib import Path
from typing import Any


class FromFile(str):
    """A string read from a base file; remembers that file's folder for relative paths."""

    base_dir: Path

    def __new__(cls, value: str, base_dir: Path) -> "FromFile":
        obj = super().__new__(cls, value)
        obj.base_dir = Path(base_dir)
        return obj

    def __getnewargs__(self) -> tuple[str, Path]:
        return (str(self), self.base_dir)


def tag_strings(data: Any, base_dir: Path) -> Any:
    """A copy of ``data`` with every string leaf (not dict keys) wrapped as FromFile."""
    if isinstance(data, dict):
        return {k: tag_strings(v, base_dir) for k, v in data.items()}
    if isinstance(data, list):
        return [tag_strings(v, base_dir) for v in data]
    if isinstance(data, str):
        return FromFile(data, base_dir)
    return data


def origin(value: Any, default: Path) -> Path:
    """The folder a value's relative paths resolve against."""
    if isinstance(value, FromFile):
        return value.base_dir
    if isinstance(value, list):
        for item in value:
            if isinstance(item, FromFile):
                return item.base_dir
    return default


def _merge_values(base: Any, over: Any) -> Any:
    if isinstance(over, dict):
        return _merge_maps(base if isinstance(base, dict) else {}, over, keep_null=True)
    return copy.deepcopy(over)


def _merge_maps(base: dict, over: dict, keep_null: bool) -> dict:
    """``keep_null``: a null with no base value under it stays (below the top level, where a
    per-language set may hold one); at the top level it is dropped."""
    out = {k: copy.deepcopy(v) for k, v in base.items()}
    for key, value in over.items():
        if value is None:  # null keeps the base value
            if keep_null and key not in out:
                out[key] = None
            continue
        out[key] = _merge_values(out.get(key), value)
    return out


def merge(base: dict, over: dict) -> dict:
    """Layer ``over`` on ``base``: mappings merge per key, lists and scalars replace, null keeps
    the base. ``scenes`` merge by name, a same-named scene replaced whole (even by null).
    The top-level ``extends`` key is never copied."""
    base = {k: v for k, v in base.items() if k != "extends"}
    over = {k: v for k, v in over.items() if k != "extends"}
    out = _merge_maps(
        {k: v for k, v in base.items() if k != "scenes"},
        {k: v for k, v in over.items() if k != "scenes"},
        keep_null=False,
    )
    b, o = base.get("scenes"), over.get("scenes")
    if isinstance(b, dict) and isinstance(o, dict):
        scenes: Any = {**copy.deepcopy(b), **copy.deepcopy(o)}
    elif o is not None:
        scenes = copy.deepcopy(o)
    else:
        scenes = copy.deepcopy(b)
    if scenes is not None:
        out["scenes"] = scenes
    return out


def split_blur(inherited: Any, own: Any) -> tuple[Any, Any]:
    """Split a scenario's blur list into (site part, scenario part), keeping hash input stable."""
    if own is None:
        return (inherited or [], [])
    if isinstance(own, list) and isinstance(inherited, list) and own[: len(inherited)] == inherited:
        return (inherited, own[len(inherited):])
    return ([], own)

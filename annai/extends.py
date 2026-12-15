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


def _dedup(items: list) -> list:
    out: list = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def _add_blur(base: Any, over: Any) -> Any:
    """``blur`` adds up across layers (base selectors first, duplicates dropped), so a file
    that blurs more never un-blurs what a base hides. Per-language sets add per tag; any
    other shape falls back to the plain merge rule (the loader then reports it)."""
    if over is None:
        return copy.deepcopy(base)
    if base is None:
        return copy.deepcopy(over)
    if isinstance(base, list) and isinstance(over, list):
        return copy.deepcopy(_dedup([*base, *over]))
    if isinstance(base, list) and isinstance(over, dict):
        return {t: _add_blur(base, v if v is not None else []) for t, v in over.items()}
    if isinstance(base, dict) and isinstance(over, list):
        return {t: _add_blur(v if v is not None else [], over) for t, v in base.items()}
    if isinstance(base, dict) and isinstance(over, dict):
        return {t: _add_blur(base.get(t), over.get(t)) for t in {**base, **over}}
    return _merge_values(base, over)


def merge(base: dict, over: dict) -> dict:
    """Layer ``over`` on ``base``: mappings merge per key, lists and scalars replace, null keeps
    the base. ``scenes`` merge by name, a same-named scene replaced whole (even by null).
    ``blur`` adds instead of replacing (``_add_blur``). The top-level ``extends`` key is never
    copied."""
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
    blur = _add_blur(base.get("blur"), over.get("blur"))
    if blur is not None:
        out["blur"] = blur
    return out


def split_blur(inherited: Any, effective: Any) -> tuple[Any, Any]:
    """(site part, scenario part) of the effective blur list: the bases' selectors, then the
    rest. Hashing the two apart keeps fingerprints as they were with a site file."""
    site = _dedup(inherited) if isinstance(inherited, list) else []
    if not isinstance(effective, list):
        return (site, effective if effective is not None else [])
    return (site, [item for item in _dedup(effective) if item not in site])

"""Language tags and per-language sets.

A scenario may declare ``languages:``; any value in it can then be written as a
mapping from language tag to that language's value (a "set"). ``resolve_sets``
picks one language out of every set. All errors are ``ValueError``; callers wrap
them in ``ScenarioError``.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

_TAG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*$")
_TAG_LIKE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})+$")
_QUOTE = "(quote language keys, e.g. 'no')"


def canonical_tag(value: Any) -> str:
    """BCP 47 tag in canonical case: en-US, zh-Hant-TW, es-419, sr-Latn."""
    if not isinstance(value, str) or not _TAG.match(value):
        msg = f"{value!r} is not a language tag (BCP 47, e.g. en-us)"
        if isinstance(value, str) and "_" in value:
            msg += ", write en-US not en_US"
        raise ValueError(msg)
    first, *rest = value.split("-")
    parts = [first.lower()]
    for sub in rest:
        if len(sub) == 4 and sub.isalpha():
            parts.append(sub.title())
        elif (len(sub) == 2 and sub.isalpha()) or (len(sub) == 3 and sub.isdigit()):
            parts.append(sub.upper())
        else:
            parts.append(sub.lower())
    return "-".join(parts)


def tag_slug(tag: str) -> str:
    return tag.lower()


def parse_languages(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError("languages: must be a non-empty list of language tags")
    tags: list[str] = []
    for v in value:
        if isinstance(v, bool):
            raise ValueError(f"languages: {v!r} is not a language tag "
                             "(YAML read it as a boolean: quote it, e.g. 'no')")
        try:
            tag = canonical_tag(v)
        except ValueError as exc:
            raise ValueError(f"languages: {exc}") from None
        if tag in tags:
            raise ValueError(f"languages: {tag_slug(tag)} is listed twice")
        tags.append(tag)
    return tags


def _tag_or_none(key: Any) -> str | None:
    try:
        return canonical_tag(key)
    except ValueError:
        return None


def _is_set(value: Any, languages: Sequence[str], path: str) -> bool:
    return (isinstance(value, dict) and path != "scenes"
            and any(_tag_or_none(k) in languages for k in value))


def _is_undeclared(value: Any, path: str) -> bool:
    return (isinstance(value, dict) and bool(value) and path != "scenes"
            and all(isinstance(k, str) and _TAG_LIKE.match(k) for k in value))


def _contains_set(value: Any, languages: Sequence[str]) -> bool:
    if isinstance(value, dict):
        return (_is_set(value, languages, "") or _is_undeclared(value, "")
                or any(_contains_set(v, languages) for v in value.values()))
    if isinstance(value, list):
        return any(_contains_set(v, languages) for v in value)
    return False


def _join(path: str, key: Any) -> str:
    return f"{path}.{key}" if path else str(key)


def _stray(path: str, key: Any, languages: Sequence[str]) -> ValueError:
    names = ", ".join(tag_slug(t) for t in languages)
    hint = f" {_QUOTE}" if isinstance(key, bool) else ""
    return ValueError(f"{path}: key {key!r} is not one of the languages ({names}){hint}")


def resolve_sets(data: Any, languages: Sequence[str], lang: str | None) -> Any:
    """Return ``data`` with every per-language set replaced by its ``lang`` value."""
    if languages and lang not in languages:
        raise ValueError(f"language {lang!r} is not one of the languages "
                         f"({', '.join(tag_slug(t) for t in languages)})")
    return _resolve(data, languages, lang, "")


def _resolve(value: Any, languages: Sequence[str], lang: str | None, path: str) -> Any:
    if isinstance(value, list):
        return [_resolve(v, languages, lang, f"{path}[{i}]") for i, v in enumerate(value)]
    if not isinstance(value, dict):
        return value
    if _is_set(value, languages, path):
        strays = [k for k in value if _tag_or_none(k) not in languages]
        if strays:
            raise _stray(path, min(strays, key=str), languages)
        by_tag = {_tag_or_none(k): v for k, v in value.items()}
        missing = [t for t in languages if t not in by_tag]
        if missing:
            raise ValueError(f"{path}: no value for {', '.join(tag_slug(t) for t in missing)}")
        for tag in languages:
            if _contains_set(by_tag[tag], languages):
                raise ValueError(f"{_join(path, tag_slug(tag))}: per-language sets cannot be nested")
        return _resolve(by_tag[lang], languages, lang, _join(path, tag_slug(lang)))
    if _is_undeclared(value, path):
        if languages:
            raise _stray(path, next(iter(value)), languages)
        raise ValueError(f"{path}: per-language text needs a top-level languages: list")
    return {k: _resolve(v, languages, lang, _join(path, k))
            for k, v in value.items()}

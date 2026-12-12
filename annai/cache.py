"""Clip paths, content fingerprints, sidecars, and per-scene status."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from annai.models import Scenario, effective_style, is_image_background
from annai.timeline import load_timeline

Status = Literal["ok", "missing", "stale"]
_MISSING = b"<annai:missing-file>"


def clip_dir(sc: Scenario) -> Path:
    return sc.root / "clips" / sc.name


def clip_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.webm"


def sidecar_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.json"


def timeline_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.timeline.json"


def fail_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.fail.png"


def _json(value) -> bytes:
    return json.dumps(value, sort_keys=True, default=str).encode()


def _portable(value, root: Path):
    """Replace Paths under root with root-relative strings, recursively."""
    if isinstance(value, Path):
        try:
            return value.relative_to(root).as_posix()
        except ValueError:
            return str(value)
    if isinstance(value, dict):
        return {k: _portable(v, root) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_portable(v, root) for v in value]
    return value


def _file_bytes(path: Path | None) -> bytes:
    if path is None:
        return b""
    try:
        return path.read_bytes()
    except OSError:
        return _MISSING


def _referenced_files(sc: Scenario, scene: str) -> list[Path | None]:
    if scene in ("_intro", "_outro"):
        card = sc.intro if scene == "_intro" else sc.outro
        style = effective_style(sc)
        logo = style.logo if card.logo is None else card.logo
        background = Path(card.background) if card.background and is_image_background(card.background) else None
        return [logo or None, background, card.html, style.card_template]
    s = sc.scenes[scene]
    runs = [step.arg for step in s.steps if step.verb == "run"]
    return [s.setup, *runs, s.still, sc.site.auth_hook]


def fingerprint(sc: Scenario, scene: str) -> str:
    """sha256 over everything that affects a scene's recorded clip."""
    if scene == "_intro":
        body = sc.intro
    elif scene == "_outro":
        body = sc.outro
    else:
        body = sc.scenes[scene]
    dump = body.model_dump() if body else None
    if dump and isinstance(dump.get("background"), str) and is_image_background(dump["background"]):
        dump["background"] = Path(dump["background"])  # an absolute image path: make it portable
    parts = [
        _json(_portable(dump, sc.root)),
        _json(list(sc.viewport)),
        _json(_portable(effective_style(sc).model_dump(), sc.root)),
    ]
    if scene not in ("_intro", "_outro"):
        parts += [
            _json(sc.site.base_url), _json(sc.site.blur), _json(sc.blur),
            _json(_portable(sc.site.auth_hook, sc.root)),
        ]
    h = hashlib.sha256()
    for part in parts:
        h.update(hashlib.sha256(part).digest())
    for path in _referenced_files(sc, scene):
        h.update(hashlib.sha256(_file_bytes(path)).digest())
    return h.hexdigest()


_fingerprint = fingerprint


def write_sidecar(
    sc: Scenario, scene: str, *, trim_start: float, duration: float, fingerprint: str | None = None,
) -> None:
    """``fingerprint`` defaults to the current one; the recorder passes the value it
    snapshotted at record start, so edits made mid-recording leave the clip stale."""
    data = {
        "fingerprint": fingerprint if fingerprint is not None else _fingerprint(sc, scene),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "trim_start": trim_start,
        "duration": duration,
    }
    path = sidecar_path(sc, scene)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def read_sidecar(sc: Scenario, scene: str) -> dict | None:
    try:
        data = json.loads(sidecar_path(sc, scene).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def recorded(sc: Scenario, scene: str) -> bool:
    """True for scenes that are filmed (they have steps); cards and stills are rendered at build."""
    return scene not in ("_intro", "_outro") and bool(sc.scenes[scene].steps)


def status(sc: Scenario) -> dict[str, Status]:
    result: dict[str, Status] = {}
    for name in sc.ordered_scene_names():
        if not recorded(sc, name):
            result[name] = "ok"  # rendered at build; nothing to record
            continue
        side = read_sidecar(sc, name)
        if (side is None or not clip_path(sc, name).exists()
                or load_timeline(timeline_path(sc, name)) is None):
            result[name] = "missing"
        elif side.get("fingerprint") == fingerprint(sc, name):
            result[name] = "ok"
        else:
            result[name] = "stale"
    return result

"""Clip paths, record and compose fingerprints, sidecars, the build manifest, and status.

A recorded scene has two fingerprints. The *record* fingerprint covers what is filmed
(steps without their captions, setup/run/auth hooks, base_url, viewport, blur); it is stored
in the clip's sidecar, and a mismatch means re-record (``stale``). The *compose*
fingerprint covers what the build draws on top (captions, style, cards, stills); the build
stores it with the sidecar's record fingerprint in ``.build/<name>/manifest.json``, and a mismatch
there means rebuild only (``rebuild``)."""

import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Sequence

from annai.devices import (
    MARKUP_STILLS, device_viewport, is_email, is_touch, page_viewport, scene_device, top_strips,
)
from annai.languages import tag_slug
from annai.models import Scenario, effective_style, is_image_background
from annai.settings import (
    DEFAULT_SETTINGS, Settings, Side, effective_settings, fingerprint_inputs, gif_size_for,
    scene_voice,
)
from annai.stage import address_segments, canvas_size, captioned_frame, frame_asset
from annai.timeline import load_timeline

Status = Literal["ok", "rebuild", "stale", "missing"]
RECORD_FORMAT = 2
COMPOSE_FORMAT = 1
CAPTION_BAND_FORMAT = 2  # the caption band's formula (stage.caption_band; 2: measured height)
_ASSETS = Path(__file__).parent / "assets"
# The built-in page templates compose_fingerprint hashes. Listed, not globbed: adding a new
# asset file must not change any existing fingerprint.
COMPOSE_ASSETS = ("caption.html", "card.html")
# The frame page a scene's frame is drawn with (frame.html, device.html or mail.html) is
# hashed only when one is drawn: stage.frame_asset names it.
HAND_ASSET = "cursors/pointer.svg"  # hashed only in recorded scenes whose cursor is the hand
SMS_ASSET = "sms.html"  # hashed only in SMS scenes: their screen is drawn from it
_MISSING = b"<annai:missing-file>"
# Model fields added by the customization work, left out of the existing dumps so that old
# fingerprints stay byte-identical. Their values reach the fingerprints through
# settings.fingerprint_inputs, and only when they differ from the defaults.
NEW_SCENE_FIELDS: tuple[str, ...] = ("style", "voice", "device", "email", "sms")
NEW_STEP_FIELDS: tuple[str, ...] = ("zoom",)
NEW_CARD_FIELDS: tuple[str, ...] = ("voice",)
# The Style keys the card dump has always hashed; new flat style keys are settings inputs.
_CARD_STYLE_KEYS = {"caption_font", "accent", "logo", "card_template"}


def _stem(sc: Scenario) -> str:
    """``<name>``, or ``<name>.<language slug>`` for a language build (dots in names stay)."""
    return sc.name if sc.lang is None else f"{sc.name}.{tag_slug(sc.lang)}"


BUILD_DIR = ".build"


def build_dir(sc: Scenario) -> Path:
    """``.build/<scenario>/[<language slug>/]``: everything a build keeps but ``out/``."""
    base = sc.root / BUILD_DIR / sc.name
    return base if sc.lang is None else base / tag_slug(sc.lang)


def clip_dir(sc: Scenario) -> Path:
    return build_dir(sc) / "clips"


def voice_dir(sc: Scenario) -> Path:
    """Where spoken captions are cached: ``<sha256(argv, text)>.wav`` (spec 9.2)."""
    return build_dir(sc) / "voice"


def _legacy_clip_dir(sc: Scenario) -> Path:
    base = sc.root / "clips" / sc.name
    return base if sc.lang is None else base / tag_slug(sc.lang)


class MigrationError(Exception):
    """The one-time move into ``.build/`` failed (a read-only tree, another filesystem)."""


def _move(src: Path, dst: Path) -> bool:
    """Rename ``src`` to ``dst`` unless ``dst`` exists; True if it moved. A ``src`` that is
    gone was moved by another process already."""
    if dst.exists() or not os.path.lexists(src):
        return False
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, dst)
    except FileNotFoundError:
        return False
    return True


def _rmdir_if_empty(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def _display(sc: Scenario, path: Path) -> str:
    return path.relative_to(sc.root).as_posix()


def migrate(sc: Scenario) -> None:
    """Move a pre-``.build/`` project's artifacts for this scenario and language into place
    (``clips/<name>/[<lang>/]`` and ``out/<stem>.json``), once. Resumable and idempotent:
    a child whose destination exists stays where it is. Nothing is copied or deleted, and a
    legacy folder is removed only when it ends up empty. A language-less scenario leaves
    the language folders under ``clips/<name>/`` for their own builds. Says so on stderr
    when it moves something; raises ``MigrationError`` when a move fails."""
    legacy = _legacy_clip_dir(sc)
    moved = False
    old_manifest = sc.root / "out" / f"{_stem(sc)}.json"
    failing = (legacy, build_dir(sc))
    try:
        if legacy.is_dir():
            try:
                children = sorted(legacy.iterdir())
            except FileNotFoundError:
                children = []
            for child in children:
                if child.name == "voice" and child.is_dir():
                    moved |= _move(child, voice_dir(sc))
                elif child.is_dir() and not (sc.lang is not None or child.name == "render"):
                    continue  # another language's folder
                else:
                    moved |= _move(child, clip_dir(sc) / child.name)
            _rmdir_if_empty(legacy)
            if sc.lang is not None:
                _rmdir_if_empty(legacy.parent)
            _rmdir_if_empty(sc.root / "clips" / sc.name)
            _rmdir_if_empty(sc.root / "clips")
        failing = (old_manifest, manifest_path(sc))
        moved_manifest = _move(old_manifest, manifest_path(sc))
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise MigrationError(
            f"cannot move {_display(sc, failing[0])} to {_display(sc, failing[1])}: "
            f"{reason}; move it by hand") from exc
    if moved or moved_manifest:
        src = legacy if moved else old_manifest
        print(f"annai: moved {_display(sc, src)} -> {_display(sc, build_dir(sc))}/ (new layout)",
              file=sys.stderr)
    if moved and old_manifest.exists() and manifest_path(sc).exists():
        print(f"annai: {_display(sc, old_manifest)} left in place: "
              f"{_display(sc, manifest_path(sc))} already exists", file=sys.stderr)


def clip_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.webm"


def sidecar_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.json"


def timeline_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.timeline.json"


def fail_path(sc: Scenario, scene: str) -> Path:
    return clip_dir(sc) / f"{scene}.fail.png"


def output_path(sc: Scenario) -> Path:
    return sc.root / "out" / f"{_stem(sc)}.mp4"


def output_paths(sc: Scenario, formats: Sequence[str]) -> dict[str, Path]:
    """``out/<name>.<ext>`` per format, in the order given (mp4 first)."""
    return {fmt: sc.root / "out" / f"{_stem(sc)}.{fmt}" for fmt in formats}


def manifest_path(sc: Scenario) -> Path:
    return build_dir(sc) / "manifest.json"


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


_DIGESTS: dict[tuple[str, int, int], bytes] = {}


def _file_digest(path: Path | None) -> bytes:
    """sha256 of the file's bytes (of ``b""`` for no file, of ``_MISSING`` for an unreadable
    one). Memoized per process on (resolved path, size, mtime_ns): a music or voice file is
    hashed once, not once per scene."""
    if path is None:
        return hashlib.sha256(b"").digest()
    try:
        st = path.stat()
        key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
        if key not in _DIGESTS:
            _DIGESTS[key] = hashlib.sha256(path.read_bytes()).digest()
        return _DIGESTS[key]
    except OSError:
        return hashlib.sha256(_MISSING).digest()


def _digest(parts: list[bytes], files: list[Path | None]) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(hashlib.sha256(part).digest())
    for path in files:
        h.update(_file_digest(path))
    return h.hexdigest()


def _settings_inputs(sc: Scenario, scene: str, side: Side,
                     parts: list[bytes], files: list[Path | None]) -> None:
    """Append ``["settings", {non-default keys of side}]`` and their files, only when some
    key of that side differs from the default (so default scenarios hash as before)."""
    inputs, more = fingerprint_inputs(sc, scene, side)
    if inputs:
        parts.append(_json(["settings", _portable(inputs, sc.root)]))
        files.extend(more)


def recorded(sc: Scenario, scene: str) -> bool:
    """True for scenes that are filmed (they have steps); cards and stills are rendered at build."""
    return scene not in ("_intro", "_outro") and bool(sc.scenes[scene].steps)


def record_fingerprint(sc: Scenario, scene: str) -> str | None:
    """sha256 over everything that affects what is filmed; ``None`` for cards and stills.

    Captions are drawn at build, so they are removed (scene caption, step captions and
    the ``caption`` verb's text); a caption step's ``hold`` still counts. Zoom is drawn at build
    too: a step's ``zoom:`` key and the ``zoom`` verb's value are removed (a ``zoom`` step
    itself still counts, like a caption step). Style is not included. A touch-device scene
    hashes its page viewport (the device screen less its bars: ``url: false`` gives a web
    scene a taller page) in place of the scenario's, and its device after the language; a
    desktop scene hashes as it always has."""
    if not recorded(sc, scene):
        return None
    s = sc.scenes[scene]
    device = scene_device(sc, scene)
    dump = s.model_dump(exclude=set(NEW_SCENE_FIELDS))
    dump["steps"] = [step.model_dump(exclude=set(NEW_STEP_FIELDS)) for step in s.steps]
    dump["caption"] = None
    for step in dump["steps"]:
        step["caption"] = None
        if step["verb"] in ("caption", "zoom"):
            step["arg"] = None
    parts = [
        _json(RECORD_FORMAT),
        _json(_portable(dump, sc.root)),
        _json(list(page_viewport(sc, scene))),
        _json(sc.site.base_url), _json(sc.site.blur), _json(sc.blur),
        _json(_portable(sc.site.auth_hook, sc.root)),
    ]
    if sc.lang is not None:
        parts.append(_json(["lang", sc.lang]))
    if is_touch(device):
        parts.append(_json(["device", device]))
    runs = [step.arg for step in s.steps if step.verb == "run"]
    files: list[Path | None] = [s.setup, *runs, sc.site.auth_hook]
    _settings_inputs(sc, scene, "record", parts, files)
    return _digest(parts, files)


def scene_captioned(sc: Scenario, scene: str, look: Settings) -> bool:
    """Whether scene ``scene`` (``look``: its settings) lays its caption out around its
    frame (``stage.captioned_frame``): framed, with a caption from the scenario or, for a
    recorded scene, one a hook logged in its timeline (``ctx.caption``). The builder and the
    compose fingerprint both decide with this. An unframed scene reads no file."""
    if scene in ("_intro", "_outro") or look.frame.window == "none":
        return False
    s = sc.scenes[scene]
    if captioned_frame(look, s):
        return True
    if not recorded(sc, scene):
        return False
    tl = load_timeline(timeline_path(sc, scene))
    return tl is not None and captioned_frame(look, s, (text for _, text in tl.captions))


def _card_inputs(sc: Scenario, scene: str) -> tuple[list[bytes], list[Path | None]]:
    card = sc.intro if scene == "_intro" else sc.outro
    style = effective_style(sc)
    dump = card.model_dump(exclude=set(NEW_CARD_FIELDS)) if card else None
    image = None
    if card and card.background and is_image_background(card.background):
        image = Path(card.background)
        dump["background"] = image  # an absolute image path: make it portable
    logo = style.logo if card is None or card.logo is None else card.logo
    parts = [_json(_portable(dump, sc.root)),
             _json(_portable(style.model_dump(include=_CARD_STYLE_KEYS), sc.root))]
    return parts, [logo or None, image, card.html if card else None, style.card_template]


def compose_fingerprint(sc: Scenario, scene: str) -> str:
    """sha256 over everything the build draws for a scene: caption texts, caption font and
    accent, the viewport, a card's body, style and files, a still's file, hold and caption
    (and blur, for HTML/SVG/.eml stills; an email scene's ``email:`` keys), and the built-in
    page templates (the frame's: ``frame.html``, or ``device.html`` / ``mail.html`` for
    touch-device and email scenes). A touch-device scene
    adds its device and device viewport, and its bars with the address bar's start text (the
    shown host); the theme and ``frame.host`` are settings. A change here means rebuild; it
    never needs a re-record."""
    from annai.render import safe_accent, safe_font  # annai.render imports this module

    style = effective_style(sc)
    parts = [
        _json(COMPOSE_FORMAT),
        _json(list(sc.viewport)),
        _json([safe_font(style), safe_accent(style)]),
    ]
    files: list[Path | None] = []
    if scene in ("_intro", "_outro"):
        more, files = _card_inputs(sc, scene)
        parts += more
    else:
        s = sc.scenes[scene]
        if recorded(sc, scene):
            captions = [[i, step.arg if step.verb == "caption" else step.caption]
                        for i, step in enumerate(s.steps, 1)]
            parts.append(_json(["scene", s.caption, captions]))
            zooms = [[i, step.zoom_value] for i, step in enumerate(s.steps, 1)
                     if step.zoom_value is not None]
            if zooms:  # only scenes that zoom: the others hash as before
                parts.append(_json(["zoom", zooms]))
        else:
            email = is_email(s)
            # A page Chromium renders (an .eml body too): the blur selectors apply to it.
            vector = s.still is not None and s.still.suffix.lower() in MARKUP_STILLS
            blur = [list(sc.site.blur), list(sc.blur)] if vector or email else None
            parts.append(_json(["still", _portable(s.still, sc.root), s.hold, s.caption, blur]))
            if email:  # the scene's header keys (an .eml's own are in its bytes, below)
                parts.append(_json(["email", s.email or {}]))
            files = [s.still]
            if s.sms is not None:
                parts.append(_json(["sms", s.sms.model_dump()]))
                files.append(_ASSETS / SMS_ASSET)
    if style.caption_template is not None:  # a template changes every caption's PNG
        files.append(style.caption_template)
    assets = [_ASSETS / name for name in COMPOSE_ASSETS]
    parts.append(_json(list(COMPOSE_ASSETS)))
    files = [*files, *assets]
    _settings_inputs(sc, scene, "compose", parts, files)
    voice = scene_voice(sc, scene)
    if voice is not False:  # a file (its bytes too) or captions; silence hashes as before
        parts.append(_json(["voice", _portable(voice, sc.root)]))
        if isinstance(voice, Path):
            files.append(voice)
    look = effective_settings(sc, scene)
    asset = frame_asset(look, sc.viewport)  # the frame template draws every page's background
    if asset is not None:
        files.append(_ASSETS / asset)
    # A framed scene with a caption (a hook's too) is laid out around it (stage.layout):
    # only those scenes hash it, so unframed and uncaptioned scenes hash as before.
    if scene_captioned(sc, scene, look):
        parts.append(_json(["caption_band", CAPTION_BAND_FORMAT]))
    if recorded(sc, scene) and look.cursor.style == "hand":  # the hand sprite is drawn from it
        files.append(_ASSETS / HAND_ASSET)
    # The canvas is video-wide: it goes into every scene, only when it is not the recording.
    out = look.output
    canvas = canvas_size(out, sc.viewport, out.scale)
    if canvas != (sc.viewport[0] * out.scale, sc.viewport[1] * out.scale):
        parts.append(_json(["canvas", f"{canvas[0]}x{canvas[1]}"]))
    if "gif" in out.formats:  # the gif's size and rate, by resolved value (default: nothing)
        gif = gif_size_for(out, canvas[0])
        if gif != gif_size_for(DEFAULT_SETTINGS.output, canvas[0]):
            parts.append(_json(["gif", *gif]))
    device = scene_device(sc, scene)
    if is_touch(device):  # the device and its screen size set the frame (desktop: nothing)
        parts.append(_json(["device", device, list(device_viewport(sc, scene))]))
        strips = top_strips(sc, scene)
        address = (address_segments(sc, scene, None)
                   if any(kind == "address" for kind, _ in strips) else None)
        parts.append(_json(["bars", strips, address]))
    if not recorded(sc, scene):
        # Cards and stills are rendered at build at output.scale: a change rebuilds them
        # (for recorded scenes it is a record input). Scale 1 adds nothing.
        if out.scale != 1:
            parts.append(_json(["output.scale", out.scale]))
    return _digest(parts, files)


def write_sidecar(sc: Scenario, scene: str, *, fingerprint: str) -> None:
    """``fingerprint`` is the record fingerprint snapshotted at record start, so edits
    made mid-recording leave the clip stale. ``take`` is a fresh id per recording: a
    re-record with unchanged inputs keeps the fingerprint but gets a new take, so the
    mp4 built from the old take shows ``rebuild``."""
    data = {
        "format": RECORD_FORMAT,
        "record_fingerprint": fingerprint,
        "take": uuid.uuid4().hex,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_json(sidecar_path(sc, scene), data)


def _write_json(path: Path, data: dict) -> None:
    """Write via a ``.part`` file and ``os.replace``: readers see the old file or the new
    one, never a torn write; a failed write leaves no ``.part`` behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.part")
    try:
        part.write_text(json.dumps(data, indent=2))
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_sidecar(sc: Scenario, scene: str) -> dict | None:
    """The sidecar, or ``None`` if absent, unreadable or not format 2 (an older clip)."""
    data = _read_json(sidecar_path(sc, scene))
    return data if data is not None and data.get("format") == RECORD_FORMAT else None


def manifest_entry(sc: Scenario, scene: str) -> dict[str, str | None]:
    """What a build made from the current files records for one scene: the sidecar's
    record fingerprint and take (the clip actually used, so a stale scene stays stale;
    ``None`` for cards, stills and a sidecar that is gone) and the compose fingerprint."""
    side = read_sidecar(sc, scene) if recorded(sc, scene) else None
    return {"record": side.get("record_fingerprint") if side else None,
            "take": side.get("take") if side else None,
            "compose": compose_fingerprint(sc, scene)}


def write_manifest(sc: Scenario, entries: dict[str, dict[str, str | None]], *,
                   max_size: int | None = None, outputs: Sequence[str] = ("mp4",)) -> None:
    """Record what ``out/<name>.mp4`` was built from: per scene, the ``manifest_entry``
    (record fingerprint and take of the clip used, compose fingerprint), plus the
    ``--max-size`` byte cap (``None`` without one). ``status`` ignores the cap. ``outputs``
    (the formats written) is recorded only when it is not just the mp4: a manifest without it
    reads as ``["mp4"]``."""
    data = {"built_at": datetime.now(timezone.utc).isoformat(), "max_size": max_size,
            "scenes": entries}
    if list(outputs) != ["mp4"]:
        data["outputs"] = list(outputs)
    _write_json(manifest_path(sc), data)


def read_manifest(sc: Scenario) -> dict | None:
    migrate(sc)
    data = _read_json(manifest_path(sc))
    return data if data is not None and isinstance(data.get("scenes"), dict) else None


def status(sc: Scenario) -> dict[str, Status]:
    """Per scene, in order: ``missing`` (no clip, timeline or format-2 sidecar), ``stale``
    (filmed inputs changed: re-record), ``rebuild`` (the mp4 is missing or was built from
    other clips, including an older take of the same inputs, or other compose inputs),
    else ``ok``. Cards and stills are never missing or stale."""
    migrate(sc)
    names = sc.ordered_scene_names()
    formats = list(effective_settings(sc).output.formats)
    manifest = read_manifest(sc) if output_path(sc).exists() else None
    if manifest and (manifest.get("outputs", ["mp4"]) != formats
                     or not all(p.exists() for p in output_paths(sc, formats).values())):
        manifest = None
    built = manifest["scenes"] if manifest and list(manifest["scenes"]) == names else {}
    result: dict[str, Status] = {}
    for name in names:
        current = record_fingerprint(sc, name)
        if current is not None:
            side = read_sidecar(sc, name)
            if (side is None or not clip_path(sc, name).exists()
                    or load_timeline(timeline_path(sc, name)) is None):
                result[name] = "missing"
                continue
            if side.get("record_fingerprint") != current:
                result[name] = "stale"
                continue
        result[name] = "ok" if built.get(name) == manifest_entry(sc, name) else "rebuild"
    return result

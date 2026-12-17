"""TTS presets and piper voices.

``audio.tts`` may be a preset instead of an argv list: ``piper:<voice>``, ``hub:<slug>``,
``espeak-ng`` or ``espeak-ng:<voice>``; a piper or hub voice may add ``@<speaker>``. A piper
``<voice>`` is a name looked up in the voice dirs (``search_dirs``) or a path to a ``.onnx``
(relative to the file that names it); a hub voice is ``<voices dir>/hub/<slug>.onnx``. A
preset is resolved (voice found, engine on PATH, speaker checked) at load, and only when
captions are spoken.

Network access is download-on-demand only: ``annai voices --get``, and ``annai build`` when
a spoken voice is not installed yet (``ANNAI_OFFLINE=1`` turns both off). Piper voices come
from rhasspy/piper-voices on Hugging Face (md5-checked), hub voices via PiperHub's catalog
(``annai.piperhub``, checked against Hugging Face's sha256/sha1)."""

import difflib
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, TextIO

from annai import kokoro_voices
from annai.models import ScenarioError

KOKORO = tuple(kokoro_voices.ENGINE_MODULE)  # kokoro, kokoro-torch
ENGINES = ("piper", "espeak-ng")
SYSTEM_DIRS = (Path("/usr/local/share/piper-voices"), Path("/usr/share/piper-voices"))
VOICES_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
INSTALL = {"piper": "uv tool install piper-tts",
           "espeak-ng": "install espeak-ng with your package manager",
           "kokoro": "uv tool install 'annai[kokoro]'",
           "kokoro-torch": "uv tool install 'annai[kokoro-torch]'"}
_PRESETS = ("piper:<voice>, hub:<slug>, espeak-ng, espeak-ng:<voice>, kokoro:<voice>, "
            "kokoro-torch:<voice>")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")  # a PiperHub slug
HUB = "hub"  # PiperHub voices live in <voices dir>/hub/<slug>.onnx
SHOW_SPEAKERS = 20  # speakers listed in a load error


@dataclass(frozen=True)
class TtsPreset:
    """A preset as written (``spec``), parsed. ``path`` is a piper voice named by path
    (resolved against the file that names it); ``speaker`` the ``@<speaker>`` as written.
    At load: ``model`` the ``.onnx`` found, ``speaker_id`` the id piper gets (None for a
    single-speaker voice)."""
    spec: str
    engine: str
    voice: str | None
    path: Path | None = None
    model: Path | None = None
    speaker: str | None = None
    speaker_id: int | None = None
    hub: bool = False  # hub:<slug>, a PiperHub voice (``voice`` is the slug)
    missing: bool = False  # not installed, left for the build to download (``resolve_preset``)

    def __str__(self) -> str:
        return self.spec

    @property
    def get_name(self) -> str:
        """The voice as ``annai voices --get`` takes it."""
        if self.engine in KOKORO:
            return self.engine
        return f"hub:{self.voice}" if self.hub else str(self.voice)

    @property
    def config(self) -> Path | None:
        """The resolved voice's ``.onnx.json`` (piper only)."""
        return self.model.with_name(self.model.name + ".json") if self.model else None

    def argv(self) -> tuple[str, ...]:
        """The command the preset stands for. A piper preset must be resolved first."""
        if self.engine in KOKORO:
            if self.model is None:
                raise ValueError(f"{self.spec}: the model is not resolved")
            return (sys.executable, "-m", "annai.kokoro", "--engine",
                    "torch" if self.engine == "kokoro-torch" else "onnx", "--voice",
                    str(self.voice), "--model-dir", str(self.model), "--out", "{out}")
        if self.engine == "espeak-ng":
            voice = ("-v", self.voice) if self.voice else ()
            return ("espeak-ng", *voice, "-w", "{out}", "--stdin")
        if self.model is None:
            raise ValueError(f"{self.spec}: the voice is not resolved")
        speaker = ("--speaker", str(self.speaker_id)) if self.speaker_id is not None else ()
        return ("piper", "--model", str(self.model), "--output_file", "{out}", *speaker)

    def onnx_size(self) -> int | None:
        """The resolved ``.onnx``'s size in bytes (-1 if unreadable), None unresolved. Its
        size, not its hash: hashing a 60 MB model on every status call would be slow."""
        if self.model is None:
            return None
        try:
            return self.model.stat().st_size
        except OSError:
            return -1

    def model_sizes(self) -> str | None:
        """A Kokoro preset's model file sizes (``kokoro_voices.sizes``), None unresolved."""
        if self.model is None:
            return None
        return kokoro_voices.sizes(self.engine, str(self.voice), self.model)

    def fingerprint(self) -> "str | list[str | int]":
        """The preset's fingerprint input (the ``.onnx.json`` bytes are hashed as a file):
        the string as written, plus the ``.onnx`` size (Kokoro: the model files' sizes)
        once resolved."""
        if self.engine in KOKORO:
            sizes = self.model_sizes()
            return self.spec if sizes is None else [self.spec, sizes]
        size = self.onnx_size()
        return self.spec if size is None else [self.spec, size]

    def ident(self) -> list[str]:
        """What names the spoken wavs in the voice cache: the preset as written, the digest
        of the voice's ``.onnx.json`` and the ``.onnx`` size, never a machine's path. A Kokoro
        preset has no json: its model files' sizes take the last place."""
        if self.engine in KOKORO:
            return ["preset", self.spec, "", self.model_sizes() or ""]
        digest = ""
        if self.config is not None:
            try:
                digest = hashlib.sha256(self.config.read_bytes()).hexdigest()
            except OSError:
                digest = "missing"
        size = self.onnx_size()
        return ["preset", self.spec, digest, "" if size is None else str(size)]


def parse_preset(value: str, dotted: str, base: Path) -> TtsPreset:
    spec = value.strip()
    engine, sep, voice = spec.partition(":")
    voice = voice.strip()
    if engine in KOKORO:
        return _parse_kokoro(spec, engine, voice, sep, dotted, value)
    hub = engine == "hub"
    speaker = None
    if engine in ("piper", "hub") and "@" in voice:
        named, _, after = voice.rpartition("@")
        if "/" not in after and os.sep not in after:  # else an @ inside a path
            voice, speaker = named, after
    ok = ((engine in ENGINES or hub) and (voice if sep else engine == "espeak-ng")
          and speaker != "" and not (engine == "espeak-ng" and "@" in voice)
          and not (hub and not SLUG.fullmatch(voice))
          and not any(c.isspace() for c in spec))
    if not ok:
        raise ScenarioError(f"key {dotted!r}: must be an argv list or a preset ({_PRESETS}), "
                            f"got {value!r}")
    path = None
    if engine == "piper" and (voice.endswith(".onnx") or "/" in voice or os.sep in voice):
        path = (base / Path(voice).expanduser()).resolve()
    return TtsPreset(spec=spec, engine="piper" if hub else engine, voice=voice or None,
                     path=path, speaker=speaker, hub=hub)


def _parse_kokoro(spec: str, engine: str, voice: str, sep: str, dotted: str,
                  value: str) -> TtsPreset:
    if not sep or not voice or "@" in voice or any(c.isspace() for c in spec):
        raise ScenarioError(f"key {dotted!r}: must be an argv list or a preset ({_PRESETS}), "
                            f"got {value!r}")
    if voice not in kokoro_voices.VOICES:
        close = kokoro_voices.close_voices(voice)
        raise ScenarioError(f"key {dotted!r}: unknown Kokoro voice {clean(voice, 60)!r}"
                            + (f" (close: {', '.join(close)})" if close else
                               " (see: annai voices)"))
    return TtsPreset(spec=spec, engine=engine, voice=voice)


def clean(text: Any, limit: int = 200) -> str:
    """Text from elsewhere (a catalog, a voice's json, a server) made safe to print: only
    printable characters (no escape sequences or other control characters), at most
    ``limit`` of them."""
    text = "".join(c for c in ("" if text is None else str(text)) if c.isprintable())
    return text if len(text) <= limit else text[:limit - 1] + "…"


# --- lookup ----------------------------------------------------------------------------------

def xdg_dir() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "piper-voices"


def search_dirs() -> list[Path]:
    """Each dir in ``ANNAI_VOICES`` (os.pathsep-separated), then the XDG data dir, then the
    system dirs (where the AUR packages put voices)."""
    mine = [Path(d).expanduser() for d in os.environ.get("ANNAI_VOICES", "").split(os.pathsep) if d]
    return [*mine, xdg_dir(), *SYSTEM_DIRS]


def download_dir() -> Path:
    """Where ``--get`` writes: ``ANNAI_VOICES``' first entry if set, else the XDG dir."""
    return search_dirs()[0]


def _walk(root: Path):
    """``(dir, sorted file names)`` under ``root``, top-down, sorted, symlinks followed once.
    ``root/hub`` (PiperHub voices, found by ``hub:<slug>`` only) is left out."""
    seen: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        real = os.path.realpath(dirpath)
        if real in seen:
            dirnames[:] = []
            continue
        seen.add(real)
        if Path(dirpath) == root:
            dirnames[:] = [d for d in dirnames if d != HUB]
        dirnames.sort()
        yield Path(dirpath), sorted(filenames)


def _complete(onnx: Path) -> bool:
    return onnx.is_file() and onnx.with_name(onnx.name + ".json").is_file()


def find_voice(name: str, dirs: list[Path]) -> Path | None:
    """The first ``<name>.onnx`` with its ``.onnx.json`` beside it, searching each dir
    recursively, in order."""
    want = f"{name}.onnx"
    for root in dirs:
        if not root.is_dir():
            continue
        for here, files in _walk(root):
            if want in files and _complete(here / want):
                return here / want
    return None


def find_hub(slug: str, dirs: list[Path]) -> Path | None:
    """The first ``<dir>/hub/<slug>.onnx`` with its ``.onnx.json`` beside it."""
    for root in dirs:
        onnx = root / HUB / f"{slug}.onnx"
        if _complete(onnx):
            return onnx
    return None


def offline() -> bool:
    """``ANNAI_OFFLINE`` set to anything but empty or 0: annai never uses the network."""
    return os.environ.get("ANNAI_OFFLINE", "").strip() not in ("", "0")


def resolve_preset(preset: TtsPreset, fetch: bool = False,
                   out: "Progress | None" = None) -> TtsPreset:
    """The engine must be on PATH; a piper voice must be found. A voice that is not
    installed is downloaded with ``fetch`` (progress to ``out``, else stderr), else left
    ``missing`` for the build to download; with ``ANNAI_OFFLINE`` it is an error. Raises
    ScenarioError."""
    where = "audio: key 'tts'"
    if preset.engine in KOKORO:
        return _resolve_kokoro(preset, fetch, out)
    if shutil.which(preset.engine) is None:
        raise ScenarioError(f"{where}: {preset.engine!r} not found on PATH "
                            f"(install it: {INSTALL[preset.engine]})")
    if preset.engine != "piper":
        return preset
    if preset.path is not None:
        for need in (preset.path, preset.path.with_name(preset.path.name + ".json")):
            if not need.is_file():
                raise ScenarioError(f"{where}: piper voice file not found: {need}")
        return _with_speaker(replace(preset, model=preset.path))
    assert preset.voice is not None  # parse_preset: a piper preset always names a voice
    dirs = search_dirs()
    voice = preset.voice

    def find() -> Path | None:
        return find_hub(voice, dirs) if preset.hub else find_voice(voice, dirs)

    model = find()
    if model is None and offline():
        kind, places = (("hub", [d / HUB for d in dirs]) if preset.hub else ("piper", dirs))
        raise ScenarioError(f"{where}: {kind} voice {voice!r} not found in "
                            f"{', '.join(str(d) for d in places)} "
                            f"(run: annai voices --get {preset.get_name})")
    if model is None and not fetch:
        return replace(preset, missing=True)
    if model is None:
        try:
            get([preset.get_name], download_dir(), out or Progress(sys.stderr), hint=False)
        except VoiceError as exc:
            raise VoiceDownloadError(f"{where}: cannot download {preset.spec}: {exc}") from None
        model = find()
        if model is None:
            raise ScenarioError(f"{where}: {preset.spec} was downloaded to {download_dir()} "
                                f"but is not found there")
    return _with_speaker(replace(preset, model=model, missing=False))


def kokoro_installed(engine: str) -> bool:
    """The engine's library imports in this environment (not a program on PATH)."""
    return importlib.util.find_spec(kokoro_voices.ENGINE_MODULE[engine]) is not None


def _resolve_kokoro(preset: TtsPreset, fetch: bool, out: "Progress | None") -> TtsPreset:
    """A Kokoro preset: the library must import, and the model dir (``<voices
    dir>/<engine>``) must hold its files; else as for piper (error offline, downloaded with
    ``fetch``, else left ``missing``)."""
    where = "audio: key 'tts'"
    engine, voice = preset.engine, str(preset.voice)
    if not kokoro_installed(engine):
        raise ScenarioError(f"{where}: {engine!r} is not installed "
                            f"(install it: {INSTALL[engine]})")
    dirs = search_dirs()
    model = kokoro_voices.find_model(engine, voice, dirs)
    if model is None and offline():
        raise ScenarioError(f"{where}: {engine} model files not found in "
                            f"{', '.join(str(kokoro_voices.model_dir(engine, d)) for d in dirs)} "
                            f"(run: annai voices --get {engine})")
    if model is None and not fetch:
        return replace(preset, missing=True)
    if model is None:
        try:
            get([preset.get_name], download_dir(), out or Progress(sys.stderr), hint=False)
        except VoiceError as exc:
            raise VoiceDownloadError(f"{where}: cannot download {preset.spec}: {exc}") from None
        model = kokoro_voices.find_model(engine, voice, dirs)
        if model is None:
            raise ScenarioError(f"{where}: {preset.spec} was downloaded to {download_dir()} "
                                f"but is not found there")
    return replace(preset, model=model, missing=False)


# --- speakers --------------------------------------------------------------------------------

MAX_SPEAKERS = 10_000  # num_speakers comes from a downloaded json: never trust it unbounded


def speaker_count(config: dict[str, Any]) -> int:
    """``num_speakers`` (1 when absent or bad), at most ``MAX_SPEAKERS``."""
    count = config.get("num_speakers")
    count = count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1
    return min(count, MAX_SPEAKERS)


def _speaker_map(config: dict[str, Any]) -> dict[str, int]:
    """``speaker_id_map``'s names whose id is a valid speaker id."""
    count, named = speaker_count(config), config.get("speaker_id_map")
    if not isinstance(named, dict):
        return {}
    return {str(name): sid for name, sid in named.items()
            if isinstance(sid, int) and not isinstance(sid, bool) and 0 <= sid < count}


def speakers(config: dict[str, Any], limit: int) -> list[tuple[int, str]]:
    """A voice's first ``limit`` speakers as (id, name), by id: ``speaker_id_map``'s names,
    else bare ids. A single-speaker voice has one, ``(0, "")``."""
    shown = min(speaker_count(config), limit)
    by_id: dict[int, str] = {}
    for name, sid in _speaker_map(config).items():
        if sid < shown:
            by_id.setdefault(sid, name)
    return [(i, by_id.get(i, "")) for i in range(shown)]


def _speaker_list(config: dict[str, Any], limit: int) -> str:
    found = speakers(config, limit)
    shown = ", ".join(f"{i} {clean(name, 60)}".rstrip() for i, name in found)
    more = speaker_count(config) - len(found)
    return shown + (f" (and {more} more)" if more > 0 else "")


def _with_speaker(preset: TtsPreset) -> TtsPreset:
    """The resolved voice's speaker id (a name in ``speaker_id_map`` wins over an id that
    looks the same), checked against its json, and the json checked against the model."""
    where = "audio: key 'tts'"
    assert preset.model is not None and preset.config is not None
    config = _config(preset.model)
    count = speaker_count(config)
    if count > 1:
        inputs = onnx_inputs(preset.model)
        if inputs is not None and "sid" not in inputs:
            raise ScenarioError(
                f"{where}: {preset.config} says num_speakers is {count}, but {preset.model} "
                f"has no 'sid' input (it is a single-speaker model); set \"num_speakers\": 1 "
                f"in {preset.config.name}")
    want = preset.speaker
    if want is None:
        return replace(preset, speaker_id=0 if count > 1 else None)
    names = _speaker_map(config)  # looked up directly: never a list of every speaker
    if want in names:
        sid = names[want]
    elif want.isdigit() and want.isascii():
        sid = int(want)
        if sid >= count:
            ids = "id 0" if count == 1 else f"ids 0-{count - 1}"
            raise ScenarioError(
                f"{where}: speaker {sid} is out of range: {preset.spec} has {count} "
                f"speaker{'s' * (count != 1)} ({ids})"
                + (f": {_speaker_list(config, SHOW_SPEAKERS)}" if count > 1 else ""))
    else:
        raise ScenarioError(f"{where}: unknown speaker {clean(want)!r} for {preset.spec}; its {count} "
                            f"speaker{'s' * (count != 1)}: {_speaker_list(config, SHOW_SPEAKERS)}")
    return replace(preset, speaker_id=sid if count > 1 else None)


# --- onnx graph inputs (a minimal protobuf reader) -------------------------------------------

def _varint(f) -> int:
    shift = result = 0
    while True:
        b = f.read(1)
        if not b:
            raise EOFError
        result |= (b[0] & 0x7F) << shift
        if not b[0] & 0x80:
            return result
        shift += 7
        if shift > 63:
            raise ValueError("bad varint")


ONNX_FIELDS = 100_000  # fields the onnx reader visits before it gives up (real models: ~1000)
ONNX_NAME = 4096  # bytes: a longer graph input name means "not a model we judge"


def _fields(f, end: int, budget: list[int]):
    """``(field number, start, length)`` of each length-delimited field up to ``end``; the
    others are skipped, and so are payloads the caller does not read (weights are seeked
    past, never read)."""
    while f.tell() < end:
        budget[0] -= 1
        if budget[0] < 0:
            raise ValueError("too many fields")
        key = _varint(f)
        number, wire = key >> 3, key & 7
        if wire == 0:
            _varint(f)
        elif wire in (1, 5):
            f.seek(8 if wire == 1 else 4, os.SEEK_CUR)
        elif wire == 2:
            length = _varint(f)
            start = f.tell()
            if start + length > end:
                raise EOFError
            yield number, start, length
            f.seek(start + length)
        else:
            raise ValueError(f"wire type {wire}")


def onnx_inputs(model: Path) -> list[str] | None:
    """The names of an ONNX model's graph inputs (``ModelProto.graph`` = 7,
    ``GraphProto.input`` = 11, ``ValueInfoProto.name`` = 1), or None when the file cannot be
    read as one. Reads a few KB and seeks past the rest, so a 100 MB model takes
    milliseconds; annai needs no onnx runtime for this. Bounded: at most ``ONNX_FIELDS``
    fields visited and ``ONNX_NAME`` bytes per name, else None (not judged)."""
    budget = [ONNX_FIELDS]
    try:
        with model.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(0)
            for number, start, length in _fields(f, size, budget):
                if number != 7:
                    continue
                names = []
                for gnum, gstart, glen in _fields(f, start + length, budget):
                    if gnum != 11:
                        continue
                    for vnum, vstart, vlen in _fields(f, gstart + glen, budget):
                        if vnum == 1:
                            if vlen > ONNX_NAME:
                                return None
                            f.seek(vstart)
                            names.append(f.read(vlen).decode())
                            break
                    f.seek(gstart + glen)
                return names
    except (OSError, EOFError, ValueError, UnicodeDecodeError):
        return None
    return None


# --- listing ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class VoiceInfo:
    name: str
    language: str
    quality: str
    size: int  # bytes of the .onnx
    where: str  # its dir, relative to the search dir ("." at the top)
    speakers: int = 1
    licence: str = ""  # hub voices: from <slug>.source.json


MAX_JSON = 10_000_000  # bytes: a larger .onnx.json is treated as unreadable


def _config(onnx: Path) -> dict[str, Any]:
    path = onnx.with_name(onnx.name + ".json")
    try:
        if path.stat().st_size > MAX_JSON:
            return {}
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _info(onnx: Path, root: Path, hub: bool = False) -> VoiceInfo:
    """What the listing shows of one voice (text from its json, cleaned)."""
    stem = onnx.name[:-len(".onnx")]
    data = _config(onnx)
    lang, audio = data.get("language"), data.get("audio")
    lang = lang if isinstance(lang, dict) else {}
    audio = audio if isinstance(audio, dict) else {}
    parts = stem.split("-")
    licence = ""
    if hub:
        from annai.piperhub import source  # it imports this module
        licence = clean(source(onnx).get("license"), 60) or "not specified"
    return VoiceInfo(
        name=stem,
        language=clean(lang.get("code") or ("?" if hub else parts[0]), 20),
        quality=clean(audio.get("quality") or (parts[-1] if len(parts) > 2 and not hub else "?"), 20),
        size=onnx.stat().st_size,
        where=onnx.parent.relative_to(root).as_posix(),
        speakers=speaker_count(data),
        licence=licence)


def installed_voices(root: Path) -> list[VoiceInfo]:
    """Every complete piper voice under ``root`` (not ``root/hub``), in the order
    ``find_voice`` meets them."""
    found = []
    if not root.is_dir():
        return found
    for here, files in _walk(root):
        for name in files:
            onnx = here / name
            if name.endswith(".onnx") and _complete(onnx):
                found.append(_info(onnx, root))
    return found


def hub_voices(root: Path) -> list[VoiceInfo]:
    """Every complete PiperHub voice in ``root/hub``, by slug."""
    hub = root / HUB
    if not hub.is_dir():
        return []
    return [_info(onnx, hub, hub=True) for onnx in sorted(hub.glob("*.onnx")) if _complete(onnx)]


def espeak_voices() -> str | None:
    """``espeak-ng --voices`` as printed, or None without espeak-ng (or when it fails)."""
    if shutil.which("espeak-ng") is None:
        return None
    try:
        done = subprocess.run(["espeak-ng", "--voices"], capture_output=True, text=True,
                              timeout=30, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def megabytes(size: int) -> str:
    return f"{size / 1e6:.1f} MB"


def _rows(echo: Callable[[str], None], rows: list[tuple[VoiceInfo, str]]) -> None:
    width = max((len(v.name) for v, _ in rows), default=0)
    for v, tail in rows:
        echo(f"    {v.name:<{width}}  {v.language:<6} {v.quality:<7} {v.speakers:>4} spk "
             f"{megabytes(v.size):>9}  {tail}".rstrip())


def report(echo: Callable[[str], None]) -> None:
    """What ``annai voices`` prints: engines, piper voices per search dir, PiperHub voices,
    espeak-ng voices."""
    echo("Engines:")
    for engine in ENGINES:
        path = shutil.which(engine)
        state = f"installed ({path})" if path else f"not found (install it: {INSTALL[engine]})"
        echo(f"  {engine:<10} {state}")
    for engine in KOKORO:
        state = ("installed" if kokoro_installed(engine)
                 else f"not installed (install it: {INSTALL[engine]})")
        echo(f"  {engine:<12} {state}")
    echo("")
    echo("Piper voices (audio.tts: piper:<name>[@<speaker>]), searched in this order:")
    mine = {Path(d).expanduser() for d in os.environ.get("ANNAI_VOICES", "").split(os.pathsep) if d}
    total = 0
    seen: set[str] = set()  # names found in an earlier place: later copies are shadowed
    for root in search_dirs():
        note = " (ANNAI_VOICES)" if root in mine else ""
        if not root.is_dir():
            echo(f"  {root}{note}: not found")
            continue
        found = installed_voices(root)  # in find_voice's order: the first copy wins
        total += len(found)
        echo(f"  {root}{note}: {len(found)} voice{'s' * (len(found) != 1)}")
        rows = []
        for v in found:
            rows.append((v, v.name in seen))
            seen.add(v.name)
        _rows(echo, [(v, f"{v.where}{'  (shadowed)' * shadowed}")
                     for v, shadowed in sorted(rows, key=lambda r: r[0].name)])
    if not total:
        echo("  No piper voices found.")
    echo("")
    echo("PiperHub voices (audio.tts: hub:<slug>[@<speaker>]), in each dir's hub/:")
    hubs = 0
    seen = set()
    for root in search_dirs():
        found = hub_voices(root)
        if not found:
            continue
        hubs += len(found)
        echo(f"  {root / HUB}: {len(found)} voice{'s' * (len(found) != 1)}")
        _rows(echo, [(v, f"{v.licence}{'  (shadowed)' * (v.name in seen)}") for v in found])
        seen.update(v.name for v in found)
    if not hubs:
        echo("  None. Browse https://piperhub.org, then: annai voices --get hub:<slug>")
    for engine in KOKORO:
        echo("")
        _kokoro_report(engine, echo)
    echo("")
    echo(f"annai voices --get NAME (or hub:SLUG) downloads to {download_dir()}; "
         f"annai voices NAME shows one voice")
    listing = espeak_voices()
    if listing is not None:
        echo("")
        echo("espeak-ng voices (audio.tts: espeak-ng:<name>, the Language column):")
        for line in listing.rstrip("\n").splitlines():
            echo(f"  {line}")


def _kokoro_report(engine: str, echo: Callable[[str], None]) -> None:
    """One Kokoro engine: where its model files are, and the voices by language."""
    echo(f"Kokoro, engine {engine} (audio.tts: {engine}:<voice>):")
    found = next((kokoro_voices.model_dir(engine, d) for d in search_dirs()
                  if all((kokoro_voices.model_dir(engine, d) / f.name).is_file()
                         for f in kokoro_voices.MODEL_FILES[engine])), None)
    echo(f"  model files: {found if found else f'not downloaded (annai voices --get {engine})'}")
    for letter, language in kokoro_voices.LANG_NAME.items():
        names = [v for v in kokoro_voices.VOICES if v[0] == letter]
        echo(f"  {language}: {', '.join(names)}")


SHOW_DETAIL_SPEAKERS = 50  # speakers listed by annai voices NAME


def details(name: str, echo: Callable[[str], None]) -> None:
    """``annai voices NAME``: one installed voice (``NAME``, ``piper:NAME`` or ``hub:SLUG``;
    an ``@speaker`` is ignored): where it is, language, quality, licence (hub) and speakers.
    Raises VoiceError when it is not installed, ValueError when it is not a voice name."""
    kind, sep, voice = name.partition(":")
    if not sep:
        kind, voice = "piper", name
    voice = voice.split("@", 1)[0]
    if kind not in ("piper", "hub") or not voice or (kind == "hub" and not SLUG.fullmatch(voice)):
        raise ValueError(f"not a voice: {name!r} (NAME, piper:NAME or hub:SLUG)")
    hub = kind == "hub"
    shown = f"hub:{voice}" if hub else f"piper:{voice}"
    dirs = search_dirs()
    model = find_hub(voice, dirs) if hub else find_voice(voice, dirs)
    if model is None:
        raise VoiceError(f"voice {shown} is not installed "
                         f"(run: annai voices --get {'hub:' if hub else ''}{voice})")
    root = model.parent
    info = _info(model, root, hub=hub)
    echo(shown)
    echo(f"  path      {model}")
    echo(f"  language  {info.language}")
    echo(f"  quality   {info.quality}")
    echo(f"  size      {megabytes(info.size)}")
    if hub:
        from annai.piperhub import page
        echo(f"  licence   {info.licence}")
        echo(f"  page      {page(voice)}")
    config = _config(model)
    count = speaker_count(config)
    echo(f"  speakers  {count}")
    if count > 1:
        found = speakers(config, SHOW_DETAIL_SPEAKERS)
        width = len(str(found[-1][0]))
        for sid, who in found:
            echo(f"    {sid:>{width}}  {clean(who, 60)}".rstrip())
        if count > SHOW_DETAIL_SPEAKERS:
            echo(f"    (the first {SHOW_DETAIL_SPEAKERS} of {count})")


# --- download (annai voices --get) ----------------------------------------------------------

class VoiceError(Exception):
    """A download failed: unknown name, unreachable server, bad checksum."""


class VoiceDownloadError(ScenarioError):
    """A voice needed at load could not be downloaded: a build error (exit 1), not a bad
    scenario (exit 2)."""


CHUNK = 1 << 20  # bytes per read
_AGENT = {"User-Agent": "annai"}


# Where a download may be redirected: Hugging Face (huggingface.co redirects LFS/xet files to
# its CDN, e.g. us.aws.cdn.hf.co or cas-bridge.xethub.hf.co, and small files to
# huggingface.co/api/resolve-cache/...) and GitHub's raw host (the PiperHub catalog).
# Kokoro's ONNX files are GitHub release assets (github.com redirects to one of its asset hosts).
EXACT_HOSTS = ("raw.githubusercontent.com", "github.com", "objects.githubusercontent.com",
               "release-assets.githubusercontent.com")
REDIRECT_HOSTS = ("huggingface.co", "hf.co", *EXACT_HOSTS)


def allowed_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == h or (h not in EXACT_HOSTS and host.endswith("." + h))
               for h in REDIRECT_HOSTS)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an https URL on an allowed host (``REDIRECT_HOSTS``)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https":
            raise urllib.error.URLError(f"refusing a redirect to a non-https URL: {clean(newurl)}")
        if target.username is not None or not allowed_host(target.hostname or ""):
            raise urllib.error.URLError(f"refusing a redirect to {clean(newurl)}: not an allowed "
                                        f"host ({', '.join(REDIRECT_HOSTS)})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnly)
# What a failed fetch can raise: network and file errors, a broken HTTP exchange, and a bad
# number (Content-Length, size_bytes) or bad JSON.
_FETCH_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException, ValueError)


def _open(url: str):
    return _OPENER.open(urllib.request.Request(url, headers=_AGENT), timeout=60)


def _why(exc: BaseException) -> str:
    return clean(str(getattr(exc, "reason", None) or exc)) or type(exc).__name__


class Progress:
    """Where a download reports: whole lines, and one line per file, redrawn in place on a
    terminal and printed once, when the file is done, anywhere else."""

    def __init__(self, stream: TextIO):
        self.stream = stream
        try:
            self.live = stream.isatty()
        except (AttributeError, ValueError):
            self.live = False

    def line(self, text: str) -> None:
        self.stream.write(text + "\n")
        self.stream.flush()

    def update(self, text: str) -> None:
        if self.live:
            self.stream.write("\r\x1b[K" + text)
            self.stream.flush()

    def done(self, text: str) -> None:
        self.stream.write(("\r\x1b[K" if self.live else "") + text + "\n")
        self.stream.flush()


def fetch_file(url: str, dest: Path, size: int | None, check: Callable[[Path], str],
               out: Progress) -> None:
    """Stream ``url`` to a hidden temp file in ``dest``'s dir, check its length (against
    Content-Length and ``size``), then ``check`` it (raises VoiceError; returns what it
    verified, for the progress line) and rename it into place. Nothing is left behind on
    failure."""
    part: Path | None = None
    done = 0
    try:
        try:
            fd, name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
        except OSError as exc:
            raise VoiceError(f"cannot write {dest.parent}: {exc.strerror or exc}") from None
        part = Path(name)
        with os.fdopen(fd, "wb") as f, _open(url) as response:
            header = response.headers.get("Content-Length")
            announced = int(header) if header is not None else None
            total = size or announced or 0
            for block in iter(lambda: response.read(CHUNK), b""):
                f.write(block)
                done += len(block)
                if total and done > total:  # never more than announced: no filling the disk
                    raise VoiceError(f"{dest.name}: larger than the {total} bytes announced")
                of = f" / {megabytes(total)}" if total else ""
                out.update(f"  {dest.name}  {megabytes(done)}{of}")
        for want in (announced, size):
            if want is not None and done != want:
                raise VoiceError(f"{dest.name}: incomplete download ({done} of {want} bytes)")
        verified = check(part)
        os.replace(part, dest)
        out.done(f"  {dest.name}  {megabytes(done)}  {verified}")
    except http.client.IncompleteRead as exc:
        raise VoiceError(f"{dest.name}: incomplete download ({done + len(exc.partial)} bytes, "
                         f"then the connection closed)") from None
    except _FETCH_ERRORS as exc:
        raise VoiceError(f"cannot fetch {clean(url)}: {_why(exc)}") from None
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


def make_dir(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise VoiceError(f"cannot write {path}: {exc.strerror or exc}") from None


# piper voices: rhasspy/piper-voices on Hugging Face, checked by its voices.json's md5s

def fetch_catalog() -> dict[str, Any]:
    """``voices.json`` from the piper-voices repo: voice name -> its files, sizes and md5s."""
    url = VOICES_URL + "voices.json"
    try:
        with _open(url) as response:
            data = json.loads(response.read())
    except _FETCH_ERRORS as exc:
        raise VoiceError(f"cannot fetch {url}: {_why(exc)}") from None
    if not isinstance(data, dict):
        raise VoiceError(f"cannot fetch {url}: not a voice catalog")
    return data


def _lookup(catalog: dict[str, Any], name: str) -> dict[str, Any] | None:
    if isinstance(catalog.get(name), dict):
        return catalog[name]
    for entry in catalog.values():  # an old name kept as an alias
        if isinstance(entry, dict) and name in (entry.get("aliases") or []):
            return entry
    return None


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _md5_check(name: str, md5: str) -> Callable[[Path], str]:
    def check(part: Path) -> str:
        got = _md5(part)
        if got != md5:
            raise VoiceError(f"{name}: md5 mismatch (got {got}, want {md5})")
        return "md5 ok"
    return check


PiperPlan = tuple[str, dict[str, Any], list[tuple[str, dict[str, Any]]]]


def plan_piper(names: list[str]) -> list[PiperPlan]:
    """Each named voice's catalog entry and the files to fetch (``.onnx`` first, then its
    ``.onnx.json``), every name checked before anything is written."""
    if not names:
        return []
    catalog = fetch_catalog()
    plans = []
    for name in names:
        entry = _lookup(catalog, name)
        if entry is None:
            close = difflib.get_close_matches(name, list(catalog), n=5, cutoff=0.6)
            hint = f"; did you mean {', '.join(clean(c) for c in close)}?" if close else ""
            raise VoiceError(f"unknown piper voice {name!r}{hint} "
                             f"(the list: {VOICES_URL}voices.json)")
        files = entry.get("files")
        files = files if isinstance(files, dict) else {}
        # the model first, then its config: a voice is found only once both are in place
        wanted = sorted((rel for rel in files if rel.endswith((".onnx", ".onnx.json"))),
                        key=lambda rel: rel.endswith(".json"))
        if not any(rel.endswith(".onnx") for rel in wanted):
            raise VoiceError(f"{name}: the catalog lists no .onnx file")
        metas = []
        for rel in wanted:
            meta = files[rel] if isinstance(files[rel], dict) else {}
            if not isinstance(meta.get("md5_digest"), str) or not meta["md5_digest"]:
                raise VoiceError(f"{name}: the catalog lists no md5 for {clean(rel)}")
            metas.append((rel, meta))
        for rel in wanted:  # the local name is the path's last part: printable, or refused
            base = rel.rsplit("/", 1)[-1]
            if clean(base) != base or base in (".onnx", ".onnx.json"):
                raise VoiceError(f"{name}: bad file name in the catalog: {clean(rel)!r}")
        plans.append((name, entry, metas))
    return plans


def get_piper(plans: list[PiperPlan], dest_dir: Path, out: Progress,
              hint: bool = True) -> list[Path]:
    """Download planned piper voices flat into ``dest_dir``; a file already there with the
    right md5 is kept. Returns the ``.onnx`` paths."""
    got = []
    for name, entry, metas in plans:
        out.line(f"{name} -> {dest_dir}")
        for rel, meta in metas:
            dest = dest_dir / rel.rsplit("/", 1)[-1]
            md5 = meta["md5_digest"]
            if dest.is_file() and _md5(dest) == md5:
                out.line(f"  {dest.name}  already present")
            else:
                size = meta.get("size_bytes")
                fetch_file(VOICES_URL + urllib.parse.quote(rel), dest,
                           int(size) if size is not None else None,
                           _md5_check(dest.name, md5), out)
            if rel.endswith(".onnx"):
                got.append(dest)
        if hint:
            out.line(f"  use it with  audio.tts: piper:{clean(entry.get('key') or name)}")
    return got


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _sha256_check(name: str, sha256: str | None) -> Callable[[Path], str]:
    def check(part: Path) -> str:
        if sha256 is None:
            return "complete"
        got = _sha256(part)
        if got != sha256:
            raise VoiceError(f"{name}: sha256 mismatch (got {got}, want {sha256})")
        return "sha256 ok"
    return check


def get_kokoro(engine: str, dest_dir: Path, out: Progress) -> Path:
    """Download a Kokoro engine's model files into ``dest_dir/<engine>`` (sha256-checked
    where one is pinned; a file already there that passes its check is kept). Returns the
    model dir."""
    here = kokoro_voices.model_dir(engine, dest_dir)
    out.line(f"{engine} -> {here}")
    for item in kokoro_voices.download_files(engine):
        dest = here / item.name
        check = _sha256_check(item.name, item.sha256)
        if dest.is_file() and item.size is not None and dest.stat().st_size == item.size:
            try:
                check(dest)
            except VoiceError:
                pass
            else:
                out.line(f"  {item.name}  already present")
                continue
        elif dest.is_file() and item.size is None:
            out.line(f"  {item.name}  already present")
            continue
        make_dir(dest.parent)
        fetch_file(item.url, dest, item.size, check, out)
    return here


def get(names: list[str], dest_dir: Path, out: Progress, hint: bool = True) -> list[Path]:
    """``annai voices --get``: piper voices (``NAME`` or ``piper:NAME``) into ``dest_dir``,
    PiperHub voices (``hub:SLUG``) into ``dest_dir/hub``, Kokoro model files (``kokoro`` or
    ``kokoro-torch``) into ``dest_dir/<engine>``; an ``@speaker`` is ignored. Every
    name is checked (catalogs, and for hub voices Hugging Face's checksums) before anything
    is written. Returns the ``.onnx`` paths (a Kokoro engine's model dir)."""
    from annai import piperhub  # it imports this module

    if offline():
        raise VoiceError("ANNAI_OFFLINE is set: not downloading anything")
    piper, hub, kokoro = [], [], []
    for raw in names:
        if raw in KOKORO:
            if raw not in kokoro:
                kokoro.append(raw)
            continue
        kind, sep, name = raw.partition(":")
        if not sep:
            kind, name = "piper", raw
        name = name.split("@", 1)[0]
        if kind == "piper" and name:
            piper.append(name)
        elif kind == "hub" and SLUG.fullmatch(name):
            hub.append(name)
        else:
            raise VoiceError(f"not a voice: {raw!r} (NAME, piper:NAME or hub:SLUG)")
    piper_plans = plan_piper(piper)
    hub_plans = piperhub.plan(hub, out.line)
    make_dir(dest_dir)
    got = get_piper(piper_plans, dest_dir, out, hint)
    if hub_plans:
        make_dir(dest_dir / HUB)
        got += piperhub.get(hub_plans, dest_dir / HUB, out, hint)
    for engine in kokoro:
        got.append(get_kokoro(engine, dest_dir, out))
    return got

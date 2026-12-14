"""TTS presets and piper voices.

``audio.tts`` may be a preset instead of an argv list: ``piper:<voice>``, ``espeak-ng`` or
``espeak-ng:<voice>``. A piper ``<voice>`` is a name looked up in the voice dirs
(``search_dirs``) or a path to a ``.onnx`` (relative to the file that names it). A preset is
resolved (voice found, engine on PATH) at load, and only when captions are spoken.

``annai voices --get`` downloads piper voices from Hugging Face: the only network access in
annai, and only when the user runs that command."""

import difflib
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from annai.models import ScenarioError

ENGINES = ("piper", "espeak-ng")
SYSTEM_DIRS = (Path("/usr/local/share/piper-voices"), Path("/usr/share/piper-voices"))
VOICES_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
INSTALL = {"piper": "uv tool install piper-tts",
           "espeak-ng": "install espeak-ng with your package manager"}
_PRESETS = "piper:<voice>, espeak-ng, espeak-ng:<voice>"


@dataclass(frozen=True)
class TtsPreset:
    """A preset as written (``spec``), parsed. ``path`` is a piper voice named by path
    (resolved against the file that names it); ``model`` the ``.onnx`` found at load."""
    spec: str
    engine: str
    voice: str | None
    path: Path | None = None
    model: Path | None = None

    def __str__(self) -> str:
        return self.spec

    @property
    def config(self) -> Path | None:
        """The resolved voice's ``.onnx.json`` (piper only)."""
        return self.model.with_name(self.model.name + ".json") if self.model else None

    def argv(self) -> tuple[str, ...]:
        """The command the preset stands for. A piper preset must be resolved first."""
        if self.engine == "espeak-ng":
            voice = ("-v", self.voice) if self.voice else ()
            return ("espeak-ng", *voice, "-w", "{out}", "--stdin")
        if self.model is None:
            raise ValueError(f"{self.spec}: the voice is not resolved")
        return ("piper", "--model", str(self.model), "--output_file", "{out}")

    def onnx_size(self) -> int | None:
        """The resolved ``.onnx``'s size in bytes (-1 if unreadable), None unresolved. Its
        size, not its hash: hashing a 60 MB model on every status call would be slow."""
        if self.model is None:
            return None
        try:
            return self.model.stat().st_size
        except OSError:
            return -1

    def fingerprint(self) -> "str | list[str | int]":
        """The preset's fingerprint input (the ``.onnx.json`` bytes are hashed as a file):
        the string as written, plus the ``.onnx`` size once resolved."""
        size = self.onnx_size()
        return self.spec if size is None else [self.spec, size]

    def ident(self) -> list[str]:
        """What names the spoken wavs in the voice cache: the preset as written, the digest
        of the voice's ``.onnx.json`` and the ``.onnx`` size, never a machine's path."""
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
    ok = (engine in ENGINES and (voice if sep else engine == "espeak-ng")
          and not any(c.isspace() for c in spec))
    if not ok:
        raise ScenarioError(f"key {dotted!r}: must be an argv list or a preset ({_PRESETS}), "
                            f"got {value!r}")
    path = None
    if engine == "piper" and (voice.endswith(".onnx") or "/" in voice or os.sep in voice):
        path = (base / Path(voice).expanduser()).resolve()
    return TtsPreset(spec=spec, engine=engine, voice=voice or None, path=path)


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
    """``(dir, sorted file names)`` under ``root``, top-down, sorted, symlinks followed once."""
    seen: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        real = os.path.realpath(dirpath)
        if real in seen:
            dirnames[:] = []
            continue
        seen.add(real)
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


def resolve_preset(preset: TtsPreset) -> TtsPreset:
    """The engine must be on PATH; a piper voice must be found. Raises ScenarioError."""
    where = "audio: key 'tts'"
    if shutil.which(preset.engine) is None:
        raise ScenarioError(f"{where}: {preset.engine!r} not found on PATH "
                            f"(install it: {INSTALL[preset.engine]})")
    if preset.engine != "piper":
        return preset
    if preset.path is not None:
        for need in (preset.path, preset.path.with_name(preset.path.name + ".json")):
            if not need.is_file():
                raise ScenarioError(f"{where}: piper voice file not found: {need}")
        return replace(preset, model=preset.path)
    assert preset.voice is not None  # parse_preset: a piper preset always names a voice
    dirs = search_dirs()
    model = find_voice(preset.voice, dirs)
    if model is None:
        raise ScenarioError(f"{where}: piper voice {preset.voice!r} not found in "
                            f"{', '.join(str(d) for d in dirs)} (run: annai voices)")
    return replace(preset, model=model)


# --- listing ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class VoiceInfo:
    name: str
    language: str
    quality: str
    size: int  # bytes of the .onnx
    where: str  # its dir, relative to the search dir ("." at the top)


def _config(onnx: Path) -> dict[str, Any]:
    try:
        data = json.loads(onnx.with_name(onnx.name + ".json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed_voices(root: Path) -> list[VoiceInfo]:
    """Every complete piper voice under ``root``, in the order ``find_voice`` meets them."""
    found = []
    if not root.is_dir():
        return found
    for here, files in _walk(root):
        for name in files:
            onnx = here / name
            if not name.endswith(".onnx") or not _complete(onnx):
                continue
            stem = name[:-len(".onnx")]
            data = _config(onnx)
            lang, audio = data.get("language"), data.get("audio")
            lang = lang if isinstance(lang, dict) else {}
            audio = audio if isinstance(audio, dict) else {}
            parts = stem.split("-")
            found.append(VoiceInfo(
                name=stem,
                language=str(lang.get("code") or parts[0]),
                quality=str(audio.get("quality") or (parts[-1] if len(parts) > 2 else "?")),
                size=onnx.stat().st_size,
                where=here.relative_to(root).as_posix()))
    return found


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


def report(echo: Callable[[str], None]) -> None:
    """What ``annai voices`` prints: engines, piper voices per search dir, espeak-ng voices."""
    echo("Engines:")
    for engine in ENGINES:
        path = shutil.which(engine)
        state = f"installed ({path})" if path else f"not found (install it: {INSTALL[engine]})"
        echo(f"  {engine:<10} {state}")
    echo("")
    echo("Piper voices (audio.tts: piper:<name>), searched in this order:")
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
        width = max((len(v.name) for v in found), default=0)
        for v, shadowed in sorted(rows, key=lambda r: r[0].name):  # stable: copies keep order
            echo(f"    {v.name:<{width}}  {v.language:<6} {v.quality:<7} "
                 f"{megabytes(v.size):>9}  {v.where}{'  (shadowed)' * shadowed}".rstrip())
    if not total:
        echo("  No piper voices found.")
    echo(f"annai voices --get NAME downloads to {download_dir()}")
    listing = espeak_voices()
    if listing is not None:
        echo("")
        echo("espeak-ng voices (audio.tts: espeak-ng:<name>, the Language column):")
        for line in listing.rstrip("\n").splitlines():
            echo(f"  {line}")


# --- download (annai voices --get: the only network access in annai) --------------------------

class VoiceError(Exception):
    """A download failed: unknown name, unreachable server, bad checksum."""


CHUNK = 1 << 20  # bytes per read
_AGENT = {"User-Agent": "annai"}


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an https URL (Hugging Face sends downloads to its https CDN)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.URLError(f"refusing a redirect to a non-https URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnly)
# What a failed fetch can raise: network and file errors, a broken HTTP exchange, and a bad
# number (Content-Length, size_bytes) or bad JSON.
_FETCH_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException, ValueError)


def _open(url: str):
    return _OPENER.open(urllib.request.Request(url, headers=_AGENT), timeout=60)


def _why(exc: BaseException) -> str:
    return str(getattr(exc, "reason", None) or exc) or type(exc).__name__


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


def _fetch(rel: str, dest: Path, size: Any, md5: str, echo: Callable[[str], None]) -> None:
    """Stream ``VOICES_URL + rel`` to a hidden temp file in ``dest``'s dir, check its length
    (Content-Length and the catalog's size) and md5, then rename it into place. Nothing is
    left behind on failure."""
    url = VOICES_URL + urllib.parse.quote(rel)
    part: Path | None = None
    h, done, shown = hashlib.md5(), 0, -1
    try:
        try:
            fd, name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
        except OSError as exc:
            raise VoiceError(f"cannot write {dest.parent}: {exc.strerror or exc}") from None
        part = Path(name)
        with os.fdopen(fd, "wb") as out, _open(url) as response:
            header = response.headers.get("Content-Length")
            announced = int(header) if header is not None else None
            expected = int(size) if size is not None else None
            total = expected or announced or 0
            for block in iter(lambda: response.read(CHUNK), b""):
                out.write(block)
                h.update(block)
                done += len(block)
                step = done * 10 // total if total else -1
                if step != shown and total:  # every 10%
                    shown = step
                    echo(f"  {dest.name}  {megabytes(done)} / {megabytes(total)}")
        for want in (announced, expected):
            if want is not None and done != want:
                raise VoiceError(f"{dest.name}: incomplete download ({done} of {want} bytes)")
        if h.hexdigest() != md5:
            raise VoiceError(f"{dest.name}: md5 mismatch (got {h.hexdigest()}, want {md5})")
        os.replace(part, dest)
    except http.client.IncompleteRead as exc:
        raise VoiceError(f"{dest.name}: incomplete download ({done + len(exc.partial)} bytes, "
                         f"then the connection closed)") from None
    except _FETCH_ERRORS as exc:
        raise VoiceError(f"cannot fetch {url}: {_why(exc)}") from None
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


def download(names: list[str], dest_dir: Path, echo: Callable[[str], None]) -> list[Path]:
    """Download each named voice's ``.onnx`` and ``.onnx.json`` into ``dest_dir`` (flat).
    Every name is checked against the catalog before anything is written; a file already
    there with the right md5 is kept. Returns the ``.onnx`` paths."""
    catalog = fetch_catalog()
    entries: dict[str, tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]] = {}
    for name in names:
        entry = _lookup(catalog, name)
        if entry is None:
            close = difflib.get_close_matches(name, list(catalog), n=5, cutoff=0.6)
            hint = f"; did you mean {', '.join(close)}?" if close else ""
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
                raise VoiceError(f"{name}: the catalog lists no md5 for {rel}")
            metas.append((rel, meta))
        entries[name] = (entry, metas)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise VoiceError(f"cannot write {dest_dir}: {exc.strerror or exc}") from None
    got = []
    for name, (entry, metas) in entries.items():
        echo(f"{name} -> {dest_dir}")
        for rel, meta in metas:
            dest = dest_dir / rel.rsplit("/", 1)[-1]
            md5 = meta["md5_digest"]
            if dest.is_file() and _md5(dest) == md5:
                echo(f"  {dest.name}  already present")
            else:
                _fetch(rel, dest, meta.get("size_bytes"), md5, echo)
            if rel.endswith(".onnx"):
                got.append(dest)
        echo(f"  use it with  audio.tts: piper:{entry.get('key') or name}")
    return got

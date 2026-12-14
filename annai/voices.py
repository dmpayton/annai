"""TTS presets and piper voices.

``audio.tts`` may be a preset instead of an argv list: ``piper:<voice>``, ``espeak-ng`` or
``espeak-ng:<voice>``. A piper ``<voice>`` is a name looked up in the voice dirs
(``search_dirs``) or a path to a ``.onnx`` (relative to the file that names it). A preset is
resolved (voice found, engine on PATH) at load, and only when captions are spoken.

``annai voices --get`` downloads piper voices from Hugging Face: the only network access in
annai, and only when the user runs that command."""

import difflib
import hashlib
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

    def ident(self) -> list[str]:
        """What names the spoken wavs in the voice cache: the preset as written and the
        digest of the voice's ``.onnx.json``, never a machine's path."""
        digest = ""
        if self.config is not None:
            try:
                digest = hashlib.sha256(self.config.read_bytes()).hexdigest()
            except OSError:
                digest = "missing"
        return ["preset", self.spec, digest]


def parse_preset(value: str, dotted: str, base: Path) -> TtsPreset:
    spec = value.strip()
    engine, sep, voice = spec.partition(":")
    voice = voice.strip()
    ok = engine in ENGINES and (voice if sep else engine == "espeak-ng") and " " not in spec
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
    dirs = search_dirs()
    model = find_voice(preset.voice, dirs)
    if model is None:
        raise ScenarioError(f"{where}: piper voice {preset.voice!r} not found in "
                            f"{', '.join(str(d) for d in dirs)} (run: annai voices)")
    return replace(preset, model=model)

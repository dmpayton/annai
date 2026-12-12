"""Concatenate recorded clips into an mp4 with ffmpeg."""

import math
import subprocess
import tempfile
import warnings
from pathlib import Path

from annai.cache import clip_path, read_sidecar, status
from annai.models import Scenario

_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3}


class BuildError(Exception):
    pass


def parse_size(value: str) -> int:
    v = value.strip().upper()
    if v and v[-1] in _UNITS:
        return int(float(v[:-1]) * _UNITS[v[-1]])
    return int(v)


def video_bitrate(max_bytes: int, duration: float) -> int:
    return math.floor(max_bytes * 8 * 0.95 / duration)


def _fmt(x: float) -> str:
    return f"{x:g}"


def concat_list(entries: list[tuple[Path, float]]) -> str:
    lines = []
    for path, trim in entries:
        escaped = str(path).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
        if trim:
            lines.append(f"inpoint {_fmt(trim)}")
    return "\n".join(lines) + "\n"


def ffmpeg_args(list_file: Path, out: Path, *, bitrate: int | None) -> list[str]:
    rate = ["-b:v", str(bitrate)] if bitrate else ["-crf", "23", "-preset", "medium"]
    return [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        *rate, "-an", str(out),
    ]


def build(sc: Scenario, *, strict: bool = False, max_size: int | None = None) -> Path:
    states = status(sc)
    missing = [n for n, s in states.items() if s == "missing"]
    if missing:
        raise BuildError(f"missing scenes (run `annai record`): {', '.join(missing)}")
    stale = [n for n, s in states.items() if s == "stale"]
    if stale:
        msg = f"stale scenes: {', '.join(stale)}"
        if strict:
            raise BuildError(msg)
        warnings.warn(msg, stacklevel=2)

    entries: list[tuple[Path, float]] = []
    total = 0.0
    for name in states:
        side = read_sidecar(sc, name) or {}
        trim = float(side.get("trim_start", 0) or 0)
        total += float(side.get("duration", 0) or 0) - trim
        entries.append((clip_path(sc, name).resolve(), trim))

    bitrate = video_bitrate(max_size, total) if max_size and total > 0 else None
    out = sc.root / "out" / f"{sc.name}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        list_file = Path(tmp) / "clips.txt"
        list_file.write_text(concat_list(entries))
        proc = subprocess.run(
            ffmpeg_args(list_file, out, bitrate=bitrate),
            capture_output=True, text=True,
        )
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-15:])
        raise BuildError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")
    return out

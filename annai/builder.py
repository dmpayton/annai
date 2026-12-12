"""Concatenate recorded clips into an mp4 with ffmpeg."""

import math
import re
import subprocess
import warnings
from pathlib import Path

from annai.cache import clip_path, read_sidecar, status
from annai.models import Scenario

_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3}


class BuildError(Exception):
    pass


_SIZE = re.compile(r"\s*([0-9]+(?:\.[0-9]+)?)\s*([KMG])?\s*", re.IGNORECASE | re.ASCII)


def parse_size(value: str) -> int:
    match = _SIZE.fullmatch(value)
    size = 0
    if match:
        try:
            size = int(float(match.group(1)) * _UNITS.get((match.group(2) or "").upper(), 1))
        except OverflowError:  # float() gave inf
            size = 0
    if size <= 0:
        raise ValueError(f"invalid size '{value}': use e.g. 10M, 500K, 1G or bytes")
    return size


def video_bitrate(max_bytes: int, duration: float) -> int:
    return math.floor(max_bytes * 8 * 0.95 / duration)


def ffmpeg_args(
    entries: list[tuple[Path, float]],
    out: Path,
    *,
    viewport: tuple[int, int],
    bitrate: int | None,
) -> list[str]:
    w, h = viewport
    args = ["ffmpeg", "-y"]
    chains = []
    for i, (path, trim) in enumerate(entries):
        args += ["-i", str(path)]
        head = f"trim=start={trim:.3f}," if trim else ""
        chains.append(
            f"[{i}:v]{head}setpts=PTS-STARTPTS,fps=25,scale={w}:{h},setsar=1[v{i}]"
        )
    inputs = "".join(f"[v{i}]" for i in range(len(entries)))
    chains.append(f"{inputs}concat=n={len(entries)}:v=1:a=0[out]")
    rate = ["-b:v", str(bitrate)] if bitrate else ["-crf", "23", "-preset", "medium"]
    return [
        *args, "-filter_complex", ";".join(chains), "-map", "[out]",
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

    if max_size and total <= 0:
        raise BuildError("cannot apply --max-size: total clip duration is not positive")
    bitrate = video_bitrate(max_size, total) if max_size else None
    out = sc.root / "out" / f"{sc.name}.mp4"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ffmpeg_args(entries, out, viewport=sc.viewport, bitrate=bitrate),
            capture_output=True, text=True,
        )
    except FileNotFoundError:
        raise BuildError("ffmpeg not found on PATH") from None
    except OSError as e:
        raise BuildError(f"cannot run ffmpeg: {e}") from e
    if proc.returncode != 0:
        out.unlink(missing_ok=True)
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-15:])
        raise BuildError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")
    return out

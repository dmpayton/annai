"""Per-scene timeline: what the build overlays on a clip, and when."""

import math
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

TIMELINE_VERSION = 1
FPS = 25  # frames per second of every clip and of the output
TICK = 0.04  # one frame; pointer samples are this far apart during a glide
# Seconds added to ``begin()``'s t0, for a constant bias between logged times and
# the video. The recorder measures where each clip's video starts (its first
# frame; see recorder._VideoOrigin) and shifts the timeline to it. Measured with
# that (calibration browser test, 15 runs, Chromium 1228): a page change caused by
# a logged click shows in the video 0.000 to +0.025 s after the logged time, mean
# +0.014 s -- under half a frame and within the frame quantisation, so no offset.
VIDEO_OFFSET = 0.0
# The tail every scene recorded before timelines logged it: settle 0.5 s + END_TAIL 0.4 s.
OLD_TAIL = 0.9

Box = tuple[float, float, float, float]


class Highlight(BaseModel):
    boxes: list[tuple[float, float, float, float, float]]  # [t, x, y, w, h]
    until: float
    # The element's corner radius in CSS px (the largest corner, clamped to half its short
    # side); None in files written before it was logged: the ring keeps its fixed radius.
    radius: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Timeline(BaseModel):
    version: int = TIMELINE_VERSION
    viewport: tuple[int, int]
    start: float
    end: float
    steps: list[tuple[int, float]]
    captions: list[tuple[float, str]]
    cursor: list[tuple[float, float, float]]
    clicks: list[tuple[float, float, float]]
    highlights: list[Highlight]
    # Seconds the recorder waited after the last step (settle + END_TAIL); None in old files.
    tail: float | None = None
    # The device scale factor the clip was recorded at: its frames are viewport * scale px.
    # Every logged coordinate stays in CSS px; the build multiplies them (compose.scaled).
    scale: int = 1
    # [t, x, y, w, h]: the element each pointer action glides to, logged as the glide starts
    # (zoom targets). Empty in files written before it was logged.
    focus: list[tuple[float, float, float, float, float]] = []
    # The device the clip was filmed on (annai/devices.py). Left out of the file for desktop,
    # so desktop timeline files stay as they were.
    device: Literal["desktop", "phone", "tablet"] = "desktop"


def timeline_tail(tl: Timeline) -> float:
    """The recorded end tail; 0.9 s for timelines written before it was logged."""
    return OLD_TAIL if tl.tail is None else tl.tail


def save_timeline(tl: Timeline, path: Path) -> None:
    path = Path(path)
    tmp = path.with_name(f".{path.name}.part")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        tmp.write_text(tl.model_dump_json(exclude={"device"}) if tl.device == "desktop"
                       else tl.model_dump_json())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def load_timeline(path: Path) -> Timeline | None:
    try:
        tl = Timeline.model_validate_json(Path(path).read_text())
    except (OSError, ValueError, ValidationError):
        return None
    return tl if tl.version == TIMELINE_VERSION else None


def shift_timeline(tl: Timeline, dt: float) -> Timeline:
    """``tl`` with every time moved ``dt`` seconds earlier (``start`` not below 0)."""
    if not dt:
        return tl
    r = lambda v: round(v - dt, 3)  # noqa: E731
    return tl.model_copy(update={
        "start": max(0.0, r(tl.start)),
        "end": r(tl.end),
        "steps": [(i, r(t)) for i, t in tl.steps],
        "captions": [(r(t), s) for t, s in tl.captions],
        "cursor": [(r(t), x, y) for t, x, y in tl.cursor],
        "clicks": [(r(t), x, y) for t, x, y in tl.clicks],
        "highlights": [
            Highlight(boxes=[(r(t), *box) for t, *box in h.boxes], until=r(h.until),
                      radius=h.radius)
            for h in tl.highlights
        ],
        "focus": [(r(t), *box) for t, *box in tl.focus],
    })


def _finite(*values: float) -> None:
    if not all(math.isfinite(v) for v in values):
        raise ValueError(f"non-finite value in timeline event: {values}")


class TimelineLog:
    def __init__(self, viewport: tuple[int, int], clock: Callable[[], float] = time.monotonic,
                 scale: int = 1, device: str = "desktop"):
        self._viewport = viewport
        self._scale = scale
        self._device = device
        self._clock = clock
        self._t0 = 0.0
        self._start: float | None = None
        self._end: float | None = None
        self._tail: float | None = None
        self._steps: list[tuple[int, float]] = []
        self._captions: list[tuple[float, str]] = []
        self._cursor: list[tuple[float, float, float]] = []
        self._clicks: list[tuple[float, float, float]] = []
        self._rings: list[dict] = []  # {"boxes": [...], "until": float | None}
        self._focus: list[tuple[float, float, float, float, float]] = []
        self.in_setup = False
        self._frozen = False

    def begin(self) -> None:
        self._t0 = self._clock() + VIDEO_OFFSET

    def now(self) -> float:
        return round(self._clock() - self._t0, 3)

    @property
    def started(self) -> bool:
        return self._start is not None

    def mark_start(self) -> None:
        if self._frozen:
            return
        if self._start is None:
            self._start = self.now()

    def mark_end(self, tail: float | None = None) -> None:
        """Freeze the log; ``tail`` is how long the recorder waited before ending."""
        if self._frozen:
            return
        if tail is not None:
            _finite(tail)  # before freezing: a bad tail must not leave the log half-ended
            self._tail = round(tail, 3)
        self._frozen = True
        t = self.now()
        self._end = t
        self._close_ring(t)

    def step(self, index: int) -> None:
        if self._frozen:
            return
        self._steps.append((index, self.now()))

    def caption(self, text: str) -> None:
        if self.in_setup or self._frozen:
            return
        self._captions.append((self.now(), text))

    def pointer(self, x: float, y: float) -> None:
        _finite(x, y)
        if self._frozen:
            return
        self._cursor.append((self.now(), x, y))

    def click(self, x: float, y: float) -> None:
        _finite(x, y)
        if self._frozen:
            return
        self._clicks.append((self.now(), x, y))

    def focus(self, box: Box) -> None:
        """The element a pointer action is about to glide to (x, y, w, h in CSS px)."""
        _finite(*box)
        if self.in_setup or self._frozen:
            return
        self._focus.append((self.now(), *box))

    @property
    def highlight_open(self) -> bool:
        return bool(self._rings) and self._rings[-1]["until"] is None

    def _close_ring(self, t: float) -> None:
        if self.highlight_open:
            self._rings[-1]["until"] = t

    def highlight_begin(self, box: Box, radius: float | None = None) -> None:
        _finite(*box)
        if self.in_setup or self._frozen:
            return
        t = self.now()
        self._close_ring(t)
        self._rings.append({"boxes": [(t, *box)], "until": None, "radius": radius})

    def highlight_sample(self, box: Box) -> None:
        _finite(*box)
        if self.in_setup or self._frozen or not self.highlight_open:
            return
        self._rings[-1]["boxes"].append((self.now(), *box))

    def highlight_end(self) -> None:
        if self._frozen:
            return
        self._close_ring(self.now())

    def result(self) -> Timeline:
        now = self.now()
        end = self._end if self._end is not None else now
        r = lambda v: round(v, 3)  # noqa: E731
        return Timeline(
            viewport=self._viewport,
            start=0.0 if self._start is None else self._start,
            end=end,
            steps=[(i, r(t)) for i, t in self._steps],
            captions=[(r(t), s) for t, s in self._captions],
            cursor=[(r(t), r(x), r(y)) for t, x, y in self._cursor],
            clicks=[(r(t), r(x), r(y)) for t, x, y in self._clicks],
            highlights=[
                Highlight(
                    boxes=[tuple(r(v) for v in b) for b in ring["boxes"]],
                    until=r(end if ring["until"] is None else ring["until"]),
                    radius=None if ring.get("radius") is None else r(ring["radius"]),
                )
                for ring in self._rings
            ],
            tail=self._tail,
            scale=self._scale,
            focus=[tuple(r(v) for v in f) for f in self._focus],
            device=self._device,
        )

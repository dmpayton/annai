"""The camera path (spec 7.2, 7.3): zoom and pan moves from a scene's timeline, then a crop
rect over the page for every frame. Pure: no I/O, same inputs, same result."""

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np

from annai.models import Scene, Step
from annai.settings import ZoomLook
from annai.timeline import FPS, Timeline

MARGIN = 48  # CSS px around a box target; times the timeline's scale in page px
DEAD_ZONE = 0.6  # a pan to a target inside this middle fraction of the crop is skipped
POINTER_VERBS = ("click", "fill", "select", "hover", "drag")
_EPS = 1e-9

Box = tuple[float, float, float, float]  # x, y, w, h
State = tuple[float, float, float]  # cx, cy, z


@dataclass(frozen=True)
class Move:
    """One camera move, starting at ``t`` (seconds from the cut start) towards centre
    ``(cx, cy)`` (page px) at zoom ``z``. ``auto`` moves return to ``z = 1`` at ``until``
    unless another move starts first; ``sticky`` moves stay; ``out`` eases back to ``z = 1``."""
    t: float
    cx: float
    cy: float
    z: float
    kind: Literal["auto", "sticky", "out"]
    until: float | None = None


# --- targets (spec 7.2) ----------------------------------------------------------------------

def _clamp(v: float, lo: float, hi: float) -> float:
    return min(max(v, lo), hi)


def _clamp_box(box: Box, page: tuple[int, int]) -> Box:
    """``box`` cut to the page; a box wholly outside becomes a line on the nearest edge."""
    x, y, w, h = box
    pw, ph = page
    x0, x1 = _clamp(x, 0, pw), _clamp(x + w, 0, pw)
    y0, y1 = _clamp(y, 0, ph), _clamp(y + h, 0, ph)
    return x0, y0, x1 - x0, y1 - y0


def _span(a: Box, b: Box) -> Box:
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return x0, y0, x1 - x0, y1 - y0


def _point_box(x: float, y: float) -> Box:
    return x, y, 0.0, 0.0


def _in(t: float, t0: float, t1: float) -> bool:
    return t0 <= t < t1


def _pointer_target(tl: Timeline, verb: str, t0: float, t1: float) -> tuple[Box, bool] | None:
    """``(box, is_box)`` for a pointer verb in the window ``[t0, t1)``; None: no target."""
    boxes = [tuple(f[1:]) for f in tl.focus if _in(f[0], t0, t1)]
    if verb == "drag":
        if len(boxes) >= 2:
            return _span(boxes[0], boxes[1]), True
        presses = [c for c in tl.clicks if _in(c[0], t0, t1)]
        samples = [s for s in tl.cursor if _in(s[0], t0, t1)]
        if presses and samples:
            return _span(_point_box(*presses[0][1:]), _point_box(*samples[-1][1:])), True
        if boxes:
            return boxes[0], True
        return None
    if boxes:
        return boxes[0], True
    if verb == "click":
        clicks = [c for c in tl.clicks if _in(c[0], t0, t1)]
        return (_point_box(*clicks[0][1:]), False) if clicks else None
    samples = [s for s in tl.cursor if _in(s[0], t0, t1)]
    return (_point_box(*samples[-1][1:]), False) if samples else None


def _ring_target(tl: Timeline, t0: float, t1: float) -> tuple[Box, bool] | None:
    for ring in tl.highlights:
        if ring.boxes and _in(ring.boxes[0][0], t0, t1):
            return tuple(ring.boxes[0][1:]), True
    return None


def _anywhere_target(tl: Timeline, t: float, page: tuple[int, int]) -> tuple[Box, bool]:
    """The ``zoom`` verb's target: the ring open at ``t``, else the cursor, else the centre."""
    open_rings = [r for r in tl.highlights if r.boxes and r.boxes[0][0] <= t < r.until]
    if open_rings:
        boxes = open_rings[-1].boxes
        current = [b for b in boxes if b[0] <= t] or boxes[:1]
        return tuple(current[-1][1:]), True
    samples = [s for s in tl.cursor if s[0] <= t]
    if samples:
        return _point_box(*samples[-1][1:]), False
    return _point_box(page[0] / 2, page[1] / 2), False


def _target(tl: Timeline, step: Step, t0: float, t1: float,
            page: tuple[int, int]) -> tuple[Box, bool] | None:
    if step.verb in POINTER_VERBS:
        return _pointer_target(tl, step.verb, t0, t1)
    if step.verb == "highlight":
        return _ring_target(tl, t0, t1)
    return _anywhere_target(tl, t0, page)


def _fit(box: Box, margin: float, page: tuple[int, int]) -> float:
    """The zoom at which ``box`` plus ``margin`` on each side fills the page."""
    return min(page[0] / (box[2] + 2 * margin), page[1] / (box[3] + 2 * margin))


def zoom_moves(tl: Timeline, scene: Scene | None, look: ZoomLook,
               page: tuple[int, int]) -> list[Move]:
    """The scene's camera moves (spec 7.2, 7.3). ``tl`` is in page px (``compose.scaled``)."""
    if scene is None:
        return []
    pw, ph = page
    margin = MARGIN * tl.scale
    steps = sorted(tl.steps, key=lambda s: s[1])
    moves: list[Move] = []
    sticky: float | None = None
    for k, (index, t0) in enumerate(steps):
        if not 1 <= index <= len(scene.steps):
            continue
        step = scene.steps[index - 1]
        t1 = steps[k + 1][1] if k + 1 < len(steps) else tl.end
        t = round(max(0.0, t0 - tl.start), 6)
        value = step.zoom_value
        if value == "out":
            sticky = None
            moves.append(Move(t, pw / 2, ph / 2, 1.0, "out"))
            continue
        aims = step.verb in POINTER_VERBS or step.verb == "highlight"
        auto = look.auto and step.verb in look.on and value is None and sticky is None
        if value is None and not auto and not (sticky is not None and aims):
            continue
        found = _target(tl, step, t0, t1, page)
        if found is None:
            continue
        box, is_box = found
        x, y, w, h = _clamp_box(box, page)
        cx, cy = x + w / 2, y + h / 2
        if value is not None:
            sticky = float(value)
            moves.append(Move(t, cx, cy, sticky, "sticky"))
        elif sticky is not None:
            moves.append(Move(t, cx, cy, sticky, "sticky"))
        else:
            z = look.scale
            if is_box:
                z = max(1.0, min(look.scale, look.max_scale, _fit((x, y, w, h), margin, page)))
            if z <= 1 + _EPS:
                continue  # the target already fills the page: no move
            until = round(max(0.0, t1 - tl.start) + look.linger, 6)
            moves.append(Move(t, cx, cy, z, "auto", until))
    return moves


# --- the path (spec 7.3) ---------------------------------------------------------------------

def ease(name: str, f: np.ndarray) -> np.ndarray:
    """The easing curve ``name`` at fractions ``f`` (clipped to 0..1): 0 -> 0, 1 -> 1, rising."""
    f = np.clip(np.asarray(f, dtype=float), 0.0, 1.0)
    if name == "linear":
        return f
    if name == "ease-in":
        return f ** 3
    if name == "ease-out":
        return 1 - (1 - f) ** 3
    if name == "ease-in-out":
        return 0.5 - 0.5 * np.cos(np.pi * f)
    raise ValueError(f"unknown easing {name!r}")


def _settle(cx: float, cy: float, z: float, page: tuple[int, int]) -> State:
    """The centre moved so the crop at zoom ``z`` lies inside the page."""
    pw, ph = page
    hw, hh = pw / z / 2, ph / z / 2
    return _clamp(cx, hw, pw - hw), _clamp(cy, hh, ph - hh), z


@dataclass(frozen=True)
class _Segment:
    t0: float
    a: State
    b: State


def _interp(a: State, b: State, e: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    cx = a[0] + (b[0] - a[0]) * e
    cy = a[1] + (b[1] - a[1]) * e
    z = np.exp(math.log(a[2]) + (math.log(b[2]) - math.log(a[2])) * e)
    return cx, cy, z


def _keyframes(moves: list[Move], look: ZoomLook, page: tuple[int, int]) -> list[_Segment]:
    pw, ph = page
    home: State = (pw / 2, ph / 2, 1.0)
    segs: list[_Segment] = []

    def state_at(t: float) -> State:
        live = [s for s in segs if s.t0 <= t]
        if not live:
            return home
        s = live[-1]
        e = ease(look.easing, np.array([(t - s.t0) / look.ease]))
        cx, cy, z = _interp(s.a, s.b, e)
        return float(cx[0]), float(cy[0]), float(z[0])

    def add(t: float, target: State) -> None:
        segs.append(_Segment(t, state_at(t), target))

    def dest() -> State:
        return segs[-1].b if segs else home

    back: float | None = None  # when the last auto move returns
    for m in moves:
        if back is not None and back < m.t:
            add(back, home)
        back = None
        target = home if m.kind == "out" else _settle(m.cx, m.cy, m.z, page)
        here = dest()
        if np.allclose(target, here, atol=1e-6):
            pass
        elif here[2] > 1 + _EPS and abs(math.log(target[2] / here[2])) < 1e-6 \
                and _in_dead_zone(m.cx, m.cy, here, page):
            pass  # a small pan: hold still
        else:
            add(m.t, target)
        if m.kind == "auto":
            back = m.until
    if back is not None:
        add(back, home)
    return segs


def _in_dead_zone(x: float, y: float, state: State, page: tuple[int, int]) -> bool:
    cx, cy, z = state
    w, h = page[0] / z, page[1] / z
    x0, y0 = cx - w / 2, cy - h / 2  # settled states: already inside the page
    pad = (1 - DEAD_ZONE) / 2
    return (x0 + pad * w <= x <= x0 + (1 - pad) * w) and (y0 + pad * h <= y <= y0 + (1 - pad) * h)


def camera_rects(moves: list[Move], look: ZoomLook, page: tuple[int, int], length: float,
                 fps: int = FPS) -> np.ndarray | None:
    """The crop rect ``(x0, y0, w, h)`` over the page for each frame of a clip ``length`` s
    long; None when the camera never moves (no moves, or only moves that change nothing,
    such as a scene whose only zoom is ``out``)."""
    segs = _keyframes(moves, look, page)
    if not segs:
        return None
    pw, ph = page
    n = max(1, math.ceil(length * fps - 1e-9))
    times = np.arange(n) / fps
    cx = np.full(n, pw / 2)
    cy = np.full(n, ph / 2)
    z = np.ones(n)
    for k, s in enumerate(segs):
        end = segs[k + 1].t0 if k + 1 < len(segs) else math.inf
        sel = (times >= s.t0) & (times < end)
        if not sel.any():
            continue
        e = ease(look.easing, (times[sel] - s.t0) / look.ease)
        cx[sel], cy[sel], z[sel] = _interp(s.a, s.b, e)
    w, h = pw / z, ph / z
    x0 = np.clip(cx - w / 2, 0, pw - w)
    y0 = np.clip(cy - h / 2, 0, ph - h)
    return np.stack([x0, y0, w, h], axis=1)


def rect_at(rects: np.ndarray, t: float, fps: int = FPS) -> tuple[float, float, float, float]:
    """The rect of the frame nearest ``t``, clamped to the first and last frame."""
    i = min(max(int(round(t * fps)), 0), len(rects) - 1)
    x, y, w, h = rects[i]
    return float(x), float(y), float(w), float(h)


def is_calm(rects: np.ndarray | None, i: int) -> bool:
    """True when the camera is not moving at frame ``i`` (same rect as its neighbours).

    Conservative at the ends of a move: the last frame of an ease (its next frame differs)
    and the first frame of the hold after it (its previous frame differs) read as not calm."""
    if rects is None or len(rects) < 2:
        return True
    i = min(max(i, 0), len(rects) - 1)
    lo, hi = max(i - 1, 0), min(i + 1, len(rects) - 1)
    return bool(np.allclose(rects[lo:hi + 1], rects[i], atol=1e-6))

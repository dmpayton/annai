"""The overlay plan of a scene: which sprite goes where at each frame time, built once.

The staged path (``annai.stage.Stage``) draws from it. Placement uses the same functions and
rounding as the pass-through MoviePy layers in ``annai.compose`` (``cursor_at``, ``ring_runs``,
the ripple timing, ``caption_position`` and ``_int_xy``), so the two paths cannot drift apart.

Page blits are in page px (the recorded frame) and drawn ring, ripple, tap, cursor; caption blits
are in canvas px, drawn last (above the cursor: decision D10)."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from annai.compose import TICK, RingRun, _int_xy, _relative_cursor, cursor_at, ring_runs
from annai.render import caption_position
from annai.settings import Settings
from annai.sprites import (
    RIPPLE_FRAMES, cursor_hotspot, cursor_sprite, parse_color, ring_margin, ring_sprite,
    ripple_sprites, tap_sprites,
)
from annai.timeline import Timeline

if TYPE_CHECKING:  # stage imports this module
    from annai.stage import Geometry

Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class Blit:
    """An RGBA ``sprite`` with its top-left at (``x``, ``y``), its alpha scaled by ``alpha``."""
    sprite: np.ndarray
    x: int
    y: int
    alpha: float = 1.0


def blend(dst: np.ndarray, b: Blit) -> None:
    """Alpha-blend ``b`` into ``dst`` (H x W x 3 uint8) in place, on the clipped slice only.

    ``uint16`` arithmetic on the sprite-sized slice: ``(s * a + d * (255 - a) + 127) // 255``,
    which stays below 65536 because the weights sum to 255."""
    sh, sw = b.sprite.shape[:2]
    fh, fw = dst.shape[:2]
    x0, y0 = max(b.x, 0), max(b.y, 0)
    x1, y1 = min(b.x + sw, fw), min(b.y + sh, fh)
    if x1 <= x0 or y1 <= y0 or b.alpha <= 0:
        return
    src = b.sprite[y0 - b.y:y1 - b.y, x0 - b.x:x1 - b.x]
    a = src[..., 3:4].astype(np.uint16)
    if b.alpha < 1:
        a = (a * round(b.alpha * 255) + 127) // 255
    d = dst[y0:y1, x0:x1]
    d[...] = (src[..., :3] * a + d * (255 - a) + 127) // 255


@dataclass(frozen=True)
class _Moving:
    """A sprite that follows ``points`` over ``[start, end)``, top-left at the point minus (dx, dy)."""
    sprite: np.ndarray
    points: list
    start: float
    end: float
    dx: float
    dy: float
    hold_gap: float | None = None

    def blit(self, t: float) -> Blit:
        p = cursor_at(self.points, t, self.hold_gap) or (self.points[0][1], self.points[0][2])
        x, y = _int_xy(p[0] - self.dx, p[1] - self.dy)
        return Blit(self.sprite, x, y)


@dataclass(frozen=True)
class _Still:
    """A sprite at a fixed place over ``[start, end)``; ``fade`` s in and out (0: none)."""
    sprite: np.ndarray
    x: int
    y: int
    start: float
    end: float
    fade: float = 0.0

    def alpha(self, t: float) -> float:
        if self.fade <= 0:
            return 1.0
        local, length = t - self.start, self.end - self.start
        # MoviePy's CrossFadeIn and CrossFadeOut multiply the mask, as here.
        return min(1.0, local / self.fade) * min(1.0, (length - local) / self.fade)


@dataclass
class OverlayPlan:
    """What the stage draws over a scene, by time (relative to the cut). Empty by default."""
    rings: list[_Moving] = field(default_factory=list)
    ripples: list[_Still] = field(default_factory=list)
    taps: list[_Still] = field(default_factory=list)
    cursor: _Moving | None = None
    captions: list[_Still] = field(default_factory=list)
    spot_runs: list[RingRun] = field(default_factory=list)
    spot_pad: int = 0
    dim: float = 0.0
    spot_radius: int = 0
    length: float = 0.0

    def page_blits(self, t: float) -> list[Blit]:
        """Ring, then ripple, then tap, then cursor, in page px."""
        out = [r.blit(t) for r in self.rings if r.start <= t < r.end]
        out += [Blit(r.sprite, r.x, r.y) for r in self.ripples if r.start <= t < r.end]
        out += [Blit(r.sprite, r.x, r.y) for r in self.taps if r.start <= t < r.end]
        c = self.cursor
        if c is not None and c.start <= t < c.end:
            out.append(c.blit(t))
        return out

    def spot_radius_at(self, t: float) -> int:
        """The spotlight's corner radius at ``t``: the ring's, so the two line up."""
        from annai.spotlight import spot_radius_at
        return spot_radius_at(self.spot_runs, self.spot_pad, t, self.spot_radius)

    def spot(self, t: float) -> tuple[Box, int] | None:
        """The spotlight's box and fade level, or None when nothing is dimmed."""
        if not self.spot_runs:
            return None
        from annai.spotlight import spotlight_at  # it imports compose, as this module does
        spot = spotlight_at(self.spot_runs, self.spot_pad, t, self.length)
        return spot if spot is not None and spot[1] else None

    def caption_blits(self, t: float) -> list[Blit]:
        """Captions in canvas px, alpha from the caption fade."""
        return [Blit(c.sprite, c.x, c.y, c.alpha(t)) for c in self.captions if c.start <= t < c.end]


def caption_stills(captions: list[tuple[float, float, np.ndarray]], look: Settings,
                   geo: "Geometry", length: float) -> list[_Still]:
    """Caption spans clipped to ``[0, length]`` and placed on the canvas (UI scale ``geo.u``):
    centred, or at the left margin beside a phone (``geo.caption_side``)."""
    out = []
    for start, end, png in captions:
        start, end = max(start, 0.0), min(end, length)
        if end <= start:
            continue
        h, w = png.shape[:2]
        x, y = caption_position((w, h), geo.canvas, position=look.caption.position,
                                margin=look.caption.margin, u=geo.u,
                                align="left" if geo.caption_side else "center")
        out.append(_Still(png, x, y, start, end, min(look.timing.caption_fade, (end - start) / 2)))
    return out


def plan_overlay(tl: Timeline, captions: list[tuple[float, float, np.ndarray]], look: Settings,
                 accent: tuple[int, int, int], geo: "Geometry") -> OverlayPlan:
    """The plan for a scene from its timeline in frame px (``scaled(tl)``), as the
    pass-through layers in ``compose._scene_clip`` place them."""
    from annai.spotlight import SPOT_RADIUS

    length = tl.end - tl.start
    scale = tl.scale
    hl, cursor, timing = look.highlight, look.cursor, look.timing
    plan = OverlayPlan(length=length, captions=caption_stills(captions, look, geo, length))
    runs = sorted((run for h in tl.highlights for run in ring_runs(h, tl.start, length)),
                  key=lambda run: run.start)
    if hl.spotlight and runs:
        plan.spot_runs = runs
        plan.spot_pad, plan.dim = round(hl.padding * scale), hl.dim
        plan.spot_radius = round(SPOT_RADIUS * scale)
    if hl.ring:
        ring_rgb = parse_color(hl.color) if hl.color else accent
        margin = ring_margin(hl.padding, scale)
        plan.rings = [_Moving(ring_sprite(run.w, run.h, ring_rgb, hl.padding, scale, run.radius),
                              run.points,
                              run.start, run.end, margin, margin) for run in runs]
    ripple_rgb = parse_color(cursor.ripple_color) if cursor.ripple_color else accent
    frames = ripple_sprites(ripple_rgb, scale) if cursor.ripple else ()
    touch = tl.device != "desktop"  # the tap dot is the cursor: no pointer is drawn
    taps = tap_sprites(cursor.size, scale) if touch else ()
    step = timing.ripple / RIPPLE_FRAMES
    for t, x, y in tl.clicks if frames or taps else ():
        t -= tl.start
        if t < 0:
            continue  # clicks during setup are not filmed
        for sprites, out in ((frames, plan.ripples), (taps, plan.taps)):
            for i, sprite in enumerate(sprites):
                s, e = t + i * step, min(t + (i + 1) * step, length)
                if e <= s:
                    break
                c = sprite.shape[0] // 2
                out.append(_Still(sprite, *_int_xy(x - c, y - c), s, e))
    points = () if touch else _relative_cursor(tl)
    if cursor.style != "none" and points and points[0][0] < length:
        hx, hy = cursor_hotspot(cursor.style, cursor.size, scale)
        plan.cursor = _Moving(cursor_sprite(cursor.style, cursor.size, scale), points,
                              points[0][0], length, hx, hy, hold_gap=2 * TICK)
    return plan

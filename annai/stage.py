"""Canvas geometry and the staged frame path.

The canvas is ``output.size`` / ``output.aspect`` (spec 5.2), else the recording itself
(``viewport x scale``). The page is contained in the canvas, never cropped, and centred.
``Stage`` draws a frame of it in numpy and Pillow (spec 8.2): no MoviePy compositing."""

import bisect
import os
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from annai.settings import SIZE_PRESETS, OutputLook, Settings

if TYPE_CHECKING:
    from moviepy import VideoClip, VideoFileClip

    from annai.models import Scene
    from annai.overlay import OverlayPlan
    from annai.timeline import Timeline

_RATIOS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}


def _even(x: float) -> int:
    """The nearest even integer (at least 2)."""
    return max(2, 2 * round(x / 2))


def canvas_size(output: OutputLook, viewport: tuple[int, int], scale: int) -> tuple[int, int]:
    """The output ``(width, height)`` in px, both even.

    A preset sets the short side, ``aspect`` the other (default ``16:9``); ``aspect`` without a
    size keeps the recorded short side; ``WxH`` is taken as is; nothing set is the recording."""
    recorded = (viewport[0] * scale, viewport[1] * scale)
    if output.size is not None and output.size not in SIZE_PRESETS:
        width, height = output.size.lower().split("x")
        return int(width), int(height)
    if output.size is None and output.aspect is None:
        return recorded
    short = SIZE_PRESETS[output.size] if output.size else min(recorded)
    rw, rh = _RATIOS[output.aspect or "16:9"]
    if rw >= rh:  # landscape or square: height is the short side
        return _even(short * rw / rh), _even(short)
    return _even(short), _even(short * rh / rw)


@dataclass(frozen=True)
class Geometry:
    """Where the page goes. ``canvas`` and ``content`` are in output px; ``page`` is the recorded
    size (``viewport x scale``); ``u`` is the UI scale (``min(canvas) / min(viewport)``);
    ``content`` is ``(x, y, w, h)`` of the page on the canvas; ``window`` (the chrome around the
    content, ``(x, y, w, h)``), ``bar`` and ``radius`` come with the frame. ``passthrough``: the
    canvas is the recording and nothing is drawn around it."""
    canvas: tuple[int, int]
    page: tuple[int, int]
    u: float
    content: tuple[int, int, int, int]
    window: tuple[int, int, int, int] | None
    bar: int
    radius: int
    passthrough: bool


def layout(settings: Settings, viewport: tuple[int, int], scale: int) -> Geometry:
    """Contain the page in the canvas (no window and no padding yet), centred."""
    width, height = canvas_size(settings.output, viewport, scale)
    page = (viewport[0] * scale, viewport[1] * scale)
    k = min(width / page[0], height / page[1])
    cw, ch = _even(page[0] * k), _even(page[1] * k)
    return Geometry(
        canvas=(width, height), page=page, u=min(width, height) / min(viewport),
        content=((width - cw) // 2, (height - ch) // 2, cw, ch),
        window=None, bar=0, radius=0, passthrough=(width, height) == page)


def full_canvas(geo: Geometry) -> Geometry:
    """The geometry of a clip that is the canvas itself (a card): pass-through at canvas size."""
    w, h = geo.canvas
    return Geometry(canvas=geo.canvas, page=geo.canvas, u=geo.u, content=(0, 0, w, h),
                    window=None, bar=0, radius=0, passthrough=True)


def upscale_warning(geo: Geometry, scale: int) -> str | None:
    """The build's warning when the page is shown larger than it was recorded (spec 5.2)."""
    if geo.content[2] <= geo.page[0] and geo.content[3] <= geo.page[1]:
        return None
    text = (f"output {geo.canvas[0]}x{geo.canvas[1]} upscales the {geo.page[0]}x{geo.page[1]} "
            f"recording")
    return text + "; set output.scale: 2" if scale == 1 else text


# --- the staged frame path (spec 8.2) ------------------------------------------------------

def scene_plan(tl: "Timeline", scene: "Scene | None",
               captions: list[tuple[float, float, np.ndarray]], look: Settings,
               accent: tuple[int, int, int], geo: Geometry) -> tuple["OverlayPlan", np.ndarray | None]:
    """The scene's overlay plan from its timeline (scaled to frame px here) and its camera
    rects (None: no camera yet). Same inputs, same result: the builder and ``scene_clip``
    may both call it."""
    from annai.compose import scaled
    from annai.overlay import plan_overlay
    return plan_overlay(scaled(tl), captions, look, accent, geo), None


_MAX_STRIPS = 8
# Shared by every stage. Its size only sets how many strips run at once; the strips themselves
# depend on the output size alone, so the pixels do not depend on the machine's core count.
_POOL = ThreadPoolExecutor(max(1, min(_MAX_STRIPS, os.cpu_count() or 1)),
                           thread_name_prefix="annai-resize")


def resize_into(img: Image.Image, box: tuple[float, float, float, float], dst: np.ndarray,
                raw_bytes, pool: ThreadPoolExecutor | None = None) -> None:
    """``img.resize(dst size, BILINEAR, box=box)`` written into ``dst`` (h x w x 3 uint8).

    Done in horizontal strips on a thread pool (Pillow releases the GIL while resampling): at
    2560x1440 -> 1920x1080 one resize takes ~17 ms, eight strips ~5 ms. A strip resizes the
    matching rows of ``box``; Pillow's filter window reaches past the box into the image as it
    does for the whole, so the strips join without seams. Pixels can differ from one whole
    resize by 1 LSB (the filter weights are computed from a shifted origin), so the strip
    count is a function of the output height only: the same frame on any machine."""
    h, w = dst.shape[:2]
    x0, y0, x1, y1 = box
    sy = (y1 - y0) / h
    n = min(_MAX_STRIPS, max(1, h // 64))
    bounds = [round(h * i / n) for i in range(n + 1)]

    def strip(i: int) -> None:
        a, b = bounds[i], bounds[i + 1]
        part = img.resize((w, b - a), Image.BILINEAR, box=(x0, y0 + a * sy, x1, y0 + b * sy))
        dst[a:b] = np.frombuffer(raw_bytes(part), np.uint8).reshape(b - a, w, 3)

    if n == 1:
        strip(0)
        return
    futures = [(pool or _POOL).submit(strip, i) for i in range(n)]
    wait(futures)  # every strip done (or failed) before anything is raised
    for future in futures:
        future.result()


class Stage:
    """Draws one output frame: the page with its overlay, placed on the canvas.

    Buffers (page and canvas) are allocated once; ``frame`` returns the canvas buffer, which
    the caller must consume before asking for the next frame (MoviePy's fades and the writer
    do)."""

    def __init__(self, geo: Geometry, backgrounds: list[tuple[float, np.ndarray]],
                 plan: "OverlayPlan", rects: np.ndarray | None = None):
        # Imported here: cache imports this module, and these import compose -> render -> cache.
        from annai.overlay import blend
        from annai.spotlight import _raw_bytes, apply_spotlight
        self._blend, self._raw_bytes, self._apply_spotlight = blend, _raw_bytes, apply_spotlight
        cw, ch = geo.canvas
        assert backgrounds, "a stage needs a background"
        for _, bg in backgrounds:
            assert bg.shape == (ch, cw, 3) and bg.dtype == np.uint8, \
                f"background {bg.shape} is not the {cw}x{ch} canvas"
        pw, ph = geo.page
        self.geo, self.plan, self.rects = geo, plan, rects
        self._starts = [start for start, _ in backgrounds]
        self._backgrounds = [bg for _, bg in backgrounds]
        self._page = np.empty((ph, pw, 3), np.uint8)
        self._canvas = np.empty((ch, cw, 3), np.uint8)
        x, y, w, h = geo.content
        self._content = self._canvas[y:y + h, x:x + w]
        self._resize = (w, h) != (pw, ph)
        self._covered = (x, y, w, h) == (0, 0, cw, ch)  # no background shows

    def frame(self, src: np.ndarray, t: float) -> np.ndarray:
        plan, page, blend = self.plan, self._page, self._blend
        spot = plan.spot(t)
        if spot is None:
            np.copyto(page, src[..., :3])
        else:  # dimmed straight from the source into the page buffer (one pass, no copy first)
            self._apply_spotlight(src, spot[0], plan.dim, spot[1], plan.spot_radius, out_buf=page)
        for b in plan.page_blits(t):
            blend(page, b)
        if not self._covered:
            i = max(0, bisect.bisect_right(self._starts, t) - 1)
            np.copyto(self._canvas, self._backgrounds[i])
        if self._resize:
            pw, ph = self.geo.page
            resize_into(Image.fromarray(page), (0.0, 0.0, float(pw), float(ph)), self._content,
                        self._raw_bytes)
        else:
            self._content[...] = page
        # 7. the window's rounded corners (Task 10)
        for b in plan.caption_blits(t):
            blend(self._canvas, b)
        return self._canvas


def staged_clip(source: "VideoFileClip", tl: "Timeline", stage: Stage) -> "VideoClip":
    """The recording cut to ``[tl.start, tl.end]`` drawn through ``stage``: one
    ``VideoClip``, no compositing and no fades (the caller fades)."""
    from moviepy import VideoClip
    length = min(tl.end, source.duration) - tl.start
    return VideoClip(frame_function=lambda t: stage.frame(source.get_frame(tl.start + t), t),
                     duration=length)

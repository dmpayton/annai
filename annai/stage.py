"""Canvas geometry and the staged frame path.

The canvas is ``output.size`` / ``output.aspect`` (spec 5.2), else the recording itself
(``viewport x scale``). The page is contained in the canvas, never cropped, and centred.
``Stage`` draws a frame of it in numpy and Pillow (spec 8.2): no MoviePy compositing."""

import bisect
import html
import os
import re
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from annai.camera import camera_rects, rect_at, zoom_moves
from annai.models import is_safe_color
from annai.settings import SIZE_PRESETS, FrameLook, OutputLook, Settings, effective_settings

if TYPE_CHECKING:
    from moviepy import VideoClip, VideoFileClip

    from annai.models import Scenario, Scene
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
    canvas is the recording and nothing is drawn around it. ``device``: ``phone`` or
    ``tablet`` when the page is a device's screen; ``window`` is then the device's body,
    ``bar`` an email header strip at the screen's top and ``radius`` the screen's corners."""
    canvas: tuple[int, int]
    page: tuple[int, int]
    u: float
    content: tuple[int, int, int, int]
    window: tuple[int, int, int, int] | None
    bar: int
    radius: int
    passthrough: bool
    device: str | None = None


BAR = 40  # CSS px, the browser window's title bar
MAIL_HEADER = 96  # CSS px, the mail window's header (From, To, Subject) under its title bar
TOUCH_MAIL_HEADER = 64  # CSS px of a device's screen, its email header strip
DEVICE_WINDOWS = ("phone", "tablet")  # internal windows: a device body around the screen
BEZEL = {"phone": 0.035, "tablet": 0.05}  # of the screen's short side
BODY_RADIUS = {"phone": 0.13, "tablet": 0.10}  # of the body's short side
CAMERA = 0.4  # the camera dot's diameter over the bezel


def _no_room(frame: FrameLook, width: int, height: int) -> ValueError:
    return ValueError(f"style.frame.padding {frame.padding} leaves no room for the page on "
                      f"the {width}x{height} canvas")


def layout(settings: Settings, viewport: tuple[int, int], scale: int,
           screen: tuple[int, int] | None = None, header: int = 0) -> Geometry:
    """Contain the page in the canvas inside the frame's padding and title bar, centred
    (spec 6.1). Sizes in CSS px are multiplied by the UI scale ``u``. Raises ValueError when
    the padding leaves no room for the page.

    ``viewport`` is the scenario's: it sets the canvas and ``u``. The device windows
    (``phone``, ``tablet``) need ``screen``, the device's viewport in CSS px (or an image's
    px size), and give ``header`` CSS px of the screen's top to an email header strip; the
    other windows ignore both."""
    width, height = canvas_size(settings.output, viewport, scale)
    u = min(width, height) / min(viewport)
    frame = settings.frame
    if frame.window in DEVICE_WINDOWS:
        if screen is None:
            raise ValueError(f"the {frame.window} window needs the screen size")
        return _device_layout(frame, (width, height), u, screen, header, scale)
    page = (viewport[0] * scale, viewport[1] * scale)
    windowed = frame.window != "none"
    bar = (round(BAR * u) if frame.window == "browser"
           else round((BAR + MAIL_HEADER) * u) if frame.window == "mail" else 0)
    pad = round(frame.padding * u)
    room = (width - 2 * pad, height - 2 * pad - bar)
    if room[0] < 2 or room[1] < 2:
        raise _no_room(frame, width, height)
    k = min(room[0] / page[0], room[1] / page[1])
    cw, ch = _even(page[0] * k), _even(page[1] * k)
    wx, wy = (width - cw) // 2, (height - ch - bar) // 2
    return Geometry(
        canvas=(width, height), page=page, u=u, content=(wx, wy + bar, cw, ch),
        window=(wx, wy, cw, ch + bar) if windowed else None, bar=bar,
        radius=round(frame.radius * u) if windowed else 0,
        passthrough=(width, height) == page and not windowed and pad == 0)


def _device_layout(frame: FrameLook, canvas: tuple[int, int], u: float,
                   screen: tuple[int, int], header: int, scale: int) -> Geometry:
    """A device's body (``window``) contained in the canvas inside the padding, centred, its
    screen (``content`` plus the header strip ``bar``) inside the bezel. Bezel and corner
    radius are fractions of the fitted size, never of ``u``, so a device keeps its
    proportions at any canvas."""
    device, (width, height) = frame.window, canvas
    pad = round(frame.padding * u)
    room = (width - 2 * pad, height - 2 * pad)
    if room[0] < 2 or room[1] < 2:
        raise _no_room(frame, width, height)
    m, kb = min(screen), BEZEL[device]
    f = min(room[0] / (screen[0] + 2 * kb * m), room[1] / (screen[1] + 2 * kb * m))
    sw, sh = _even(screen[0] * f), _even(screen[1] * f)
    bezel = max(1, round(kb * m * f))
    bw, bh = sw + 2 * bezel, sh + 2 * bezel
    bx, by = (width - bw) // 2, (height - bh) // 2
    body_radius = round(BODY_RADIUS[device] * min(bw, bh))
    strip = round(header * sh / screen[1])
    return Geometry(
        canvas=canvas, page=(screen[0] * scale, (screen[1] - header) * scale), u=u,
        content=(bx + bezel, by + bezel + strip, sw, sh - strip), window=(bx, by, bw, bh),
        bar=strip, radius=max(0, body_radius - bezel), passthrough=False, device=device)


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


def draws_frame(settings: Settings, viewport: tuple[int, int]) -> bool:
    """Whether the build renders a frame PNG (background, window, URL text) behind staged
    pages: something shows around the page and it is not plain black. Shared by the builder
    and the compose fingerprint (which then hashes ``frame.html``). The device and mail
    windows always draw one (their geometry needs the scene's screen, not asked here)."""
    if settings.frame.window in DEVICE_WINDOWS or settings.frame.window == "mail":
        return True
    try:
        geo = layout(settings, viewport, settings.output.scale)
    except ValueError:  # the build fails on it; hash the template as if drawn
        return True
    return not geo.passthrough and (geo.window is not None or settings.frame.background != "#000")


# --- the window frame (spec 6.2, 6.4) -------------------------------------------------------

_THEMES = {"light": ("#e9e9ee", "#2e2e36"), "dark": ("#24242b", "#d6d6de")}
_SHADOW = "0 24px 64px rgba(0,0,0,.45)"
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


def _css_px(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") + "px"


def frame_html(geo: Geometry, look: FrameLook, url_text: str | None) -> str:
    """The frame page for one URL text: the background over the whole canvas, the window at
    ``geo.window`` with its title bar, and the content rect painted black (the page is pasted
    there). Rendered at the canvas CSS size with device scale ``geo.u``, so every position is
    a canvas px divided by ``u``. Loads nothing by URL: system fonts, the image inlined."""
    from annai.render import _fill, data_uri  # render imports cache, which imports this module
    u = geo.u
    background = look.background
    if isinstance(background, Path):
        background = f'url("{data_uri(background)}") center/cover no-repeat'
    elif not is_safe_color(background):  # a FrameLook built in code: never into the CSS
        background = "#000"
    else:
        background = background.strip()
    wx, wy, ww, wh = geo.window or (0, 0, 0, 0)
    theme_bg, theme_fg = _THEMES.get(look.theme, _THEMES["light"])
    url = ("" if look.url is False
           else f'<div id="url">{html.escape(url_text or "")}</div>')
    return _fill("frame.html", {
        "width": _css_px(geo.canvas[0] / u), "height": _css_px(geo.canvas[1] / u),
        "background": background,
        "window_x": _css_px(wx / u), "window_y": _css_px(wy / u),
        "window_w": _css_px(ww / u), "window_h": _css_px(wh / u),
        "bar": _css_px(geo.bar / u), "radius": _css_px(geo.radius / u),
        "shadow": _SHADOW if look.shadow and geo.window is not None else "none",
        "theme_bg": theme_bg, "theme_fg": theme_fg,
        "title": html.escape(look.title or ""), "url": url,
    })


def _shown_url(base_url: str, path: str) -> str:
    """The URL as the browser went to it (``recorder.url``), without the scheme and without
    any ``user:password@`` (it would be burnt into the video); query and fragment are kept,
    as a browser's address bar shows them."""
    path = str(path)
    full = path if _SCHEME.match(path) else base_url.rstrip("/") + "/" + path.lstrip("/")
    parts = urlsplit(full)
    if not parts.netloc:
        return _SCHEME.sub("", full, count=1)
    host = parts.hostname or ""
    if ":" in host:  # IPv6
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:  # not a number: leave it out rather than fail the build
        port = None
    text = host + (f":{port}" if port is not None else "") + parts.path
    if parts.query:
        text += "?" + parts.query
    if parts.fragment:
        text += "#" + parts.fragment
    return text


def url_segments(sc: "Scenario", scene: str, tl: "Timeline | None") -> list[tuple[float, str | None]]:
    """The URL text of a scene over time, ``(start, text)`` relative to the cut: the start
    page, then each ``go`` step from its logged time (spec 6.4). Navigations caused by clicks
    are not seen. A still shows its file name; ``url: false`` None; a string that string."""
    url = effective_settings(sc).frame.url  # video-wide
    if url is False:
        return [(0.0, None)]
    if isinstance(url, str):
        return [(0.0, url)]
    s = sc.scenes[scene]
    if tl is None:
        return [(0.0, s.still.name if s.still is not None else None)]
    base = sc.site.base_url
    out: list[tuple[float, str | None]] = [(0.0, _shown_url(base, s.start) if s.start else None)]
    for index, t in sorted(tl.steps, key=lambda e: e[1]):
        if not 1 <= index <= len(s.steps) or s.steps[index - 1].verb != "go":
            continue
        at, text = max(0.0, round(t - tl.start, 3)), _shown_url(base, s.steps[index - 1].arg)
        if at <= out[-1][0]:
            out[-1] = (out[-1][0], text)
        else:
            out.append((at, text))
    return out


# --- the staged frame path (spec 8.2) ------------------------------------------------------

def scene_plan(tl: "Timeline", scene: "Scene | None",
               captions: list[tuple[float, float, np.ndarray]], look: Settings,
               accent: tuple[int, int, int], geo: Geometry) -> tuple["OverlayPlan", np.ndarray | None]:
    """The scene's overlay plan from its timeline (scaled to frame px here) and its camera
    rects over the page, one per frame of ``[tl.start, tl.end]`` (None: the camera never
    moves; always None without ``scene``). Same inputs, same result: the builder and
    ``scene_clip`` may both call it. Pass ``tl`` with its end cut to the recording's."""
    from annai.compose import scaled
    from annai.overlay import plan_overlay
    page_tl = scaled(tl)
    zoom = look.zoom
    rects = camera_rects(zoom_moves(page_tl, scene, zoom, geo.page), zoom, geo.page,
                         tl.end - tl.start)
    return plan_overlay(page_tl, captions, look, accent, geo), rects


def map_point(rect: tuple[float, float, float, float], geo: Geometry, x: float,
              y: float) -> tuple[float, float]:
    """Page px ``(x, y)`` to canvas px through the camera ``rect`` ``(x0, y0, w, h)``, which is
    shown in ``geo.content``. For tests and debugging."""
    x0, y0, w, h = rect
    cx, cy, cw, ch = geo.content
    return cx + (x - x0) * cw / w, cy + (y - y0) * ch / h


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
    """Draws one output frame: the page with its overlay, through the camera, placed on the
    canvas.

    ``rects`` (from ``scene_plan``): the camera's crop over the page per frame at ``FPS``;
    the overlay is drawn on the page first, so it zooms with it, and the captions after, on
    the canvas. Buffers (page and canvas) are allocated once; ``frame`` returns the canvas buffer, which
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
        self._full = (0.0, 0.0, float(pw), float(ph))  # the crop box without a camera
        self._covered = (x, y, w, h) == (0, 0, cw, ch)  # no background shows
        self._corners = self._corner_patches(geo)

    @staticmethod
    def _corner_patches(geo: Geometry) -> list[tuple[slice, slice, slice, slice, np.ndarray,
                                                     np.ndarray]]:
        """The window's rounded corners on the content rect: per corner, its slices in the
        content and in the canvas and the mask's alpha (and 255 - alpha) there, ``uint16``.
        Bottom corners always; top ones too without a title bar (``plain``)."""
        x, y, w, h = geo.content
        r = min(geo.radius, w // 2, h // 2)
        if geo.window is None or r <= 0:
            return []
        from annai.spotlight import box_mask
        # A small mask holds the same corners as the content-size one (2r + 2, not 2r: Pillow
        # draws a 2r x 2r rounded rectangle as an ellipse).
        mask = np.asarray(box_mask(2 * r + 2, 2 * r + 2, r))
        spots = [(h - r, 0), (h - r, w - r)] + ([(0, 0), (0, w - r)] if geo.bar == 0 else [])
        out = []
        for cy, cx in spots:
            my, mx = (0 if cy == 0 else r + 2), (0 if cx == 0 else r + 2)
            a = mask[my:my + r, mx:mx + r, None].astype(np.uint16)
            out.append((slice(cy, cy + r), slice(cx, cx + r),
                        slice(y + cy, y + cy + r), slice(x + cx, x + cx + r), a, 255 - a))
        return out

    def frame(self, src: np.ndarray, t: float) -> np.ndarray:
        plan, page, blend = self.plan, self._page, self._blend
        spot = plan.spot(t)
        if spot is None:
            np.copyto(page, src[..., :3])
        else:  # dimmed straight from the source into the page buffer (one pass, no copy first)
            self._apply_spotlight(src, spot[0], plan.dim, spot[1], plan.spot_radius, out_buf=page)
        for b in plan.page_blits(t):
            blend(page, b)
        background = self._backgrounds[max(0, bisect.bisect_right(self._starts, t) - 1)]
        if not self._covered:
            np.copyto(self._canvas, background)
        box = self._full
        if self.rects is not None:  # 7. the camera: a float box, so slow zooms do not jitter
            x0, y0, w, h = rect_at(self.rects, t)
            box = (x0, y0, x0 + w, y0 + h)
        if self._resize or box != self._full:
            resize_into(Image.fromarray(page), box, self._content, self._raw_bytes)
        else:
            self._content[...] = page
        for ry, rx, by, bx, a, rest in self._corners:  # 7. the window's rounded corners
            d = self._content[ry, rx]
            d[...] = (d * a + background[by, bx] * rest + 127) // 255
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

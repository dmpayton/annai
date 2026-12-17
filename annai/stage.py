"""Canvas geometry and the staged frame path.

The canvas is ``output.size`` / ``output.aspect`` (spec 5.2), else the recording itself
(``viewport x scale``). The page is contained in the canvas, never cropped, and centred.
``Stage`` draws a frame of it in numpy and Pillow (spec 8.2): no MoviePy compositing."""

import bisect
import html
import math
import os
import re
from collections.abc import Iterable, Mapping
from email.utils import parseaddr
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from annai.camera import camera_rects, rect_at, zoom_moves
from annai.devices import TOUCH_MAIL_HEADER  # noqa: F401  (the builder and tests read it here)
from annai.models import is_safe_color
from annai.settings import (
    SIZE_PRESETS, CaptionLook, FrameLook, OutputLook, Settings, effective_settings,
)

if TYPE_CHECKING:
    from moviepy import VideoClip, VideoFileClip

    from annai.models import Scenario, Scene
    from annai.overlay import OverlayPlan
    from annai.timeline import Timeline

_RATIOS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}


def _even(x: float) -> int:
    """The nearest even integer (at least 2)."""
    return max(2, 2 * round(x / 2))


def _floor_even(x: int) -> int:
    """The largest even integer up to ``x`` (at least 2)."""
    return max(2, x - x % 2)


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
    ``bar`` the bars at the screen's top (``strips``: each as ``(kind, px)``, top down,
    adding up to ``bar``) and ``radius`` the screen's corners."""
    canvas: tuple[int, int]
    page: tuple[int, int]
    u: float
    content: tuple[int, int, int, int]
    window: tuple[int, int, int, int] | None
    bar: int
    radius: int
    passthrough: bool
    device: str | None = None
    strips: tuple[tuple[str, int], ...] = ()
    # A captioned phone's caption sits beside it, left-aligned: the caption box's widest
    # extent in px from the left margin (0: the caption is centred, as always).
    caption_side: int = 0


BAR = 40  # CSS px, the browser window's title bar
MAIL_HEADER = 96  # CSS px, the mail window's header (From, To, Subject) under its title bar
# The header block's padding (top: the lines sit right under the title bar; bottom: above the
# divider), line height and gap between lines, in CSS px: three lines fill MAIL_HEADER
# exactly; fewer give a shorter block (mail_header_height).
MAIL_PAD_TOP, MAIL_PAD_BOTTOM, MAIL_LINE, MAIL_GAP = 4, 14, 22, 6
MAIL_LINES = ("from", "to", "date")  # the header block's lines; the subject is the title
DEVICE_WINDOWS = ("phone", "tablet")  # internal windows: a device body around the screen
BEZEL = {"phone": 0.025, "tablet": 0.035}  # of the screen's short side
BODY_RADIUS = {"phone": 0.10, "tablet": 0.07}  # of the body's short side
CAMERA = 0.4  # the camera dot's diameter over the bezel


# The caption band (compose-side): a framed scene with a caption is fitted into the canvas
# less a band at the caption's edge, so the frame never runs under the caption box. The band
# is the caption's margin, its box (one line by default: caption.html has 12 px padding above
# and below and line-height 1.25; a caption whose measured box is taller than that, because
# it wraps or its template is padded more, passes the measured height) and a gap, in CSS px times ``u``.
CAPTION_PAD_Y = 12
CAPTION_LINE_HEIGHT = 1.25
CAPTION_GAP = 16
_CAPTION_SIZE = CaptionLook().size
# Beside a phone the caption is as wide as the canvas left of the phone less the left margin
# and this buffer (CSS px: 48 px at 1080p); with less than SIDE_MIN left (a portrait canvas)
# the phone takes the caption band like the other frames.
SIDE_BUFFER = 32
SIDE_MIN = 160


def caption_line_box(look: CaptionLook) -> float:
    """The one-line caption box's height in CSS px at the look's ``size`` (a size outside
    12-96 counts as the default, as the caption page does)."""
    size = look.size if type(look.size) is int and 12 <= look.size <= 96 else _CAPTION_SIZE
    return 2 * CAPTION_PAD_Y + size * CAPTION_LINE_HEIGHT


def caption_band(look: CaptionLook, height: float | None = None) -> float:
    """The caption band in CSS px: ``margin`` + the caption box + ``CAPTION_GAP``. The box is
    one line at ``size`` unless ``height`` (the measured box of the tallest caption, CSS px)
    is given and taller."""
    box = max(caption_line_box(look), height or 0)
    return look.margin + box + CAPTION_GAP


def has_caption(scene: "Scene") -> bool:
    """Whether the scenario gives the scene a caption with some text: its own ``caption``, a
    step's ``caption:`` or a ``caption`` step. Captions a hook sets with ``ctx.caption`` are
    in the recorded timeline: ``cache.scene_captioned`` adds them."""
    texts = [scene.caption, *(step.arg if step.verb == "caption" else step.caption
                              for step in scene.steps)]
    return any(isinstance(text, str) and text.strip() for text in texts)


def captioned_frame(settings: Settings, scene: "Scene | None",
                    hook_captions: "Iterable[str]" = ()) -> bool:
    """Whether a scene's caption is laid out around its frame (``layout(captioned=True)``):
    it draws a frame (any window: browser, plain, mail or a device) and has a caption, from
    the scenario or among ``hook_captions`` (the texts its timeline logged from hooks).
    Cards (``None``) never do."""
    if scene is None or settings.frame.window == "none":
        return False
    return has_caption(scene) or any(text.strip() for text in hook_captions)


def _insets(settings: Settings, u: float, captioned: bool,
            caption_height: float | None = None) -> tuple[int, int]:
    """The (top, bottom) insets in px: the padding, or on the caption's edge of a captioned
    frame the caption band when it is larger."""
    pad = round(settings.frame.padding * u)
    if not captioned or settings.frame.window == "none":
        return pad, pad
    band = max(pad, math.ceil(caption_band(settings.caption, caption_height) * u))
    return (band, pad) if settings.caption.position == "top" else (pad, band)


def _no_room(frame: FrameLook, width: int, height: int, captioned: bool = False) -> ValueError:
    what = (f"style.frame.padding {frame.padding} and the caption band" if captioned
            else f"style.frame.padding {frame.padding}")
    return ValueError(f"{what} leave{'' if captioned else 's'} no room for the page on "
                      f"the {width}x{height} canvas")


def mail_header_height(header: Mapping[str, str]) -> int:
    """The mail window's header block in CSS px for ``header``: just tall enough for its
    From, To and Date lines (a missing one is not drawn), 0 with none."""
    lines = sum(1 for key in MAIL_LINES if header.get(key))
    if not lines:
        return 0
    return MAIL_PAD_TOP + MAIL_PAD_BOTTOM + lines * MAIL_LINE + (lines - 1) * MAIL_GAP


def layout(settings: Settings, viewport: tuple[int, int], scale: int,
           screen: tuple[int, int] | None = None, strips: tuple[tuple[str, int], ...] = (),
           mail_header: int = MAIL_HEADER, captioned: bool = False,
           caption_height: float | None = None) -> Geometry:
    """Contain the page in the canvas inside the frame's padding and title bar, centred
    (spec 6.1). Sizes in CSS px are multiplied by the UI scale ``u``. Raises ValueError when
    the padding leaves no room for the page.

    ``viewport`` is the scenario's: it sets the canvas and ``u``. The device windows
    (``phone``, ``tablet``) need ``screen``, the device's viewport in CSS px (or an image's
    px size), and give the screen's top to ``strips``, the bars over the page as
    ``(kind, CSS px)`` top down (``devices.top_strips``); the other windows ignore both. The mail window's header block is ``mail_header`` CSS px
    (``mail_header_height``).

    ``captioned``: the scene has a caption. A phone then keeps its size and place and the
    caption goes beside it (``caption_side``: the room left of the phone less the margin
    and ``SIDE_BUFFER``), unless that leaves under ``SIDE_MIN``. Any other frame (and a
    phone without that room) is fitted clear of the caption band at the caption's edge
    (``caption_band``): the band takes the place of the padding on that edge when it is
    larger, and the frame is centred in what is left. ``caption_height`` is the measured box
    of the scene's tallest caption in CSS px: the band holds it when it is taller than one
    line (``None``: one line). Unframed layouts ignore it. Only the
    frame's place and size change, never the page."""
    width, height = canvas_size(settings.output, viewport, scale)
    u = min(width, height) / min(viewport)
    frame = settings.frame
    top, bottom = _insets(settings, u, captioned, caption_height)
    banded = (top, bottom) != (round(frame.padding * u),) * 2
    if frame.window in DEVICE_WINDOWS:
        if screen is None:
            raise ValueError(f"the {frame.window} window needs the screen size")
        if captioned and frame.window == "phone":  # the caption beside the phone, if it fits
            geo = _device_layout(frame, (width, height), u, screen, strips, scale)
            side = (geo.window[0] - round(settings.caption.margin * u)
                    - round(SIDE_BUFFER * u))
            if side >= round(SIDE_MIN * u):
                return replace(geo, caption_side=side)
        return _device_layout(frame, (width, height), u, screen, strips, scale,
                              (top, bottom) if banded else None)
    page = (viewport[0] * scale, viewport[1] * scale)
    windowed = frame.window != "none"
    bar = (round(BAR * u) if frame.window == "browser"
           else round((BAR + mail_header) * u) if frame.window == "mail" else 0)
    pad = round(frame.padding * u)
    room = (width - 2 * pad, height - top - bottom - bar)
    if room[0] < 2 or room[1] < 2:
        raise _no_room(frame, width, height, banded)
    k = min(room[0] / page[0], room[1] / page[1])
    cw, ch = _even(page[0] * k), _even(page[1] * k)
    wx, wy = (width - cw) // 2, (height - ch - bar) // 2
    if banded:  # centred between the insets, not on the canvas
        wy = top + (height - top - bottom - ch - bar) // 2
    return Geometry(
        canvas=(width, height), page=page, u=u, content=(wx, wy + bar, cw, ch),
        window=(wx, wy, cw, ch + bar) if windowed else None, bar=bar,
        radius=round(frame.radius * u) if windowed else 0,
        passthrough=(width, height) == page and not windowed and pad == 0)


def _device_layout(frame: FrameLook, canvas: tuple[int, int], u: float,
                   screen: tuple[int, int], strips: tuple[tuple[str, int], ...],
                   scale: int, insets: tuple[int, int] | None = None) -> Geometry:
    """A device's body (``window``) contained in the canvas inside the padding (``insets``:
    the top and bottom ones when a caption band replaces the padding there), centred, its
    screen (the ``strips``, ``bar`` high, over ``content``) inside the bezel. Bezel and corner
    radius are fractions of the fitted size, never of ``u``, so a device keeps its
    proportions at any canvas. Each strip's edges are its CSS edges scaled to the screen and
    rounded, so the strips add up to ``bar`` exactly."""
    device, (width, height) = frame.window, canvas
    header = sum(px for _, px in strips)
    if any(px < 0 for _, px in strips) or not 0 <= header < screen[1]:
        raise ValueError(f"the top bars ({header} px) do not fit the "
                         f"{screen[0]}x{screen[1]} screen")
    pad = round(frame.padding * u)
    top, bottom = insets if insets is not None else (pad, pad)
    room = (width - 2 * pad, height - top - bottom)
    if room[0] < 2 or room[1] < 2:
        raise _no_room(frame, width, height, insets is not None)
    m, kb = min(screen), BEZEL[device]
    f = min(room[0] / (screen[0] + 2 * kb * m), room[1] / (screen[1] + 2 * kb * m))
    bezel = max(1, round(kb * m * f))
    # Rounding the screen to even and the bezel to whole px can overshoot the room by 1 px:
    # the screen gives way (down to even), so the body stays inside the padding.
    sw = min(_even(screen[0] * f), _floor_even(room[0] - 2 * bezel))
    sh = min(_even(screen[1] * f), _floor_even(room[1] - 2 * bezel))
    bw, bh = sw + 2 * bezel, sh + 2 * bezel
    bx, by = (width - bw) // 2, (height - bh) // 2
    if insets is not None:  # centred between the insets, not on the canvas
        by = top + (height - top - bottom - bh) // 2
    body_radius = round(BODY_RADIUS[device] * min(bw, bh))
    edges, css = [0], 0
    for _, px in strips:
        css += px
        edges.append(round(css * sh / screen[1]))
    shown = tuple((kind, b - a) for (kind, _), a, b in zip(strips, edges, edges[1:]))
    strip = edges[-1]
    return Geometry(
        canvas=canvas, page=(screen[0] * scale, (screen[1] - header) * scale), u=u,
        content=(bx + bezel, by + bezel + strip, sw, sh - strip), window=(bx, by, bw, bh),
        bar=strip, radius=max(0, body_radius - bezel), passthrough=False, device=device,
        strips=shown)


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
    and the compose fingerprint (through ``frame_asset``). The device and mail
    windows always draw one (their geometry needs the scene's screen, not asked here)."""
    if settings.frame.window in DEVICE_WINDOWS or settings.frame.window == "mail":
        return True
    try:
        geo = layout(settings, viewport, settings.output.scale)
    except ValueError:  # the build fails on it; hash the template as if drawn
        return True
    return not geo.passthrough and (geo.window is not None or settings.frame.background != "#000")


def frame_asset(settings: Settings, viewport: tuple[int, int]) -> str | None:
    """The page template the build draws a scene's frame with: ``device.html`` for the
    device windows, ``mail.html`` for the mail window, ``frame.html`` for a desktop frame
    (``draws_frame``), else None (nothing is drawn). The compose fingerprint hashes it."""
    window = settings.frame.window
    if window in DEVICE_WINDOWS:
        return "device.html"
    if window == "mail":
        return "mail.html"
    return "frame.html" if draws_frame(settings, viewport) else None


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
    from annai.render import _fill  # render imports cache, which imports this module
    u = geo.u
    background = _frame_background(look)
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


def _frame_background(look: FrameLook) -> str:
    """The CSS background of a frame page: an image inlined, else a colour re-checked (a
    FrameLook built in code never reaches the CSS unchecked), else black."""
    from annai.render import data_uri  # render imports cache, which imports this module
    background = look.background
    if isinstance(background, Path):
        return f'url("{data_uri(background)}") center/cover no-repeat'
    if not is_safe_color(background):
        return "#000"
    return background.strip()


# The device body and camera dot colours by theme.
_DEVICE_THEMES = {"light": ("#e4e5ea", "#9a9ca5"), "dark": ("#1b1b1f", "#3a3a40")}
# The 1 CSS px ring drawn outside the body by theme: light on a dark body, dark on a light one.
_RIM_COLORS = {"light": "rgba(0,0,0,.12)", "dark": "rgba(255,255,255,.18)"}


def _sender(value: str, bold: bool) -> str:
    """An escaped ``From`` value. Bold: the display name in ``<b>`` and ``<address>`` muted
    (no name: the address bold). Not bold: the display name, else the address."""
    name, address = parseaddr(value)
    if not name and not address:
        name = value
    if not bold:
        return html.escape(name or address)
    if not name:
        return f"<b>{html.escape(address)}</b>"
    shown = f"<b>{html.escape(name)}</b>"
    return shown + (f' <span class="muted">{html.escape(f"<{address}>")}</span>' if address else "")


# The status bar by theme: (background, glyphs). Light: dark glyphs on the address bar's
# colour (the theme's bar colour); dark: white glyphs on near-black.
_STATUS_THEMES = {"light": ("#e9e9ee", "#1c1c22"), "dark": ("#0b0b0e", "#fff")}
# The status bar's glyphs: signal (four bars), Wi-Fi and a battery about 80% full, drawn in
# the text colour. Inline SVG without a namespace URL: the page loads nothing.
_SIGNAL = ('<svg viewBox="0 0 18 12"><rect x="0" y="8" width="3" height="4" rx=".8"/>'
           '<rect x="5" y="5.5" width="3" height="6.5" rx=".8"/>'
           '<rect x="10" y="3" width="3" height="9" rx=".8"/>'
           '<rect x="15" y="0" width="3" height="12" rx=".8"/></svg>')
_WIFI = ('<svg viewBox="0 0 16 12"><g fill="none" stroke="currentColor" stroke-width="1.8" '
         'stroke-linecap="round"><path d="M1.2 4.3a10 10 0 0 1 13.6 0"/>'
         '<path d="M3.6 6.9a6.4 6.4 0 0 1 8.8 0"/></g><circle cx="8" cy="10" r="1.7"/></svg>')
_BATTERY = ('<svg viewBox="0 0 27 12"><rect x=".6" y=".6" width="22.8" height="10.8" rx="3" '
            'fill="none" stroke="currentColor" stroke-width="1.2" opacity=".45"/>'
            '<rect x="2.4" y="2.4" width="15.4" height="7.2" rx="1.6"/>'
            '<rect x="24.4" y="3.8" width="1.8" height="4.4" rx=".9" opacity=".45"/></svg>')
_LOCK = ('<svg viewBox="0 0 10 12"><path d="M2.8 5.2V3.6a2.2 2.2 0 0 1 4.4 0v1.6" '
         'fill="none" stroke="currentColor" stroke-width="1.4"/>'
         '<rect x=".8" y="5" width="8.4" height="6.6" rx="1.6"/></svg>')


def device_html(geo: Geometry, look: FrameLook, header: Mapping[str, str] | None = None,
                host: str | None = None, status: tuple[str, str] | None = None) -> str:
    """The frame page of a device window: the background over the canvas, the body at
    ``geo.window``, the screen (in the body colour: the page is pasted there) with its
    ``geo.strips`` stacked at its top, and the camera dot centred on the top bezel. The strips:
    ``status`` (the clock, signal, Wi-Fi and battery), ``address`` (a pill with a lock and
    ``host``, escaped) and ``mail`` (the email header strip of ``header``). ``status`` is the
    status bar's ``(background, glyphs)`` colours (an SMS scene's): used when both are safe
    colours, else the theme's. Rendered at device scale ``geo.u`` like ``frame_html``: every
    length is a canvas px divided by ``u``. Loads nothing by URL."""
    from annai.render import _fill  # render imports cache, which imports this module
    u = geo.u
    bx, by, bw, bh = geo.window or (0, 0, 0, 0)
    x, y, w, h = geo.content
    bezel = x - bx
    dot = max(2, round(CAMERA * bezel))
    body_color, camera_color = _DEVICE_THEMES.get(look.theme, _DEVICE_THEMES["light"])
    theme_bg, theme_fg = _THEMES.get(look.theme, _THEMES["light"])
    status_bg, status_fg = _STATUS_THEMES.get(look.theme, _STATUS_THEMES["light"])
    if status is not None and all(is_safe_color(c) for c in status):
        status_bg, status_fg = (c.strip() for c in status)

    def px(v: float) -> str:  # canvas px to CSS px (``_css_px`` writes 0 as a bare "px")
        text = _css_px(v / u)
        return "0px" if text == "px" else text

    strips, top, mail = [], 0, 0
    for kind, height in geo.strips:
        place = f'style="top: {px(top)}; height: {px(height)}"'
        if kind == "status":
            strips.append(
                f'<div id="status" {place}><span id="clock" style="font-size: '
                f'{px(0.5 * height)}">9:41</span><span id="glyphs" style="height: '
                f'{px(0.42 * height)}; gap: {px(0.18 * height)}">'
                f"{_SIGNAL}{_WIFI}{_BATTERY}</span></div>")
        elif kind == "address":
            pill = 32 / 44 * height
            strips.append(
                f'<div id="address" {place}><div id="pill" style="height: {px(pill)}; '
                f"margin: 0 {px(8 / 44 * height)}; border-radius: {px(pill / 2)}; "
                f'font-size: {px(0.34 * height)}; gap: {px(0.12 * height)}">'
                f'<span id="lock" style="height: {px(0.3 * height)}">{_LOCK}</span>'
                f'<span id="host">{html.escape(host or "")}</span></div></div>')
        elif kind == "mail":
            mail, shown = height, header or {}
            rows = []
            if shown.get("subject"):
                rows.append(f'<div id="subject">{html.escape(shown["subject"])}</div>')
            meta = [part for part in (
                _sender(shown["from"], bold=False) if shown.get("from") else "",
                html.escape(shown["date"]) if shown.get("date") else "") if part]
            if meta:
                rows.append(f'<div id="meta">{" · ".join(meta)}</div>')
            strips.append(f'<div id="strip" {place}>' + "".join(rows) + "</div>")
        top += height

    return _fill("device.html", {
        "width": px(geo.canvas[0]), "height": px(geo.canvas[1]),
        "background": _frame_background(look),
        "body_x": px(bx), "body_y": px(by), "body_w": px(bw), "body_h": px(bh),
        "body_radius": px(bezel + geo.radius), "body_color": body_color,
        "rim_color": _RIM_COLORS.get(look.theme, _RIM_COLORS["light"]),
        "shadow": (f"0 {px(0.02 * bh)} {px(0.05 * bh)} rgba(0,0,0,.45)"
                   if look.shadow and geo.window is not None else "none"),
        "screen_x": px(x), "screen_y": px(y - geo.bar), "screen_w": px(w),
        "screen_h": px(h + geo.bar), "screen_radius": px(geo.radius),
        "camera_x": px(bx + bw / 2 - dot / 2), "camera_y": px(by + bezel / 2 - dot / 2),
        "camera_d": px(dot), "camera_color": camera_color,
        "theme_bg": theme_bg, "theme_fg": theme_fg,
        "status_bg": status_bg, "status_fg": status_fg,
        "strip_pad": px(0.05 * w),
        "status_pad": px(max(geo.radius, 0.05 * w)),  # clear of the screen's rounded corners
        "strip_gap": px(0.04 * mail),
        "subject_size": px(0.27 * mail), "meta_size": px(0.21 * mail),
        "divider": _css_px(1 / u),  # one device px, as mail.html's
        "strips": "".join(strips),
    })


def mail_html(geo: Geometry, look: FrameLook, header: Mapping[str, str]) -> str:
    """The frame page of the mail window: the window as ``frame_html`` draws it (radius,
    shadow, theme) without traffic lights or URL field, the subject centred in its title bar
    (``BAR`` CSS px), then the header block (``geo.bar`` less the title bar) of From (name
    bold, ``<address>`` muted), To and Date lines over a divider. A missing value drops its line. Loads nothing by URL."""
    from annai.render import _fill  # render imports cache, which imports this module
    u = geo.u
    wx, wy, ww, wh = geo.window or (0, 0, 0, 0)
    theme_bg, theme_fg = _THEMES.get(look.theme, _THEMES["light"])
    bar = round(BAR * u)
    lines = []
    for key, label in zip(MAIL_LINES, ("From:", "To:", "Date:")):
        value = header.get(key)
        if not value:
            continue
        shown = _sender(value, bold=True) if key == "from" else html.escape(value)
        lines.append(f'<div class="line"><span class="key">{label}</span> {shown}</div>')
    return _fill("mail.html", {
        "width": _css_px(geo.canvas[0] / u), "height": _css_px(geo.canvas[1] / u),
        "background": _frame_background(look),
        "window_x": _css_px(wx / u), "window_y": _css_px(wy / u),
        "window_w": _css_px(ww / u), "window_h": _css_px(wh / u),
        "radius": _css_px(geo.radius / u),
        "shadow": _SHADOW if look.shadow and geo.window is not None else "none",
        "theme_bg": theme_bg, "theme_fg": theme_fg,
        "bar": _css_px(bar / u), "header": _css_px((geo.bar - bar) / u),
        "divider": _css_px(1 / u),
        "subject": html.escape(header.get("subject") or ""), "lines": "".join(lines),
    })


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(parts) -> tuple[str, int | None]:
    """``(hostname lowercased, port)`` of a split URL, a missing port being the scheme's
    default (``http://localhost`` is ``localhost:80``); a bad port counts as none."""
    try:
        port = parts.port
    except ValueError:
        port = None
    else:
        if port is None:
            port = _DEFAULT_PORTS.get(parts.scheme.lower())
    return (parts.hostname or "").lower(), port


def _shown_url(base_url: str, path: str, host: str | None = None) -> str:
    """The URL as the browser went to it (``recorder.url``), without the scheme and without
    any ``user:password@`` (it would be burnt into the video); query and fragment are kept,
    as a browser's address bar shows them. ``host`` (``frame.host``) takes the place of the
    host:port when that equals ``base_url``'s; any other host is shown as is."""
    path = str(path)
    full = path if _SCHEME.match(path) else base_url.rstrip("/") + "/" + path.lstrip("/")
    parts = urlsplit(full)
    if not parts.netloc:
        return _SCHEME.sub("", full, count=1)
    name = parts.hostname or ""
    if ":" in name:  # IPv6
        name = f"[{name}]"
    try:
        port = parts.port
    except ValueError:  # not a number: leave it out rather than fail the build
        port = None
    text = name + (f":{port}" if port is not None else "")
    if host and _origin(parts) == _origin(urlsplit(base_url)):
        text = host
    text += parts.path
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
    base, host = sc.site.base_url, effective_settings(sc).frame.host
    out: list[tuple[float, str | None]] = [
        (0.0, _shown_url(base, s.start, host) if s.start else None)]
    for index, t in sorted(tl.steps, key=lambda e: e[1]):
        if not 1 <= index <= len(s.steps) or s.steps[index - 1].verb != "go":
            continue
        at, text = max(0.0, round(t - tl.start, 3)), _shown_url(base, s.steps[index - 1].arg, host)
        if at <= out[-1][0]:
            out[-1] = (out[-1][0], text)
        else:
            out.append((at, text))
    return out


def _host_only(text: str) -> str:
    """A shown URL (``_shown_url``) without its path, query and fragment: the host."""
    return re.split(r"[/?#]", text, maxsplit=1)[0]


def address_segments(sc: "Scenario", scene: str,
                     tl: "Timeline | None") -> list[tuple[float, str | None]]:
    """A touch web scene's address bar text over time, ``(start, text)`` as ``url_segments``
    gives it, with the host only (``frame.host`` aliasing applies); a fixed-text ``url:`` is
    shown as is. Consecutive equal hosts are one segment. Without a timeline: the start's."""
    url = effective_settings(sc).frame.url
    if isinstance(url, str):
        return [(0.0, url)]
    segments = url_segments(sc, scene, tl)
    if tl is None and url is not False:  # url_segments has no start page without a timeline
        start, host = sc.scenes[scene].start, effective_settings(sc).frame.host
        segments = [(0.0, _shown_url(sc.site.base_url, start, host) if start else None)]
    out: list[tuple[float, str | None]] = []
    for at, text in segments:
        host = _host_only(text) if text is not None else None
        if not out or out[-1][1] != host:
            out.append((at, host))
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
            self._apply_spotlight(src, spot[0], plan.dim, spot[1], plan.spot_radius_at(t),
                                  out_buf=page)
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

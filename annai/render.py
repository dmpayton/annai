"""Render captions, title cards and HTML stills to cached PNGs with headless Chromium."""

import base64
import hashlib
import html
import mimetypes
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from annai.cache import clip_dir
from annai.models import (
    PLACEHOLDER, Card, Scenario, Style, effective_style, is_image_background, is_safe_color, is_safe_font,
)
from annai.settings import DEFAULT_SETTINGS, CaptionLook
from annai.sprites import DEFAULT_ACCENT

ASSETS = Path(__file__).parent / "assets"
# The page templates RenderJob.key hashes: listed, not globbed, so a new asset file leaves keys alone.
RENDER_ASSETS = ("caption.html", "card.html")
DEFAULT_FONT = '"Inter", "Helvetica Neue", Arial, sans-serif'
CAPTION_SHADOW = 24
CAPTION_BOTTOM = 22
BLUR_PX = 9
ELEMENT_TIMEOUT_MS = 5000
OFFLINE_TIMEOUT_MS = 15000  # an offline render's waits (load, screenshot)
DEFAULT_TEXT_COLOR = "#fff"
# The built-in card's sheen over a flat accent, and the scrim that keeps text readable on an image.
_SHEEN = "linear-gradient(160deg, rgba(255,255,255,.12), rgba(0,0,0,.28))"
_SCRIM = "linear-gradient(rgba(0,0,0,.25), rgba(0,0,0,.55))"


class RenderError(Exception):
    pass


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def _fill_text(text: str, values: dict[str, str]) -> str:
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], text)


def _fill(template: str, values: dict[str, str]) -> str:
    return _fill_text(_asset(template), values)


def _safe_color(value: str | None, default: str) -> str:
    return value.strip() if is_safe_color(value) else default


def safe_accent(style: Style) -> str:
    return _safe_color(style.accent, DEFAULT_ACCENT)


def safe_font(style: Style) -> str:
    value = style.caption_font
    return f"{value.strip()}, {DEFAULT_FONT}" if is_safe_font(value) else DEFAULT_FONT


@dataclass(frozen=True)
class CardLook:
    """Resolved, sanitized styling for one built-in or template card."""

    accent: str
    background_css: str  # a CSS ``background`` value
    text_color: str
    font: str
    logo_uri: str | None
    template: Path | None


def card_look(sc: Scenario, card: Card) -> CardLook:
    """Resolve a card's look: card keys, then the scenario ``style`` (bases merged in), then defaults.
    Values are sanitized again here, so a Card built in code cannot inject CSS."""
    style = effective_style(sc)
    accent = _safe_color(card.accent or style.accent, DEFAULT_ACCENT)
    background = (card.background or "").strip()
    if is_safe_color(background):  # colour first, as the loader decides
        background_css = background
    elif background and is_image_background(background) and Path(background).is_file():
        background_css = f'url("{data_uri(Path(background))}") center/cover no-repeat'
    else:
        background_css = f"{_SHEEN}, {accent}"
    logo = style.logo if card.logo is None else card.logo
    return CardLook(
        accent=accent,
        background_css=background_css,
        text_color=_safe_color(card.text_color, DEFAULT_TEXT_COLOR),
        font=safe_font(Style(caption_font=card.font or style.caption_font)),
        logo_uri=data_uri(logo) if logo else None,
        template=style.card_template,
    )


def render_card(card: Card, look: CardLook, viewport: tuple[int, int]) -> str:
    """Full-viewport card HTML from ``look.template`` (a user file) or the built-in card.html.

    Every value is escaped or was sanitized by ``card_look``. Assets a custom template loads by
    URL are not part of the HTML, so the render cache does not see them change."""
    width, height = viewport
    logo = f'<img class="logo" src="{html.escape(look.logo_uri, quote=True)}" alt="">' if look.logo_uri else ""
    subtitle = f'<p class="subtitle">{html.escape(card.subtitle)}</p>' if card.subtitle else ""
    background = look.background_css
    if look.template is None and background.startswith("url("):
        background = f"{_SCRIM}, {background}"  # built-in only: keep the title readable on an image
    values = {
        "width": f"{int(width)}px",
        "height": f"{int(height)}px",
        "accent": look.accent,
        "background": background,
        "text_color": look.text_color,
        "font": look.font,
        "title": html.escape(card.card or ""),
        "subtitle": subtitle,
        "logo": logo,
    }
    if look.template is None:
        return _fill("card.html", values)
    try:
        return _fill_text(look.template.read_text(encoding="utf-8"), values)
    except KeyError as exc:
        raise RenderError(f"card template {look.template}: unknown placeholder {{{{{exc.args[0]}}}}}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise RenderError(f"card template {look.template}: {exc}") from None


_DEFAULT_CAPTION = CaptionLook()
_DEFAULT_MAX_WIDTH = "min(1500px, 90vw)"
_PERCENT_WIDTH = re.compile(r"^(\d{1,3})%$")


def _caption_values(look: CaptionLook) -> dict[str, str]:
    """The look's CSS values, each re-checked here (a CaptionLook built in code is not trusted):
    a value that fails its check falls back to the default."""
    size = look.size if type(look.size) is int and 12 <= look.size <= 96 else _DEFAULT_CAPTION.size
    max_width = _DEFAULT_MAX_WIDTH
    if type(look.max_width) is int and 200 <= look.max_width <= 4000:
        max_width = f"{look.max_width}px"
    elif isinstance(look.max_width, str) and (m := _PERCENT_WIDTH.match(look.max_width)):
        if 10 <= int(m.group(1)) <= 100:
            max_width = f"{int(m.group(1))}vw"
    return {
        "size": f"{size}px",
        "color": _safe_color(look.color, _DEFAULT_CAPTION.color),
        "background": _safe_color(look.background, _DEFAULT_CAPTION.background),
        "max_width": max_width,
    }


def _side_width(max_width: str, side: int) -> str:
    """The caption's max width beside a phone: ``side`` px, or the user's ``max_width`` when
    that is narrower (a px value is compared here, a vw share in CSS with ``min()``)."""
    if max_width == _DEFAULT_MAX_WIDTH:
        return f"{side}px"
    if max_width.endswith("px"):
        return f"{min(int(max_width[:-2]), side)}px"
    return f"min({max_width}, {side}px)"


def caption_html(text: str, style: Style, viewport: tuple[int, int],
                 look: CaptionLook = DEFAULT_SETTINGS.caption, side: int | None = None) -> str:
    """Transparent page whose ``#wrap`` holds the caption box plus room for its shadow.

    With ``look.template`` (a user file) the page is the template filled in one pass: ``{{text}}``
    is HTML-escaped, every other value is sanitized. The placeholders are meant for ``<style>``
    and text context: ``{{font}}`` contains double quotes, so it does not belong in a
    double-quoted attribute. ``{{size}}`` and ``{{max_width}}`` are CSS lengths (``31px``,
    ``min(1500px, 90vw)``), ``{{width}}`` is ``1920px`` and ``{{shadow}}`` a bare number of px.
    A template may load URLs; those are neither offline nor fingerprinted.

    Otherwise ``caption.html`` is filled as always; only if a size, colour or width differs from
    the default is one ``<style>#box{...}</style>`` block with just those properties inserted
    before ``</head>`` (with defaults the string is byte for byte what it always was).

    ``side``: the caption sits beside a phone, at most ``side`` CSS px wide (or the look's
    ``max_width`` when narrower), its text aligned to the start of its direction
    (``dir="auto"``, ``text-align: start``) and long words broken (``overflow-wrap``). A template gets
    the width as ``{{max_width}}``; its direction and alignment are its own."""
    values = {
        "width": f"{int(viewport[0])}px",
        "shadow": str(CAPTION_SHADOW),
        "font": safe_font(style),
        "text": html.escape(text),
    }
    mine = _caption_values(look)
    if side is not None:
        mine["max_width"] = _side_width(mine["max_width"], max(1, int(side)))
    if look.template is not None:
        values.update(mine, accent=safe_accent(style))
        try:
            return _fill_text(look.template.read_text(encoding="utf-8"), values)
        except KeyError as exc:
            raise RenderError(
                f"caption template {look.template}: unknown placeholder {{{{{exc.args[0]}}}}}") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise RenderError(f"caption template {look.template}: {exc}") from None
    page = _fill("caption.html", values)
    default = _caption_values(_DEFAULT_CAPTION)
    props = [f"{css}:{mine[key]}" for css, key in (
        ("font-size", "size"), ("color", "color"), ("background", "background"),
        ("max-width", "max_width")) if mine[key] != default[key]]
    if side is not None:  # the text follows its own direction (dir="auto"); long words wrap
        props += ["text-align:start", "overflow-wrap:anywhere"]
        page = page.replace('<div id="box">', '<div id="box" dir="auto">', 1)
    if not props:
        return page
    return page.replace("</head>", f"<style>#box{{{';'.join(props)}}}</style></head>", 1)


def caption_position(size: tuple[int, int], canvas: tuple[int, int], *, position: str = "bottom",
                     margin: int = CAPTION_BOTTOM, u: float = 1.0,
                     align: str = "center") -> tuple[int, int]:
    """Top-left of a caption PNG of ``size`` on ``canvas``, centred (``align="left"``: the
    box's left edge ``margin * u`` from the left edge, as beside a phone). The box's edge sits
    ``margin * u`` from the bottom (default) or top edge; the PNG carries ``CAPTION_SHADOW * u``
    px of shadow padding around the box."""
    (w, h), (cw, ch) = size, canvas
    shadow = round(CAPTION_SHADOW * u)
    x = round(margin * u) - shadow if align == "left" else (cw - w) // 2
    if position == "top":
        return (x, round(margin * u) - shadow)
    return (x, ch - h - round(margin * u) + shadow)


def data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0]
    if path.suffix.lower() == ".svg":
        mime = "image/svg+xml"
    return f"data:{mime or 'application/octet-stream'};base64,{base64.b64encode(path.read_bytes()).decode()}"


def still_html(path: Path) -> str:
    return (
        "<!doctype html><html><head><style>html,body{margin:0;height:100%;background:#000}"
        "img{display:block;width:100vw;height:100vh;object-fit:contain}</style></head>"
        f'<body><img src="{data_uri(path)}" alt=""></body></html>'
    )


def render_dir(sc: Scenario) -> Path:
    return clip_dir(sc) / "render"


@dataclass(frozen=True)
class RenderJob:
    """One PNG to render. For file jobs the key hashes the HTML file's path and bytes,
    not any assets (images, CSS, scripts) it links to. ``viewport`` is in CSS px; the page
    renders with device scale factor ``scale``, so the PNG is ``scale`` times as large."""

    html: str | None
    file: Path | None
    viewport: tuple[int, int]
    element: str | None
    transparent: bool
    blur: tuple[str, ...] = ()
    scale: float = 1.0
    # Untrusted HTML (an email body): rendered with JavaScript off and nothing fetched but
    # ``data:`` URIs and, for a file job, files in the file's own folder (``render_all``).
    offline: bool = False
    # Who the PNG is for (``scene m``), named in an offline render's errors. Not in the key,
    # and not compared: equal jobs stay one render.
    label: str | None = field(default=None, compare=False)

    def __post_init__(self):
        if (self.html is None) == (self.file is None):
            raise ValueError("exactly one of html and file must be set")

    @property
    def key(self) -> str:
        h = hashlib.sha256()

        def part(data: bytes) -> None:
            h.update(len(data).to_bytes(8, "big"))
            h.update(data)

        if self.html is not None:
            part(b"html")
            part(self.html.encode())
        else:
            part(b"file")
            # The path too: identical pages in other folders load other relative assets.
            part(str(self.file.resolve()).encode())  # type: ignore[union-attr]
            part(self.file.read_bytes())  # type: ignore[union-attr]
        part(f"{self.viewport[0]}x{self.viewport[1]}".encode())
        part((self.element or "").encode())
        part(b"T" if self.transparent else b"F")
        if self.blur:
            part(f"blur:{BLUR_PX}".encode())
        for sel in self.blur:
            part(sel.encode())
        if self.scale != 1:  # hashed only when not 1: keys made before scale existed stay put
            part(f"scale:{float(self.scale)!r}".encode())
        if self.offline:  # hashed only when set: every other key stays put
            part(b"offline")
        for name in RENDER_ASSETS:
            part(name.encode())
            part((ASSETS / name).read_bytes())
        return h.hexdigest()


def _blur_css(blur: tuple[str, ...]) -> str:
    return "".join(f"{sel}{{filter:blur({BLUR_PX}px) !important}}\n" for sel in blur if sel.strip())


def _shoot(page, job: RenderJob, target: Path) -> None:
    if job.html is not None:
        page.set_content(job.html)
    else:
        page.goto(job.file.as_uri())  # type: ignore[union-attr]
    if job.blur:
        try:
            page.add_style_tag(content=_blur_css(job.blur))
        except Exception as exc:
            raise RenderError(f"bad blur selector in {list(job.blur)!r}: {exc}") from exc
    _capture(page, job, target)


def _capture(page, job: RenderJob, target: Path) -> None:
    part = target.with_name(target.name + ".part")
    try:
        if job.element:
            try:
                page.locator(job.element).screenshot(
                    path=str(part), omit_background=job.transparent, type="png", timeout=ELEMENT_TIMEOUT_MS)
            except PlaywrightTimeoutError as exc:
                raise RenderError(f"element {job.element!r} not found or not visible") from exc
        else:
            page.screenshot(path=str(part), omit_background=job.transparent, type="png")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


# An offline context's proxy: nothing listens there, so a connection the route never sees
# (``<link rel=preconnect>``, a DNS prefetch) goes nowhere either. Loopback included.
_DEAD_PROXY = {"server": "http://127.0.0.1:9", "bypass": "<-loopback>"}


def _file_path(url: str) -> Path | None:
    """The resolved path a local ``file:`` URL names, else None."""
    parts = urlsplit(url)
    if parts.scheme.lower() != "file" or parts.netloc not in ("", "localhost"):
        return None
    try:
        return Path(url2pathname(parts.path)).resolve()
    except (OSError, ValueError):
        return None


# The ``file:`` requests an offline ``.html`` still may make in its own folder: what a page
# shows by itself. A frame, object or document load could show a sibling file as text.
_FILE_TYPES = ("image", "stylesheet", "font")


def _offline_route(document: Path | None):
    """The route handler of an offline render, navigations first: the top frame's first load
    of ``document`` (a file job's page) goes through, once; every other navigation, a later
    load of ``document`` (a self refresh, which would drop the blur sheet) and a subframe's
    too, gets an empty 204 (the browser stays on the page, a frame stays blank). Then ``data:``
    URLs load, and images, stylesheets and fonts that are files in the document's folder
    (symlinks resolved; never a directory); every other request is aborted. Every request is
    answered, so nothing waits on the handler."""
    folder = document.parent if document is not None else None
    served = False

    def handle(route) -> None:
        nonlocal served
        try:
            request = route.request
            url = request.url
            path = _file_path(url)
            if request.is_navigation_request():
                if (not served and document is not None and path == document
                        and request.frame.parent_frame is None):
                    served = True
                    route.continue_()
                else:
                    route.fulfill(status=204, body="")
            elif url[:5].lower() == "data:" or (
                    folder is not None and path is not None and path.is_relative_to(folder)
                    and request.resource_type in _FILE_TYPES and path.is_file()):
                route.continue_()
            else:
                route.abort()
        except Exception:  # never leave a request hanging: refuse it
            try:
                route.abort()
            except Exception:
                pass
    return handle


def _add_style(context, page, css: str) -> None:
    """Add ``css`` to the page's top frame as a stylesheet of its own, through the DevTools
    protocol: no script runs in the page (JavaScript is off), and nothing the document holds
    (an unclosed comment, ``<textarea>``, ``<template>``, ``<plaintext>``) can swallow it."""
    cdp = context.new_cdp_session(page)
    try:
        frame = cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
        cdp.send("DOM.enable")
        cdp.send("CSS.enable")
        sheet = cdp.send("CSS.createStyleSheet", {"frameId": frame})["styleSheetId"]
        cdp.send("CSS.setStyleSheetText", {"styleSheetId": sheet, "text": css})
    finally:
        cdp.detach()


def _shoot_offline(browser, job: RenderJob, target: Path) -> None:
    """Render an offline job in a context of its own: JavaScript off, every request through
    ``_offline_route``, a fresh page (``set_content`` keeps the page's URL, so a page used
    before would lend its folder to the body's relative URLs).

    No script runs in the page, Playwright's included (with JavaScript off a main-world
    evaluation never returns, so ``add_style_tag`` would block): the blur is added through
    the DevTools protocol, and every wait has a deadline (``OFFLINE_TIMEOUT_MS``); running
    out of it, or any other Playwright or protocol error, is a RenderError naming
    ``job.label`` (or the file). Nothing is written then (``_capture`` writes the PNG last)."""
    w, h = job.viewport
    extra = {"device_scale_factor": job.scale} if job.scale != 1 else {}
    what = job.label or (job.file.name if job.file is not None else "an email body")
    context = browser.new_context(viewport={"width": w, "height": h}, java_script_enabled=False,
                                  bypass_csp=True, proxy=_DEAD_PROXY, **extra)
    try:
        context.set_default_timeout(OFFLINE_TIMEOUT_MS)
        document = job.file.resolve() if job.file is not None else None
        context.route("**/*", _offline_route(document))
        page = context.new_page()
        try:
            if job.html is not None:
                page.set_content(job.html)
            else:
                page.goto(job.file.as_uri())  # type: ignore[union-attr]
            css = _blur_css(job.blur)
            if css:
                _add_style(context, page, css)
            _capture(page, job, target)
        except PlaywrightTimeoutError:
            raise RenderError(f"{what}: the offline render did not finish within "
                              f"{OFFLINE_TIMEOUT_MS / 1000:g} s") from None
        except PlaywrightError as exc:  # a DevTools protocol error too: fail closed, named
            raise RenderError(f"{what}: the offline render failed: {exc}") from exc
    finally:
        context.close()


def render_all(jobs: Iterable[RenderJob], cache: Path,
               executable: "str | None | Callable[[], str | None]") -> dict[RenderJob, Path]:
    """Render each job to ``cache/<key>.png``; Chromium starts only if a PNG is missing.
    ``executable`` may be a callable, called only when a browser is about to start.
    Offline jobs render in their own context each (``_shoot_offline``)."""
    paths = {job: cache / f"{job.key}.png" for job in jobs}
    todo = [job for job, path in paths.items() if not path.exists()]
    if not todo:
        return paths
    if callable(executable):
        executable = executable()
    cache.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=executable)
            try:
                pages: dict[tuple[tuple[int, int], float], object] = {}
                for job in todo:
                    if job.offline:
                        _shoot_offline(browser, job, paths[job])
                        continue
                    page = pages.get((job.viewport, job.scale))
                    if page is None:
                        w, h = job.viewport
                        extra = {"device_scale_factor": job.scale} if job.scale != 1 else {}
                        page = pages[(job.viewport, job.scale)] = browser.new_page(
                            viewport={"width": w, "height": h}, **extra)
                    _shoot(page, job, paths[job])
            finally:
                browser.close()
    except RenderError:
        raise  # already readable (bad blur selector, missing element)
    except Exception as exc:
        raise RenderError(f"Chromium render failed: {exc}") from exc
    return paths

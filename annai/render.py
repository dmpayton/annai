"""Render captions, title cards and HTML stills to cached PNGs with headless Chromium."""

import base64
import hashlib
import html
import mimetypes
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from annai.cache import clip_dir
from annai.models import (
    PLACEHOLDER, Card, Scenario, Style, effective_style, is_image_background, is_safe_color, is_safe_font,
)
from annai.sprites import DEFAULT_ACCENT

ASSETS = Path(__file__).parent / "assets"
# The page templates RenderJob.key hashes: listed, not globbed, so a new asset file leaves keys alone.
RENDER_ASSETS = ("caption.html", "card.html")
DEFAULT_FONT = '"Inter", "Helvetica Neue", Arial, sans-serif'
CAPTION_SHADOW = 24
CAPTION_BOTTOM = 22
BLUR_PX = 9
ELEMENT_TIMEOUT_MS = 5000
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
    """Resolve a card's look: card keys, then the scenario ``style``, then the site's, then defaults.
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


def caption_html(text: str, style: Style, viewport: tuple[int, int]) -> str:
    """Transparent page whose ``#wrap`` holds the caption box plus room for its shadow."""
    return _fill("caption.html", {
        "width": f"{int(viewport[0])}px",
        "shadow": str(CAPTION_SHADOW),
        "font": safe_font(style),
        "text": html.escape(text),
    })


def caption_position(size: tuple[int, int], viewport: tuple[int, int]) -> tuple[int, int]:
    """Top-left of a caption PNG of ``size`` so the box sits CAPTION_BOTTOM above the bottom edge."""
    (w, h), (vw, vh) = size, viewport
    return ((vw - w) // 2, vh - h - CAPTION_BOTTOM + CAPTION_SHADOW)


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
    not any assets (images, CSS, scripts) it links to."""

    html: str | None
    file: Path | None
    viewport: tuple[int, int]
    element: str | None
    transparent: bool
    blur: tuple[str, ...] = ()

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
        for name in RENDER_ASSETS:
            part(name.encode())
            part((ASSETS / name).read_bytes())
        return h.hexdigest()


def _shoot(page, job: RenderJob, target: Path) -> None:
    if job.html is not None:
        page.set_content(job.html)
    else:
        page.goto(job.file.as_uri())  # type: ignore[union-attr]
    if job.blur:
        css = "".join(f"{sel}{{filter:blur({BLUR_PX}px) !important}}\n" for sel in job.blur if sel.strip())
        try:
            page.add_style_tag(content=css)
        except Exception as exc:
            raise RenderError(f"bad blur selector in {list(job.blur)!r}: {exc}") from exc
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


def render_all(jobs: Iterable[RenderJob], cache: Path, executable: str | None) -> dict[RenderJob, Path]:
    """Render each job to ``cache/<key>.png``; Chromium starts only if a PNG is missing."""
    paths = {job: cache / f"{job.key}.png" for job in jobs}
    todo = [job for job, path in paths.items() if not path.exists()]
    if not todo:
        return paths
    cache.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=executable)
            try:
                pages: dict[tuple[int, int], object] = {}
                for job in todo:
                    page = pages.get(job.viewport)
                    if page is None:
                        w, h = job.viewport
                        page = pages[job.viewport] = browser.new_page(viewport={"width": w, "height": h})
                    _shoot(page, job, paths[job])
            finally:
                browser.close()
    except RenderError:
        raise  # already readable (bad blur selector, missing element)
    except Exception as exc:
        raise RenderError(f"Chromium render failed: {exc}") from exc
    return paths

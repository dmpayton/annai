"""Render captions, title cards and HTML stills to cached PNGs with headless Chromium."""

import base64
import hashlib
import html
import mimetypes
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from annai.cache import clip_dir
from annai.models import Card, Scenario, Style

ASSETS = Path(__file__).parent / "assets"
DEFAULT_ACCENT = "#2563eb"
DEFAULT_FONT = '"Inter", "Helvetica Neue", Arial, sans-serif'
CAPTION_SHADOW = 24
CAPTION_BOTTOM = 22
BLUR_PX = 9
ELEMENT_TIMEOUT_MS = 5000
# Colours go into a CSS declaration: allow hex, names and rgb()/hsl() forms only.
_SAFE_COLOR = re.compile(r"^[#\w\s.,%()/+-]+$")
_SAFE_FONT = re.compile(r"^[\w\s\"',.-]+$")


class RenderError(Exception):
    pass


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def _fill(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], _asset(template))


def safe_accent(style: Style) -> str:
    value = (style.accent or "").strip()
    return value if value and _SAFE_COLOR.match(value) else DEFAULT_ACCENT


def safe_font(style: Style) -> str:
    value = (style.caption_font or "").strip()
    if value and _SAFE_FONT.match(value):
        return f"{value}, {DEFAULT_FONT}"
    return DEFAULT_FONT


def render_card(card: Card, style: Style, viewport: tuple[int, int], logo_uri: str | None) -> str:
    """Full-viewport title card HTML. ``logo_uri`` may be a data: or file: URI."""
    width, height = viewport
    logo = f'<img class="logo" src="{html.escape(logo_uri, quote=True)}" alt="">' if logo_uri else ""
    subtitle = f'<p class="subtitle">{html.escape(card.subtitle)}</p>' if card.subtitle else ""
    return _fill("card.html", {
        "width": f"{int(width)}px",
        "height": f"{int(height)}px",
        "accent": safe_accent(style),
        "font": safe_font(style),
        "title": html.escape(card.card),
        "subtitle": subtitle,
        "logo": logo,
    })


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
    """One PNG to render. For file jobs the key hashes only the HTML file's bytes,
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
            part(self.file.read_bytes())  # type: ignore[union-attr]
        part(f"{self.viewport[0]}x{self.viewport[1]}".encode())
        part((self.element or "").encode())
        part(b"T" if self.transparent else b"F")
        if self.blur:
            part(f"blur:{BLUR_PX}".encode())
        for sel in self.blur:
            part(sel.encode())
        for asset in sorted(ASSETS.glob("*.html")):
            part(asset.name.encode())
            part(asset.read_bytes())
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
    except Exception as exc:
        raise RenderError(f"Chromium render failed: {exc}") from exc
    return paths

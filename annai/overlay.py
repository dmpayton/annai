"""In-page overlay script and title-card HTML.

The assets live in ``annai/overlay/`` (package data, shipped in the wheel).
"""

import html
import json
import re
from pathlib import Path

from annai.models import Card, Style

ASSETS = Path(__file__).parent / "overlay"
DEFAULT_ACCENT = "#2563eb"
DEFAULT_FONT = '"Inter", "Helvetica Neue", Arial, sans-serif'
# Colours go into a CSS declaration: allow hex, names and rgb()/hsl() forms only.
_SAFE_COLOR = re.compile(r"^[#\w\s.,%()/+-]+$")
_SAFE_FONT = re.compile(r"^[\w\s\"',.-]+$")


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def overlay_script(style: Style, blur: list[str]) -> str:
    """overlay.js with its config on the first line, for ``context.add_init_script``."""
    config = {"caption_font": style.caption_font, "accent": style.accent, "blur": list(blur)}
    # ensure_ascii escapes U+2028/2029; escaping "</" keeps it inert if ever inlined in HTML.
    line = json.dumps(config).replace("</", "<\\/")
    return f"window.__annai = {line};\n{_asset('overlay.js')}"


def _accent(style: Style) -> str:
    value = (style.accent or "").strip()
    return value if value and _SAFE_COLOR.match(value) else DEFAULT_ACCENT


def _font(style: Style) -> str:
    value = (style.caption_font or "").strip()
    if value and _SAFE_FONT.match(value):
        return f"{value}, {DEFAULT_FONT}"
    return DEFAULT_FONT


def render_card(card: Card, style: Style, viewport: tuple[int, int], logo_uri: str | None) -> str:
    """Full-viewport title card HTML. ``logo_uri`` may be a data: or file: URI."""
    width, height = viewport
    logo = f'<img class="logo" src="{html.escape(logo_uri, quote=True)}" alt="">' if logo_uri else ""
    subtitle = f'<p class="subtitle">{html.escape(card.subtitle)}</p>' if card.subtitle else ""
    values = {
        "width": f"{int(width)}px",
        "height": f"{int(height)}px",
        "accent": _accent(style),
        "font": _font(style),
        "title": html.escape(card.card),
        "subtitle": subtitle,
        "logo": logo,
    }
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], _asset("card.html"))

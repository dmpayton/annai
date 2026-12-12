"""In-page overlay script and title-card HTML.

The assets live in ``annai/overlay/`` (package data, shipped in the wheel).
"""

import json
from pathlib import Path

from annai.models import Style
from annai.render import DEFAULT_ACCENT, DEFAULT_FONT, render_card, safe_accent as _accent, safe_font as _font  # noqa: F401

ASSETS = Path(__file__).parent / "overlay"


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def overlay_script(style: Style, blur: list[str]) -> str:
    """overlay.js with its config on the first line, for ``context.add_init_script``."""
    config = {"caption_font": _font(style), "accent": _accent(style), "blur": list(blur)}
    # ensure_ascii escapes U+2028/2029; escaping "</" keeps it inert if ever inlined in HTML.
    line = json.dumps(config).replace("</", "<\\/")
    return f"window.__annai = {line};\n{_asset('overlay.js')}"

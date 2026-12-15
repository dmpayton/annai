"""SMS scenes: the phone messaging screen a scene's ``sms:`` draws, from the YAML alone.

The screen is ``assets/sms.html`` filled in here, rendered offline with JavaScript off like an
email still. Every text is escaped: nothing in it is parsed as markup."""

import html
import re

from annai.devices import scene_device
from annai.models import Scenario, effective_style

DEFAULT_ACCENT = "#0f9d76"
PLACEHOLDER = {"android": "Text message"}
BUBBLE_MAX = {"phone": "74%", "tablet": "60%"}  # of the screen's width
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")

# Icons: inline SVG without a namespace URL (the page loads nothing), in ``currentColor``.
_BACK = ('<svg id="back" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
         'stroke-width="3" stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M20.5 12H4.5M12 4.5 4.5 12l7.5 7.5"/></svg>')
# Material "call".
_CALL = ('<svg id="call" viewBox="0 0 24 24" fill="currentColor"><path d="M6.62 10.79c1.44 '
         '2.83 3.76 5.14 6.59 6.59l2.2-2.2c.27-.27.67-.36 1.02-.24 1.12.37 2.33.57 3.57.57.55 0 '
         '1 .45 1 1V20c0 .55-.45 1-1 1-9.39 0-17-7.61-17-17 0-.55.45-1 1-1h3.5c.55 0 1 .45 1 1 0 '
         '1.25.2 2.45.57 3.57.11.35.03.74-.25 1.02l-2.2 2.2z"/></svg>')
_MENU = ('<svg id="menu" viewBox="0 0 4.6 20.6" fill="currentColor"><circle cx="2.3" '
         'cy="2.3" r="2.3"/><circle cx="2.3" cy="10.3" r="2.3"/><circle cx="2.3" cy="18.3" '
         'r="2.3"/></svg>')


def _hex6(color: str) -> str:
    """``#rgb`` or ``#rrggbb`` as lowercase ``#rrggbb``."""
    digits = color.strip().lstrip("#").lower()
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return f"#{digits}"


def darken(color: str, amount: float = 0.15) -> str:
    """``color`` (``#rgb`` or ``#rrggbb``) with each channel scaled by ``1 - amount``,
    rounded, as lowercase ``#rrggbb``."""
    digits = _hex6(color)[1:]
    return "#" + "".join(f"{round(int(digits[i:i + 2], 16) * (1 - amount)):02x}"
                         for i in (0, 2, 4))


def sms_accent(sc: Scenario, scene: str) -> str:
    """The scene's accent as lowercase ``#rrggbb``: its ``sms.accent``, else the scenario's
    ``style.accent`` when that is a hex colour, else ``DEFAULT_ACCENT``."""
    own = sc.scenes[scene].sms.accent
    if own is not None:
        return _hex6(own)
    brand = effective_style(sc).accent
    if isinstance(brand, str) and _HEX.fullmatch(brand.strip()):
        return _hex6(brand)
    return DEFAULT_ACCENT


def sms_status(sc: Scenario, scene: str) -> tuple[str, str] | None:
    """The status bar's ``(background, glyphs)`` colours over an SMS scene: the darker accent
    and white. None for any other scene or a card (the theme's colours)."""
    s = sc.scenes.get(scene)
    if s is None or s.sms is None:
        return None
    return darken(sms_accent(sc, scene)), "#fff"


def _messages(sms) -> str:
    """The time separator (when set), then one ``.msg`` per message, ``group-start`` on the
    first and ``group-end`` on the last of each run of same-side messages."""
    out = []
    if sms.time is not None:
        out.append(f'<div id="time" dir="auto">{html.escape(sms.time)}</div>')
    sides = [side for side, _ in sms.messages]
    for i, (side, text) in enumerate(sms.messages):
        classes = ["msg", side]
        if i == 0 or sides[i - 1] != side:
            classes.append("group-start")
        if i == len(sides) - 1 or sides[i + 1] != side:
            classes.append("group-end")
        out.append(f'<div class="{" ".join(classes)}">'
                   f'<div class="bubble" dir="auto">{html.escape(text)}</div></div>')
    return "".join(out)


def sms_html(sc: Scenario, scene: str) -> str:
    """The scene's screen: ``assets/sms.html`` filled in, every text escaped."""
    from annai.render import _fill  # render imports cache, which imports devices
    sms = sc.scenes[scene].sms
    # Until the iOS look exists, every look draws the Android screen.
    header = (f'{_BACK}<div id="name" dir="auto">{html.escape(sms.name)}</div>'
              f'{_CALL}{_MENU}')
    placeholder = sms.placeholder if sms.placeholder is not None else PLACEHOLDER["android"]
    return _fill("sms.html", {
        "lang": html.escape(sc.lang or ""),
        "look": "android",
        "accent": sms_accent(sc, scene),
        "bubble_max": BUBBLE_MAX[scene_device(sc, scene)],
        "header": header,
        "messages": _messages(sms),
        "placeholder": html.escape(placeholder),
    })

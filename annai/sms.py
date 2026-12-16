"""SMS scenes: the phone messaging screen a scene's ``sms:`` draws, from the YAML alone.

The screen is ``assets/sms.html`` filled in here, rendered offline with JavaScript off like an
email still. Every text is escaped: nothing in it is parsed as markup."""

import html
import re
import unicodedata

from annai.devices import scene_device
from annai.models import Scenario, Sms, effective_style

DEFAULT_ACCENTS = {"android": "#0f9d76", "ios": "#0a84ff"}
PLACEHOLDER = {"android": "Text message", "ios": "Text Message"}
IOS_STATUS = ("#e9e9ee", "#1c1c22")  # annai's light status bar, whatever frame.theme is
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
# The Android send button's paper plane, with a white notch.
_PLANE = ('<svg viewBox="0 0 54 48"><path fill="currentColor" d="M0 .96 54 24 0 47.04 12.96 24z"/>'
          '<path d="M12.96 24H35.64" stroke="#ffffff" stroke-width="3.5"/></svg>')
# iOS: the back chevron and the send button's up arrow.
_CHEVRON = ('<svg id="back" viewBox="0 0 12 21" fill="none" stroke="currentColor" '
            'stroke-width="3" stroke-linecap="round" stroke-linejoin="round">'
            '<path d="M10.5 1.5 1.5 10.5l9 9"/></svg>')
_ARROW = ('<svg viewBox="0 0 14 16" fill="none" stroke="currentColor" stroke-width="2.4" '
          'stroke-linecap="round" stroke-linejoin="round">'
          '<path d="M7 14.5V1.8M1.5 7.2 7 1.7l5.5 5.5"/></svg>')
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


def _sms(sc: Scenario, scene: str) -> Sms:
    """The scene's ``sms:``; a ValueError for a scene without one."""
    sms = sc.scenes[scene].sms
    if sms is None:
        raise ValueError(f"scene {scene!r} has no sms: key")
    return sms


def sms_accent(sc: Scenario, scene: str) -> str:
    """The scene's accent as lowercase ``#rrggbb``: its ``sms.accent``; else, on the Android
    look, the scenario's ``style.accent`` when that is a hex colour; else the look's
    ``DEFAULT_ACCENTS`` (the iOS look ignores ``style.accent``: its blue is the platform's).
    A ValueError for a scene without ``sms:``."""
    sms = _sms(sc, scene)
    if sms.accent is not None:
        return _hex6(sms.accent)
    brand = effective_style(sc).accent
    if sms.look == "android" and isinstance(brand, str) and _HEX.fullmatch(brand.strip()):
        return _hex6(brand)
    return DEFAULT_ACCENTS[sms.look]


def sms_status(sc: Scenario, scene: str) -> tuple[str, str] | None:
    """The status bar's ``(background, glyphs)`` colours over an SMS scene: on the Android
    look the darker accent and white, on the iOS look ``IOS_STATUS`` whatever the frame's
    theme. None for any other scene or a card (the theme's colours)."""
    s = sc.scenes.get(scene)
    if s is None or s.sms is None:
        return None
    if s.sms.look == "ios":
        return IOS_STATUS
    return darken(sms_accent(sc, scene)), "#fff"


# The Android look tightens its text to match the approved still, set in Inter's display cut.
# Only Latin, Greek and Cyrillic (the scripts that cut covers) are tightened: every other run
# (Arabic, Hebrew, Devanagari, CJK, emoji, ...) goes in a ``.loose`` span at normal spacing,
# so a cursive script keeps its joins even inside a bubble that starts with Latin letters.
_TIGHT = ((0x0000, 0x052F), (0x1E00, 0x1FFF), (0x2000, 0x20CF), (0x2100, 0x218F))


def _kind(ch: str) -> str | None:
    """``tight``, ``loose`` or None for a character that joins its neighbours' run (spaces,
    joiners and other format characters, combining marks)."""
    if ch.isspace() or unicodedata.category(ch) in ("Cf", "Mn", "Me", "Mc"):
        return None
    code = ord(ch)
    return "tight" if any(lo <= code <= hi for lo, hi in _TIGHT) else "loose"


def _text(text: str, look: str) -> str:
    """``text`` escaped; on the Android look, its runs outside ``_TIGHT`` in ``.loose`` spans."""
    if look != "android":
        return html.escape(text)
    runs: list[list] = []  # [kind, text]
    for ch in text:
        kind = _kind(ch)
        if runs and (kind is None or kind == runs[-1][0]):
            runs[-1][1] += ch
        elif runs and runs[-1][0] is None:  # leading neutral characters join the first run
            runs[-1] = [kind, runs[-1][1] + ch]
        else:
            runs.append([kind, ch])
    return "".join(f'<span class="loose">{html.escape(t)}</span>' if kind == "loose"
                   else html.escape(t) for kind, t in runs)


def _messages(sms: Sms) -> str:
    """The time separator (when set), then one ``.msg`` per message, ``group-start`` on the
    first and ``group-end`` on the last of each run of same-side messages.

    Each message holds its text twice: a hidden ``.fit`` twin in the flow, as wide as the
    bubble may be, whose inline ``span`` spans its longest line; and the visible ``.bubble``
    over it, sized to that span with CSS anchor positioning. So a bubble whose text wraps
    hugs its longest line, as in a messaging app, with JavaScript off."""
    out = []
    if sms.time is not None:
        out.append(f'<div id="time" dir="auto">{_text(sms.time, sms.look)}</div>')
    sides = [side for side, _ in sms.messages]
    for i, (side, text) in enumerate(sms.messages):
        classes = ["msg", side]
        if i == 0 or sides[i - 1] != side:
            classes.append("group-start")
        if i == len(sides) - 1 or sides[i + 1] != side:
            classes.append("group-end")
        body = _text(text, sms.look)
        out.append(f'<div class="{" ".join(classes)}">'
                   f'<div class="fit" dir="auto" aria-hidden="true"><span>{body}</span></div>'
                   f'<div class="bubble" dir="auto">{body}</div></div>')
    return "".join(out)


def _initial(name: str) -> str:
    """The avatar initial: the first visible character with its combining marks."""
    i = 0
    while i < len(name) and (name[i].isspace() or unicodedata.category(name[i]) == "Cf"):
        i += 1
    if i == len(name):
        return ""
    j = i + 1
    while j < len(name) and unicodedata.category(name[j]) in ("Mn", "Mc", "Me"):
        j += 1
    first = name[i:j]
    upper = first.upper()
    return upper if len(upper) == len(first) else first


def sms_html(sc: Scenario, scene: str) -> str:
    """The scene's screen: ``assets/sms.html`` filled in, every text escaped."""
    from annai.render import _fill  # render imports cache, which imports devices
    sms = _sms(sc, scene)
    name = f'<div id="name" dir="auto">{_text(sms.name, sms.look)}</div>'
    if sms.look == "ios":
        initial = html.escape(_initial(sms.name))
        header = (f'{_CHEVRON}<div id="avatar"><span id="initial">{initial}</span></div>'
                  f'{name}')
        send = _ARROW
    else:
        header = f'{_BACK}{name}{_CALL}{_MENU}'
        send = _PLANE
    placeholder = sms.placeholder if sms.placeholder is not None else PLACEHOLDER[sms.look]
    return _fill("sms.html", {
        "lang": html.escape(sc.lang or ""),
        "look": sms.look,
        "accent": sms_accent(sc, scene),
        "bubble_max": BUBBLE_MAX[scene_device(sc, scene)],
        "header": header,
        "messages": _messages(sms),
        "placeholder": _text(placeholder, sms.look),
        "send": send,
    })

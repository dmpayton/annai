"""Scenario models and the YAML loader.

A scenario may name base files with ``extends``; their raw YAML is merged under the
scenario's (``annai.extends.merge``) before anything is parsed. Strings read from a base keep
that base's folder, so relative paths written there resolve against it."""

import datetime
import math
import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from annai.durations import parse_duration
from annai.extends import merge, origin, split_blur, tag_strings
from annai.languages import canonical_tag, parse_languages, resolve_sets

VERBS = (
    "go", "click", "hover", "fill", "select", "drag", "scroll",
    "highlight", "caption", "hold", "wait_for", "screenshot", "run", "zoom",
)
STEP_MODIFIERS = ("caption", "hold", "zoom")  # keys any step may carry besides its verb
MAX_ZOOM = 4  # the largest zoom factor any max_scale allows (style.zoom.max_scale)
RESERVED_SCENES = ("_intro", "_outro")
DEFAULT_VIEWPORT = (1920, 1080)
_NTH_PERCENT = re.compile(r"^\d+%$")
_SCENE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
SCENARIO_KEYS = ("title", "extends", "base_url", "auth", "browser", "viewport", "intro", "outro",
                 "scenes", "blur", "style", "timing", "output", "audio", "languages", "device", "devices")
SECTION_KEYS = {"auth": ("hook",), "browser": ("executable",)}  # one-key mappings
SITE_HINT = ("key 'site': site files are gone: move sites/{name}.yaml into a base file and add "
             "\"extends: <base>.yaml\" (see README \"Sharing settings\")")
# The flat style keys. The nested blocks (style.caption, style.cursor, ...) live in
# annai.settings.SCHEMA and are parsed by annai.settings.parse_blocks.
STYLE_KEYS = ("caption_font", "accent", "logo", "card_template", "caption_template")
SCENE_KEYS = ("start", "setup", "steps", "still", "caption", "hold", "style", "voice", "device",
              "email", "sms")
DEVICES = ("desktop", "phone", "tablet")
EMAIL_KEYS = ("from", "to", "subject", "date")
EMAIL_STILLS = (".html", ".htm", ".eml")
SMS_KEYS = ("look", "name", "time", "accent", "placeholder", "messages")
SMS_LOOKS = ("android", "ios")
SMS_ACCENT = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
CARD_KEYS = ("card", "subtitle", "accent", "background", "text_color", "font", "logo", "hold", "html",
             "voice")
CARD_PLACEHOLDERS = ("title", "subtitle", "accent", "background", "text_color", "font", "logo",
                     "width", "height")
CAPTION_PLACEHOLDERS = ("text", "font", "size", "color", "background", "max_width", "accent", "width",
                        "shadow")
HTML_CARD_REJECTS = ("accent", "background", "text_color", "font", "logo")
# Colours and fonts go into CSS declarations. A colour is a hex value, a bare name, or one of
# the CSS colour functions with plain arguments (no url(), var(), or nested functions).
_SAFE_COLOR = re.compile(
    r"^\s*(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]+"
    r"|(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\([\w\s.,%/+-]*\))\s*$")
_SAFE_FONT = re.compile(r"^[\w\s\"',.-]+$")
PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")  # {{name}}, inner spaces allowed


class ScenarioError(Exception):
    """A scenario or base file is invalid. The message names scene/step/key."""


def is_safe_color(value: Any) -> bool:
    return isinstance(value, str) and bool(_SAFE_COLOR.match(value))


def is_safe_font(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and bool(_SAFE_FONT.match(value))


def check_color(value: Any, key: str) -> str:
    """Return ``value`` stripped if it is a safe CSS colour, else raise naming ``key``."""
    if not is_safe_color(value):
        raise ScenarioError(f"key {key!r}: invalid colour {value!r}")
    return value.strip()


def check_font(value: Any, key: str) -> str:
    if not is_safe_font(value):
        raise ScenarioError(f"key {key!r}: invalid font {value!r}")
    return value.strip()


def is_image_background(value: str) -> bool:
    """Colour first: a card ``background`` that passes the colour check is a colour, else an image path."""
    return not is_safe_color(value)


class Locator(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    role: str | None = None
    name: str | None = None
    css: str | None = None
    nth: int | str | None = None

    @model_validator(mode="before")
    @classmethod
    def _bare_string_is_css(cls, data: Any) -> Any:
        if isinstance(data, str):
            if not data.strip():
                raise ValueError("empty locator")
            return {"css": data}
        return data

    @model_validator(mode="after")
    def _one_strategy(self) -> "Locator":
        chosen = [k for k in ("text", "role", "css") if getattr(self, k) is not None]
        if len(chosen) != 1:
            raise ValueError("locator needs exactly one of text, role, css")
        if not getattr(self, chosen[0]).strip():
            raise ValueError(f"{chosen[0]!r} must not be empty")
        if self.name is not None and self.role is None:
            raise ValueError("'name' is only valid with 'role'")
        return self

    @field_validator("nth", mode="before")
    @classmethod
    def _check_nth(cls, value: Any) -> Any:
        if isinstance(value, (bool, float)):
            raise ValueError(f"nth must be an index or 'NN%', got {value!r}")
        if isinstance(value, str) and not _NTH_PERCENT.match(value):
            raise ValueError(f"nth must be an index or 'NN%', got {value!r}")
        return value


LOCATOR_VERBS = ("click", "hover", "highlight", "wait_for")


def _locator(value: Any, key: str) -> Locator:
    try:
        return Locator.model_validate(value)
    except ValidationError as exc:
        detail = "; ".join(
            f"unknown key {str(e['loc'][-1])!r}" if e["type"] == "extra_forbidden"
            else e["msg"].removeprefix("Value error, ")
            for e in exc.errors())
        raise ValueError(f"key {key!r}: {detail}") from None


class Step(BaseModel):
    """One step. `arg` by verb:

    - click/hover/highlight/wait_for: Locator
    - fill/select: {"locator": Locator, "value": Any}
    - drag: {"from": Locator, "to": Locator, "within": Locator | None}
    - run: absolute Path (resolved against the scenario dir)
    - caption: str; hold: float seconds
    - highlight with an empty/null value: None (clears the ring)
    - go/screenshot: non-empty str; scroll: int/float pixels
    - zoom: a zoom factor (float, above 1) or "out"

    ``zoom`` is the step's ``zoom:`` key on any other verb (same values); the ``zoom`` verb is
    a step with no other verb key and no ``caption``/``hold`` key, and its value is ``arg``.
    """

    verb: str
    arg: Any = None
    caption: str | None = None
    hold: float | None = None
    zoom: float | Literal["out"] | None = None

    @classmethod
    def from_raw(cls, raw: Any, root: Path | None = None) -> "Step":
        """Build from a YAML step mapping; raises ValueError describing the problem."""
        if not isinstance(raw, dict):
            raise ValueError("step must be a mapping")
        keys = [k for k in raw if k not in STEP_MODIFIERS]
        for key in keys:
            if key not in VERBS:
                raise ValueError(f"unknown verb {key!r}")
        if len(keys) > 1:
            raise ValueError(f"more than one verb: {', '.join(repr(k) for k in keys)}")
        if keys:
            verb = keys[0]
        elif "caption" in raw:
            verb = "caption"
        elif "hold" in raw:
            verb = "hold"
        elif "zoom" in raw:
            return cls(verb="zoom", arg=_zoom(raw["zoom"]))
        else:
            raise ValueError("empty step")
        zoom = _zoom(raw["zoom"]) if "zoom" in raw else None
        try:
            hold = None if "hold" not in raw else parse_duration(raw["hold"])
        except ValueError as exc:
            raise ValueError(f"key 'hold': {exc}") from None
        caption = raw.get("caption")
        if caption is not None and not isinstance(caption, str):
            raise ValueError("key 'caption': must be a string")
        if verb == "caption" and not keys:
            return cls(verb="caption", arg=caption, hold=hold, zoom=zoom)
        if verb == "hold" and not keys:
            return cls(verb="hold", arg=hold, zoom=zoom)
        return cls(verb=verb, arg=_build_arg(verb, raw[verb], root), caption=caption, hold=hold,
                   zoom=zoom)

    @property
    def zoom_value(self) -> float | Literal["out"] | None:
        """The step's zoom: the ``zoom`` verb's value or the ``zoom:`` key (None: none)."""
        return self.arg if self.verb == "zoom" else self.zoom


def _zoom(value: Any) -> float | Literal["out"]:
    """A step's ``zoom`` value: a number from 1 to MAX_ZOOM (1 means out) or ``"out"``. The
    scene's own ``max_scale`` is checked once the scenario is built (``_check_zooms``)."""
    if value == "out" and isinstance(value, str):
        return "out"
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 1 <= value <= MAX_ZOOM):
        raise ValueError(f"key 'zoom': must be a number from 1 to {MAX_ZOOM} or 'out', "
                         f"got {value!r}")
    return "out" if value == 1 else float(value)


def _build_arg(verb: str, value: Any, root: Path | None) -> Any:
    if verb == "highlight" and (value is None or (isinstance(value, str) and not value.strip())):
        return None  # clears the ring
    if verb in LOCATOR_VERBS:
        return _locator(value, verb)
    if verb in ("fill", "select"):
        if not isinstance(value, dict) or "value" not in value:
            raise ValueError(f"key {verb!r}: needs a locator and 'value'")
        if value["value"] is None:
            raise ValueError(f"key {verb!r}: 'value' must not be null")
        rest = {k: v for k, v in value.items() if k != "value"}
        return {"locator": _locator(rest, verb), "value": value["value"]}
    if verb == "drag":
        if not isinstance(value, dict) or not {"from", "to"} <= set(value):
            raise ValueError("key 'drag': needs 'from' and 'to'")
        extra = set(value) - {"from", "to", "within"}
        if extra:
            raise ValueError(f"key 'drag': unknown key {sorted(extra)[0]!r}")
        return {
            "from": _locator(value["from"], "drag.from"),
            "to": _locator(value["to"], "drag.to"),
            "within": _locator(value["within"], "drag.within") if "within" in value else None,
        }
    if verb == "run":
        if not isinstance(value, str) or not value:
            raise ValueError("key 'run': must be a file path")
        return _resolve(value, root or Path.cwd())
    if verb == "scroll":
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            raise ValueError("key 'scroll': must be a number of pixels")
    elif verb == "go":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("key 'go': must be a path or URL")
    elif verb == "screenshot":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("key 'screenshot': must be a name")
    return value


class Sms(BaseModel):
    """A scene's ``sms:`` screen: a phone messaging conversation drawn from YAML alone."""

    model_config = ConfigDict(extra="forbid")

    look: Literal["android", "ios"] = "android"
    name: str
    time: str | None = None
    accent: str | None = None  # as written, stripped
    placeholder: str | None = None
    messages: list[tuple[Literal["them", "me"], str]]


class Scene(BaseModel):
    start: str | None = None
    setup: Path | None = None
    steps: list[Step] = []
    still: Path | None = None
    caption: str | None = None
    hold: float | None = None
    style: dict = {}  # a settings Tree restricted to settings.SCENE_STYLE_BLOCKS
    # A voiceover file (resolved, exists at load), "captions" (speak the captions) or False
    # (silent); None: audio.voice decides.
    voice: Path | Literal["captions", False] | None = None
    device: str | None = None  # as written; None: the scenario's device decides
    email: dict[str, str] | None = None  # the header keys that were set (EMAIL_KEYS)
    sms: Sms | None = None


class Card(BaseModel):
    """An intro/outro card. Exactly one of ``card`` (built-in or template card) and ``html``
    (a page rendered as is). ``background`` is a colour, or an absolute image path."""

    model_config = ConfigDict(extra="forbid")

    card: str | None = None
    subtitle: str | None = None
    accent: str | None = None
    background: str | None = None
    text_color: str | None = None
    font: str | None = None
    logo: Path | Literal[False] | None = None
    hold: float | None = None
    html: Path | None = None
    voice: Path | Literal["captions", False] | None = None  # as Scene.voice


class Style(BaseModel):
    """Scenario style, bases merged in. Unset keys are None; ``logo: False`` hides a base's logo."""

    caption_font: str | None = None
    accent: str | None = None
    logo: Path | Literal[False] | None = None
    card_template: Path | None = None
    caption_template: Path | None = None


class Site(BaseModel):
    """What is filmed: the site and how to reach it. ``blur`` is the part of the scenario's
    blur list inherited from its bases (``Scenario.blur`` holds the rest); the two are hashed
    apart, as when they came from a site file and a scenario."""

    base_url: str
    auth_hook: Path | None = None
    browser_executable: Path | None = None
    blur: list[str] = []


class Scenario(BaseModel):
    name: str
    path: Path
    root: Path
    title: str | None = None
    site: Site
    viewport: tuple[int, int] = DEFAULT_VIEWPORT
    intro: Card | None = None
    outro: Card | None = None
    scenes: dict[str, Scene]
    blur: list[str] = []
    style: Style = Style()
    settings: dict = {}  # a settings Tree: timing, output, audio and the style blocks
    lang: str | None = None  # the canonical tag of the language loaded (None: no languages:)
    device: str | None = None  # as written; None: not set (desktop)
    devices: dict[str, tuple[int, int]] = {}  # the touch viewports written, by preset

    def ordered_scene_names(self) -> list[str]:
        names = list(self.scenes)
        if self.intro:
            names.insert(0, "_intro")
        if self.outro:
            names.append("_outro")
        return names


class _DuplicateKey(yaml.YAMLError):
    def __init__(self, key: Any, line: int):
        super().__init__(f"line {line}: duplicate key {key!r}")


class _StrictLoader(yaml.SafeLoader):
    """``SafeLoader`` that refuses a mapping key written twice (the later one would
    silently replace the earlier, e.g. a duplicate scene name dropping the first scene)."""

    def construct_mapping(self, node, deep=False):
        if isinstance(node, yaml.MappingNode):
            seen = set()
            for key_node, _ in node.value:
                if key_node.tag == "tag:yaml.org,2002:merge":
                    continue  # ``<<: *anchor``: the base class merges it
                key = self.construct_object(key_node, deep=True)
                try:
                    dup = key in seen
                    seen.add(key)
                except TypeError:
                    continue  # unhashable: the base class reports it
                if dup:
                    raise _DuplicateKey(key, key_node.start_mark.line + 1)
        return super().construct_mapping(node, deep)


def _read_yaml(path: Path, what: str) -> dict:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_StrictLoader)
    except OSError as exc:
        raise ScenarioError(f"cannot read {what} {path}: {exc.strerror}") from None
    except UnicodeDecodeError:
        raise ScenarioError(f"{what} {path}: not valid UTF-8") from None
    except _DuplicateKey as exc:
        raise ScenarioError(f"{what} {path}: {exc}") from None
    except yaml.YAMLError as exc:
        raise ScenarioError(f"{what} {path}: invalid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise ScenarioError(f"{what} {path}: expected a mapping at top level")
    return data


def _resolve(value: Any, base: Path) -> Path | None:
    if value is None:
        return None
    return (origin(value, base) / Path(str(value)).expanduser()).resolve()


def _executable(value: Any, base: Path) -> Path | None:
    """``browser.executable``: a bare name is searched on PATH, anything with a path
    separator (or ``~``) is a path as written."""
    if value is None:
        return None
    text = str(value)
    if text.strip() in ("", ".", ".."):
        raise ScenarioError("key 'browser.executable': must be a program name or file path")
    if not text.startswith("~") and not any(c in text for c in ("/", "\\", os.sep)):
        return Path(text)  # a bare name: looked up on PATH at launch (annai.browser)
    return _resolve(value, base)


def _fmt_validation(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}" for e in exc.errors()
    )


def _reject_unknown(data: dict, allowed, what: str, prefix: str = "") -> None:
    unknown = sorted(str(k) for k in data if k not in allowed)
    if unknown:
        names = ", ".join(repr(prefix + k) for k in unknown)
        raise ScenarioError(f"{what}: unknown key{'s' if len(unknown) > 1 else ''} {names}")


def _check_keys(data: dict, what: str) -> None:
    """Top-level keys of a scenario or base file: ``site:`` gets its migration hint, then
    unknown keys are refused. ``what`` names the file (``scenario x.yaml``, ``base file y``)."""
    if "site" in data:
        name = data["site"] if isinstance(data["site"], str) and data["site"] else "<name>"
        hint = SITE_HINT.format(name=name)
        raise ScenarioError(f"{what}: {hint}" if what.startswith("base file") else hint)
    _reject_unknown(data, SCENARIO_KEYS, what)
    if not _is_blur(data.get("blur")):
        raise ScenarioError(f"{what}: key 'blur': must be a list of selectors")


def _is_selectors(value: Any) -> bool:
    return value is None or (isinstance(value, list) and all(isinstance(v, str) for v in value))


def _is_blur(value: Any) -> bool:
    """A file's ``blur``: unset, a list of selectors, or a per-language set of them. Checked
    per file before the merge, so a bad value can never be silently replaced (blur adds up)."""
    if isinstance(value, dict):
        return all(_is_selectors(v) for v in value.values())
    return _is_selectors(value)


def _extends_paths(value: Any) -> list[str]:
    if value is None:
        return []
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not all(isinstance(v, str) and v.strip() for v in items):
        raise ScenarioError("key 'extends': must be a path or a list of paths")
    return items


def _rel(path: Path, root: Path) -> str:
    return str(path.relative_to(root))


def _bases(data: dict, path: Path, root: Path, stack: tuple[Path, ...], what: str) -> dict:
    """The bases ``data`` (read from ``path``) extends, merged in order (later wins)."""
    out: dict = {}
    try:
        entries = _extends_paths(data.get("extends"))
    except ScenarioError as exc:
        raise ScenarioError(f"{what}: {exc}" if what else str(exc)) from None
    for entry in entries:
        target = (path.parent / Path(entry).expanduser()).resolve()
        if not target.is_relative_to(root):
            msg = f"key 'extends': {entry} is outside the project folder {root}"
            raise ScenarioError(f"{what}: {msg}" if what else msg)
        if target in stack:
            chain = [*stack[stack.index(target):], target]
            raise ScenarioError(
                f"extends: cycle: {' -> '.join(_rel(p, root) for p in chain)}")
        out = merge(out, _base(target, root, (*stack, target)))
    return out


def _base(path: Path, root: Path, stack: tuple[Path, ...]) -> dict:
    """One base file, its own bases merged under it, its strings tagged with its folder."""
    data = _read_yaml(path, "base file")
    what = f"base file {path}"
    _check_keys(data, what)
    return merge(_bases(data, path, root, stack, what), tag_strings(data, path.parent))


def _layers(path: Path) -> tuple[dict, dict]:
    """The scenario's own raw mapping (untagged) and the merged mapping of all its bases."""
    own = _read_yaml(path, "scenario")
    _check_keys(own, f"scenario {path}")
    return own, _bases(own, path, path.parent, (path,), "")


def _existing(value: Any, base: Path, key: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ScenarioError(f"key {key!r}: must be a file path")
    path = _resolve(value, base)
    if not path.is_file():
        raise ScenarioError(f"key {key!r}: file not found: {path}")
    return path


def _voice(value: Any, base: Path) -> Path | Literal["captions", False] | None:
    """A scene's or card's ``voice``: a file path (must exist), the keyword ``captions`` (a file
    named so is written ``./captions``), or ``false``."""
    if value is None or value is False or value == "captions":
        return value
    if not isinstance(value, str) or not value.strip():
        raise ScenarioError("key 'voice': must be a file path, 'captions' or false")
    return _existing(value, base, "voice")


def _logo(value: Any, base: Path) -> Path | Literal[False] | None:
    if value is None or value is False:
        return value
    if not isinstance(value, str):
        raise ScenarioError("key 'logo': must be a path or false")
    return _existing(value, base, "logo")


def _card_template(value: Any, base: Path) -> Path | None:
    if value is None:
        return None
    path = _existing(value, base, "card_template")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScenarioError(f"key 'card_template': cannot read {path}: {exc}") from None
    for name in PLACEHOLDER.findall(text):
        if name not in CARD_PLACEHOLDERS:
            raise ScenarioError(f"key 'card_template': unknown placeholder '{{{{{name}}}}}'")
    return path


def _caption_template(value: Any, base: Path) -> Path | None:
    if value is None:
        return None
    path = _existing(value, base, "caption_template")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScenarioError(f"key 'caption_template': cannot read {path}: {exc}") from None
    names = PLACEHOLDER.findall(text)
    for name in names:
        if name not in CAPTION_PLACEHOLDERS:
            raise ScenarioError(f"key 'caption_template': unknown placeholder '{{{{{name}}}}}'")
    if "text" not in names:
        raise ScenarioError("key 'caption_template': needs a {{text}} placeholder")
    return path


def _parse_style(raw: dict, base: Path, where: str) -> Style:
    """Validate a scenario ``style:`` mapping; paths resolve against ``base`` (or their base file)."""
    try:
        return Style(
            caption_font=None if raw.get("caption_font") is None
            else check_font(raw["caption_font"], "caption_font"),
            accent=None if raw.get("accent") is None else check_color(raw["accent"], "accent"),
            logo=_logo(raw.get("logo"), base),
            card_template=_card_template(raw.get("card_template"), base),
            caption_template=_caption_template(raw.get("caption_template"), base),
        )
    except ScenarioError as exc:
        raise ScenarioError(f"{where}: {exc}") from None


def _parse_settings(data: dict, style: dict, base: Path, file_where: str) -> dict:
    """The settings Tree of a scenario (bases merged in): its ``timing``, ``output`` and ``audio``
    blocks and the nested blocks of its ``style`` mapping. ``file_where`` names the file in
    unknown-key errors (``scenario x.yaml: unknown key 'output.size'``); block-relative errors
    name the block (``timing: key 'fade': ...``)."""
    from annai import settings  # annai.settings imports this module

    _reject_unknown(style, (*STYLE_KEYS, *settings.STYLE_BLOCKS), file_where, "style.")
    tree = settings.parse_blocks({k: v for k, v in style.items() if k not in STYLE_KEYS}, base,
                                 "style",
                                 [f"style.{b}" for b in settings.STYLE_BLOCKS])
    for block in settings.TOP_BLOCKS:
        raw = data.get(block)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            raise ScenarioError(f"{file_where}: {block!r} must be a mapping")
        _reject_unknown(raw, settings.SCHEMA[block], file_where, f"{block}.")
        tree.update(settings.parse_blocks(raw, base, block, [block]))
    return tree


def _parse_scene_style(name: str, raw: Any, root: Path) -> dict:
    from annai import settings  # annai.settings imports this module

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ScenarioError(f"scene {name!r}: 'style' must be a mapping")
    for key in raw:
        if key in STYLE_KEYS or (key in settings.STYLE_BLOCKS
                                 and key not in settings.SCENE_STYLE_BLOCKS):
            raise ScenarioError(f"scene {name!r}: style: key {key!r} is not allowed in a scene")
    return settings.parse_blocks(raw, root, f"scene {name!r}: style",
                                 [f"style.{b}" for b in settings.SCENE_STYLE_BLOCKS])


def _parse_card(which: str, raw: Any, root: Path) -> Card | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ScenarioError(f"{which}: must be a mapping")
    _reject_unknown(raw, CARD_KEYS, which)
    has_html = raw.get("html") is not None
    if has_html and (raw.get("card") is not None or raw.get("subtitle") is not None):
        raise ScenarioError(f"{which}: 'html' cannot be combined with 'card' or 'subtitle'")
    if has_html:
        for key in HTML_CARD_REJECTS:
            if key in raw:
                raise ScenarioError(f"{which}: key {key!r} cannot be combined with 'html' "
                                    "(an html card is rendered as is)")
    if not has_html and raw.get("card") is None:
        raise ScenarioError(f"{which}: needs either 'card' or 'html'")
    fields: dict[str, Any] = {}
    try:
        for key in ("card", "subtitle"):
            if raw.get(key) is not None:
                if not isinstance(raw[key], (str, int, float)) or isinstance(raw[key], bool):
                    raise ScenarioError(f"key {key!r}: must be a string")
                fields[key] = str(raw[key])
        for key in ("accent", "text_color"):
            if raw.get(key) is not None:
                fields[key] = check_color(raw[key], key)
        if raw.get("font") is not None:
            fields["font"] = check_font(raw["font"], "font")
        background = raw.get("background")
        if background is not None:
            if not isinstance(background, str) or not background.strip():
                raise ScenarioError("key 'background': must be a colour or an image path")
            if is_image_background(background):
                path = _resolve(background.strip(), origin(background, root))
                if not path.is_file():
                    raise ScenarioError(
                        f"key 'background': not a colour, and file not found: {path}")
                fields["background"] = str(path)
            else:
                fields["background"] = background.strip()
        fields["logo"] = _logo(raw.get("logo"), root)
        if has_html:
            fields["html"] = _existing(raw["html"], root, "html")
        if raw.get("voice") is not None:
            fields["voice"] = _voice(raw["voice"], root)
        if raw.get("hold") is not None:
            try:
                hold = parse_duration(raw["hold"])
            except ValueError as exc:
                raise ScenarioError(f"key 'hold': {exc}") from None
            if hold <= 0:
                raise ScenarioError(f"key 'hold': must be greater than 0, got {raw['hold']!r}")
            fields["hold"] = hold
    except ScenarioError as exc:
        raise ScenarioError(f"{which}: {exc}") from None
    return Card(**fields)


def effective_style(sc: "Scenario") -> Style:
    """The scenario's flat style (bases are merged into it at load). Kept as the one name
    callers (render, builder, cache, settings) use for "the style in effect"."""
    return sc.style


def _parse_viewport(value: Any, key: str = "viewport") -> tuple[int, int]:
    """``WIDTHxHEIGHT``; ``key`` names the setting in the errors (``viewport``, or
    ``key 'devices.phone.viewport'``)."""
    match = re.fullmatch(r"\s*(\d+)\s*x\s*(\d+)\s*", str(value))
    if not match:
        raise ScenarioError(f"{key}: expected WIDTHxHEIGHT, got {value!r}")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ScenarioError(
            f"{key}: width and height must be positive even numbers (H.264 yuv420p), "
            f"got {width}x{height}")
    return width, height


def _parse_device(value: Any) -> str | None:
    if value is None:
        return None
    if value not in DEVICES:
        raise ScenarioError(
            f"key 'device': must be one of {', '.join(DEVICES)}, got {value!r}")
    return value


def _parse_devices(raw: Any, where: str) -> dict[str, tuple[int, int]]:
    """The ``devices:`` presets: only phone and tablet, each with a portrait ``viewport``."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ScenarioError("key 'devices': must be a mapping")
    _reject_unknown(raw, ("phone", "tablet"), where, "devices.")
    out: dict[str, tuple[int, int]] = {}
    for preset, body in raw.items():
        if body is None:
            continue
        if not isinstance(body, dict):
            raise ScenarioError(f"key 'devices.{preset}': must be a mapping")
        _reject_unknown(body, ("viewport",), where, f"devices.{preset}.")
        if body.get("viewport") is None:
            continue
        key = f"key 'devices.{preset}.viewport'"
        width, height = _parse_viewport(body["viewport"], key)
        if preset == "phone" and width >= height:
            raise ScenarioError(
                f"{key}: must be portrait (width < height), got {width}x{height}")
        from annai.devices import min_screen_height  # devices imports this module
        if height < min_screen_height(preset):
            raise ScenarioError(
                f"{key}: must be taller than its bars (at least {min_screen_height(preset)} px), "
                f"got {width}x{height}")
        out[preset] = (width, height)
    return out


def _parse_email(name: str, raw: Any, still: Path | None) -> dict[str, str] | None:
    """A scene's ``email:`` header: text values by key (YAML numbers and dates become their
    text); null keys are dropped. Only an .html, .htm or .eml still can carry one."""
    if raw is None:
        return None
    which = f"scene {name!r}"
    if still is None:
        raise ScenarioError(f"{which}: 'email' is only allowed on a still scene")
    if still.suffix.lower() not in EMAIL_STILLS:
        raise ScenarioError(f"{which}: key 'email': needs an .html, .htm or .eml still")
    if not isinstance(raw, dict):
        raise ScenarioError(f"{which}: key 'email': must be a mapping")
    _reject_unknown(raw, EMAIL_KEYS, which, "email.")
    out = {}
    for key, value in raw.items():
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(
                value, (str, int, float, datetime.date)):
            raise ScenarioError(f"{which}: key 'email.{key}': must be a string")
        out[key] = str(value)
    return out


def _sms_text(value: Any) -> str | None:
    """A YAML text value (numbers and dates become their text) as a string; None otherwise."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, datetime.date)):
        return None
    return str(value)


def _parse_sms(name: str, raw: Any) -> Sms | None:
    """A scene's ``sms:`` mapping. Null keys are dropped, so ``time: null`` is no separator."""
    if raw is None:
        return None
    which = f"scene {name!r}"
    if not isinstance(raw, dict):
        raise ScenarioError(f"{which}: key 'sms': must be a mapping")
    _reject_unknown(raw, SMS_KEYS, which, "sms.")
    raw = {k: v for k, v in raw.items() if v is not None}
    texts: dict[str, str] = {}
    for key in ("name", "time", "placeholder"):
        if key not in raw:
            if key == "name":
                raise ScenarioError(f"{which}: key 'sms.name' is required")
            continue
        text = _sms_text(raw[key])
        if text is None:
            raise ScenarioError(f"{which}: key 'sms.{key}': must be a string")
        if key == "name" and not text.strip():
            raise ScenarioError(f"{which}: key 'sms.name': must not be empty")
        texts[key] = text
    look = raw.get("look", "android")
    if look not in SMS_LOOKS:
        raise ScenarioError(f"{which}: key 'sms.look': must be android or ios, got {look!r}")
    accent = raw.get("accent")
    if accent is not None:
        accent = str(accent).strip()
        if not SMS_ACCENT.match(accent):
            raise ScenarioError(
                f"{which}: key 'sms.accent': must be a hex colour (#rgb or #rrggbb), "
                f"got {accent!r}")
    items = raw.get("messages")
    if items is None or items == []:
        raise ScenarioError(f"{which}: key 'sms.messages': needs at least one message")
    if not isinstance(items, list):
        raise ScenarioError(f"{which}: key 'sms.messages': must be a list of messages")
    messages = []
    for index, item in enumerate(items, start=1):
        shape = f"{which}: sms message {index}: must be one key, them or me, with a text"
        if not isinstance(item, dict) or len(item) != 1:
            raise ScenarioError(shape)
        (who, value), = item.items()
        text = _sms_text(value) if who in ("them", "me") else None
        if text is None:
            raise ScenarioError(shape)
        if not text.strip():
            raise ScenarioError(f"{which}: sms message {index}: the text is empty")
        messages.append((who, text))
    return Sms(look=look, accent=accent, messages=messages, **texts)


def _parse_scene(name: str, raw: Any, root: Path) -> Scene:
    if not isinstance(raw, dict):
        raise ScenarioError(f"scene {name!r}: must be a mapping")
    _reject_unknown(raw, SCENE_KEYS, f"scene {name!r}")
    is_sms = raw.get("sms") is not None
    if is_sms:
        for key in ("still", "steps", "start", "setup", "email"):
            if raw.get(key) is not None:
                raise ScenarioError(
                    f"scene {name!r}: 'sms' cannot be combined with {key!r}")
    if raw.get("still") and raw.get("steps"):
        raise ScenarioError(f"scene {name!r}: cannot have both 'still' and 'steps'")
    if not raw.get("still") and not raw.get("steps") and not is_sms:
        raise ScenarioError(f"scene {name!r}: needs either 'still' or 'steps'")
    if raw.get("steps") is not None and not isinstance(raw["steps"], list):
        raise ScenarioError(f"scene {name!r}: 'steps' must be a list")
    if raw.get("still"):
        for key in ("start", "setup"):
            if raw.get(key) is not None:
                raise ScenarioError(f"scene {name!r}: {key!r} is not allowed on a still scene")
    start = raw.get("start")
    if start is not None and (not isinstance(start, str)):
        raise ScenarioError(f"scene {name!r}: key 'start': must be a path or URL")
    caption = raw.get("caption")
    if caption is not None and not isinstance(caption, str):
        raise ScenarioError(f"scene {name!r}: key 'caption': must be a string")
    try:
        hold = None if raw.get("hold") is None else parse_duration(raw["hold"])
    except ValueError as exc:
        raise ScenarioError(f"scene {name!r}: key 'hold': {exc}") from None
    if raw.get("still") and hold is not None and hold <= 0:
        raise ScenarioError(
            f"scene {name!r}: key 'hold': must be greater than 0 on a still, got {raw['hold']!r}")
    if is_sms and hold is not None and hold <= 0:
        raise ScenarioError(
            f"scene {name!r}: key 'hold': must be greater than 0 on an SMS scene, "
            f"got {raw['hold']!r}")
    still = None
    if raw.get("still"):
        try:
            still = _existing(raw["still"], root, "still")
        except ScenarioError as exc:
            raise ScenarioError(f"scene {name!r}: {exc}") from None
    style = _parse_scene_style(name, raw.get("style"), root)
    try:
        voice = _voice(raw.get("voice"), root)
        device = _parse_device(raw.get("device"))
    except ScenarioError as exc:
        raise ScenarioError(f"scene {name!r}: {exc}") from None
    email = _parse_email(name, raw.get("email"), still)
    sms = _parse_sms(name, raw.get("sms"))
    steps = []
    for index, raw_step in enumerate(raw.get("steps") or [], start=1):
        try:
            steps.append(Step.from_raw(raw_step, root))
        except ValueError as exc:
            raise ScenarioError(f"scene {name!r}, step {index}: {exc}") from None
    try:
        return Scene(
            start=raw.get("start"),
            setup=_resolve(raw.get("setup"), root),
            steps=steps,
            still=still,
            caption=caption,
            hold=hold,
            style=style,
            voice=voice,
            device=device,
            email=email,
            sms=sms,
        )
    except (ValueError, ValidationError) as exc:
        raise ScenarioError(f"scene {name!r}: {exc}") from None


def _label(path: Path | str, has_bases: bool) -> str:
    """How errors found after the merge name the scenario: ``(with bases)`` says the key may
    be written in one of its base files."""
    return f"scenario {path}" + (" (with bases)" if has_bases else "")


def _languages(data: dict, path: Path, has_bases: bool) -> list[str]:
    """The scenario's declared languages, canonical ([] when it declares none)."""
    if "languages" not in data:
        return []
    try:
        return parse_languages(data["languages"])
    except ValueError as exc:
        raise ScenarioError(f"{_label(path.name, has_bases)}: {exc}") from None


def scenario_languages(path: Path) -> list[str]:
    """The canonical language tags a scenario declares ([] without ``languages:``)."""
    path = Path(path).resolve()
    own, inherited = _layers(path)
    return _languages(merge(inherited, own), path, bool(own.get("extends")))


def _pick_language(languages: list[str], lang: str | None, path: Path) -> str | None:
    if lang is not None:
        try:
            lang = canonical_tag(lang)
        except ValueError as exc:
            raise ScenarioError(f"scenario {path.name}: {exc}") from None
    names = ", ".join(t.lower() for t in languages)
    if not languages:
        if lang is not None:
            raise ScenarioError(f"scenario {path.name} has no top-level languages: list")
        return None
    if lang is None:
        raise ScenarioError(
            f"scenario {path.name} lists languages ({names}): load one of them with lang=")
    if lang not in languages:
        raise ScenarioError(f"language {lang!r} is not listed in languages: ({names})")
    return lang


def load_scenario(path: Path, *, fetch_voices: bool = False, lang: str | None = None) -> Scenario:
    path = Path(path).resolve()
    own, inherited = _layers(path)
    merged = merge(inherited, own)
    has_bases = bool(own.get("extends"))
    where = _label(path, has_bases)
    languages = _languages(merged, path, has_bases)
    lang = _pick_language(languages, lang, path)
    try:
        data = resolve_sets({k: v for k, v in merged.items() if k != "languages"}, languages, lang)
    except ValueError as exc:  # about a set, not one language: the short name (see cli)
        raise ScenarioError(f"{_label(path.name, has_bases)}: {exc}") from None
    try:
        return _build(path, inherited, data, languages, lang, where, fetch_voices)
    except ScenarioError as exc:
        text = str(exc)
        if text.startswith(("scenario ", "base file ")):
            raise
        # name the file; with bases, the key may be in any of them
        raise type(exc)(f"{where}: {text}") from None


def _build(path: Path, inherited: dict, data: dict, languages: list[str],
           lang: str | None, where: str, fetch_voices: bool) -> Scenario:
    """The scenario from its merged, language-resolved mapping ``data``."""
    root = path.parent
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, dict) or not raw_scenes:
        raise ScenarioError(f"{where}: missing key 'scenes' (expected a mapping of scenes)")
    if not data.get("base_url"):
        raise ScenarioError(f"{where}: missing key 'base_url'")
    sections = {}
    for key, allowed in SECTION_KEYS.items():
        sections[key] = data.get(key) or {}
        if not isinstance(sections[key], dict):
            raise ScenarioError(f"{where}: {key!r} must be a mapping")
        _reject_unknown(sections[key], allowed, where, f"{key}.")
    raw_style = data.get("style") or {}
    if not isinstance(raw_style, dict):
        raise ScenarioError(f"{where}: 'style' must be a mapping")
    settings = _parse_settings(data, raw_style, root, where)
    device = _parse_device(data.get("device"))
    devices = _parse_devices(data.get("devices"), where)
    style = _parse_style(raw_style, root, "style")
    intro = _parse_card("intro", data.get("intro"), root)
    outro = _parse_card("outro", data.get("outro"), root)
    scenes = {}
    for name, raw in raw_scenes.items():
        name = str(name)
        if not _SCENE_NAME.fullmatch(name):
            raise ScenarioError(
                f"scene {name!r}: invalid name (letters, digits, '_', '.', '-'; "
                "must not start with '.' or '-')")
        if name in RESERVED_SCENES:
            raise ScenarioError(f"scene {name!r}: name is reserved")
        scenes[name] = _parse_scene(name, raw, root)
    site_blur, own_blur = _blur(inherited, data, languages, lang)
    try:
        site = Site(
            base_url=data["base_url"],
            auth_hook=_resolve(sections["auth"].get("hook"), root),
            browser_executable=_executable(sections["browser"].get("executable"), root),
            blur=site_blur,
        )
        sc = Scenario(
            name=path.stem,
            path=path,
            root=root,
            title=data.get("title"),
            site=site,
            viewport=_parse_viewport(data["viewport"]) if "viewport" in data else DEFAULT_VIEWPORT,
            intro=intro,
            outro=outro,
            scenes=scenes,
            blur=own_blur,
            style=style,
            settings=settings,
            lang=lang,
            device=device,
            devices=devices,
        )
    except ValidationError as exc:
        raise ScenarioError(f"{where}: {_fmt_validation(exc)}") from None
    _check_sms_devices(sc)
    _check_settings(sc, fetch_voices)
    return sc


def _check_sms_devices(sc: Scenario) -> None:
    """An SMS scene needs a touch device, from the scene, the scenario or a base."""
    for name, scene in sc.scenes.items():
        if scene.sms is not None and (scene.device or sc.device or "desktop") == "desktop":
            raise ScenarioError(f"scene {name!r}: key 'sms': needs device: phone or tablet")


def _blur(inherited: dict, data: dict, languages: list[str],
          lang: str | None) -> tuple[Any, Any]:
    """(site part, scenario part) of the blur list: what the bases blur, then what the
    scenario adds (``merge`` already added them up into ``data``)."""
    try:
        base_blur = resolve_sets(inherited.get("blur"), languages, lang)
    except ValueError:  # a base set completed by the scenario's: all of it counts as own
        base_blur = None
    return split_blur(base_blur, data.get("blur"))


def _check_settings(sc: Scenario, fetch_voices: bool = False) -> None:
    """Cross-key rules only hold after the merge: check video-wide, then each scene that
    adds its own style layer."""
    from annai.settings import effective_settings  # annai.settings imports this module

    video = effective_settings(sc)
    _check_voices(sc, video, fetch_voices)
    for name, scene in sc.scenes.items():
        settings = video
        if scene.style:
            try:
                settings = effective_settings(sc, name)
            except ScenarioError as exc:
                raise ScenarioError(f"scene {name!r}: {exc}") from None
        _check_zooms(name, scene, settings.zoom.max_scale)


def _check_voices(sc: Scenario, video: Any, fetch: bool) -> None:
    """``voice: captions`` (in ``audio`` or on a scene) needs ``audio.tts``. A card has no
    captions: ``captions`` written on one is an error (``audio.voice: captions`` leaves cards
    silent)."""
    for which, card in (("intro", sc.intro), ("outro", sc.outro)):
        if card is not None and card.voice == "captions":
            raise ScenarioError(f"{which}: key 'voice': cards have no captions to speak")
    if video.audio.tts is not None:
        _check_say(video.audio)
        spoken = video.audio.voice == "captions" or any(
            scene.voice == "captions" for scene in sc.scenes.values())
        if spoken:
            _resolve_tts(sc, fetch)
        return
    needs = "key 'voice': 'captions' needs audio.tts"
    if video.audio.voice == "captions":
        raise ScenarioError(f"audio: {needs}")
    for name, scene in sc.scenes.items():
        if scene.voice == "captions":
            raise ScenarioError(f"scene {name!r}: {needs}")


def _check_say(audio: Any) -> None:
    """A phoneme entry (``/…/``) in ``audio.say`` needs a Kokoro ``audio.tts``: no other
    engine (piper, hub, espeak-ng, an argv list) reads phonemes."""
    from annai.say import is_phonemes  # annai.say is a leaf, but keep imports local like voices
    from annai.voices import KOKORO, TtsPreset

    tts = audio.tts
    kokoro = isinstance(tts, TtsPreset) and tts.engine in KOKORO
    for word, spoken in audio.say:
        if not is_phonemes(spoken):
            continue
        if not kokoro:
            raise ScenarioError(f"audio: key 'say': {word!r} uses phonemes ({spoken}), which "
                                f"only kokoro: and kokoro-torch: voices read")
        if tts.engine == "kokoro-torch" and str(tts.voice)[:1] not in "ab":
            raise ScenarioError(f"audio: key 'say': {word!r} uses phonemes ({spoken}), which "
                                f"{tts.spec} cannot read: phonemes need an English kokoro-torch "
                                f"voice (a_ or b_) or a kokoro: voice")


def _resolve_tts(sc: Scenario, fetch: bool) -> None:
    """A preset ``audio.tts`` that will speak: find its voice and engine now (a load error
    otherwise), and keep the resolved preset in the scenario's settings. A voice that is not
    installed is downloaded with ``fetch`` (``annai build``), else marked missing (``status``
    and ``record`` never download; the build refuses a missing voice)."""
    from annai.voices import TtsPreset, resolve_preset  # annai.voices imports this module

    value = sc.settings.get("audio", {}).get("tts")
    if isinstance(value, TtsPreset) and value.model is None:
        sc.settings["audio"]["tts"] = resolve_preset(value, fetch)


def _check_zooms(name: str, scene: Scene, max_scale: float) -> None:
    """Each explicit zoom factor of the scene's steps is at most its effective max_scale."""
    for index, step in enumerate(scene.steps, start=1):
        value = step.zoom_value
        if isinstance(value, float) and value > max_scale:
            raise ScenarioError(f"scene {name!r}, step {index}: key 'zoom': must be a number from "
                                f"1 to {max_scale:g} or 'out', got {value:g}")

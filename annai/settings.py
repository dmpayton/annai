"""The settings schema: every customization key, how it parses, its default and its side.

Blocks (``timing``, ``output``, ``audio``, ``style.caption|cursor|highlight|zoom|frame``) are
parsed at load into a ``Tree`` (block -> key -> validated value, only keys that were set and
not null). Precedence is per key: scene ``style`` > scenario (bases merged in) > default. ``resolve``
turns a tree into frozen dataclasses with defaults filled in.

Each key is ``record``-side (the browser waits or moves differently: a change re-records) or
``compose``-side (only the drawing changes: a change rebuilds). Fingerprints hash a key only
when its resolved value differs from ``resolve({})``, so writing a default changes nothing."""

import math
import re
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Literal, Sequence

from annai.devices import scene_window
from annai.durations import parse_duration
from annai.extends import origin
from annai.models import ScenarioError, _existing, check_color, effective_style, is_safe_color
from annai.say import SayMap, is_phonemes
from annai.voices import TtsPreset, parse_preset

if TYPE_CHECKING:
    from annai.models import Scenario

Side = Literal["record", "compose"]
Tree = dict[str, dict[str, Any]]
# Every parser takes (raw value, dotted key, base dir) so the schema can call them alike; only
# the file-naming parsers use ``base``.
Parser = Callable[[Any, str, Path], Any]


@dataclass(frozen=True)
class Key:
    parse: Parser  # (raw value, dotted key, base dir) -> value; raises ScenarioError naming the key
    default: Any
    side: Side
    is_file: bool = False


def _fail(dotted: str, message: str) -> ScenarioError:
    return ScenarioError(f"key {dotted!r}: {message}")


def _g(x: float) -> str:
    return f"{x:g}"


def _real(value: Any) -> bool:
    """A finite int or float; booleans are never numbers."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _resolve_str(value: str, base: Path) -> Path:
    """``models._resolve`` for a value known to be a string (never ``None``)."""
    return (base / Path(value).expanduser()).resolve()


def _range_check(v: float, raw: Any, dotted: str, lo: float, hi: float, above: bool,
                 what: str = "a number") -> None:
    if above and v <= lo:
        raise _fail(dotted, f"must be greater than {_g(lo)}, got {raw!r}")
    if v < lo or v > hi:
        raise _fail(dotted, f"must be {what} from {_g(lo)} to {_g(hi)}, got {raw!r}")


# --- leaf parser factories ------------------------------------------------------------------

def duration(lo: float, hi: float, *, above: bool = False) -> Parser:
    """Seconds in the duration grammar (``0.5s``, ``500ms``, ``1.5``), lo..hi (> lo if above)."""
    def parse(value: Any, dotted: str, base: Path) -> float:
        bad = f"must be a number from {_g(lo)} to {_g(hi)}, got {value!r}"
        if isinstance(value, bool) or not (isinstance(value, str) or _real(value)):
            raise _fail(dotted, bad)
        if _real(value):
            seconds = float(value)
        else:
            try:
                seconds = parse_duration(value)
            except ValueError:
                raise _fail(dotted, bad) from None
        _range_check(seconds, value, dotted, lo, hi, above)
        return seconds
    return parse


def number(lo: float, hi: float, *, integer: bool = False, above: bool = False) -> Parser:
    what = "a whole number" if integer else "a number"

    def parse(value: Any, dotted: str, base: Path) -> float | int:
        if not _real(value) or (integer and not float(value).is_integer()):
            raise _fail(dotted, f"must be {what} from {_g(lo)} to {_g(hi)}, got {value!r}")
        _range_check(float(value), value, dotted, lo, hi, above, what)
        return int(value) if integer else float(value)
    return parse


def int_choice(*values: int) -> Parser:
    listed = ", ".join(str(v) for v in values)

    def parse(value: Any, dotted: str, base: Path) -> int:
        if type(value) is not int or value not in values:
            raise _fail(dotted, f"must be one of {listed}, got {value!r}")
        return value
    return parse


def choice(*values: str) -> Parser:
    listed = ", ".join(values)

    def parse(value: Any, dotted: str, base: Path) -> str:
        if not isinstance(value, str) or value not in values:
            raise _fail(dotted, f"must be one of {listed}, got {value!r}")
        return value
    return parse


def boolean() -> Parser:
    def parse(value: Any, dotted: str, base: Path) -> bool:
        if not isinstance(value, bool):
            raise _fail(dotted, "must be true or false")
        return value
    return parse


def color() -> Parser:
    def parse(value: Any, dotted: str, base: Path) -> str:
        return check_color(value, dotted)
    return parse


def color_or_image() -> Parser:
    """Colour first (like card backgrounds): a safe colour is a colour, else an image path."""
    def parse(value: Any, dotted: str, base: Path) -> str | Path:
        if not isinstance(value, str) or not value.strip():
            raise _fail(dotted, "must be a colour or an image path")
        if is_safe_color(value):
            return value.strip()
        path = _resolve_str(value.strip(), base)
        if not path.is_file():
            raise _fail(dotted, f"not a colour, and file not found: {path}")
        return path
    return parse


def bool_or_text() -> Parser:
    """``true``, ``false`` or a string (numbers are taken as their text)."""
    def parse(value: Any, dotted: str, base: Path) -> bool | str:
        if isinstance(value, bool):
            return value
        if isinstance(value, (str, int, float)):
            return str(value)
        raise _fail(dotted, "must be true, false or a string")
    return parse


def existing_file() -> Parser:
    def parse(value: Any, dotted: str, base: Path) -> Path:
        return _existing(value, base, dotted)
    return parse


def voice_mode() -> Parser:
    """``audio.voice``: the keyword ``captions`` or ``false`` (files are per scene or card)."""
    def parse(value: Any, dotted: str, base: Path) -> str | bool:
        if value is False or value == "captions":
            return value
        raise _fail(dotted, "must be 'captions' or false")
    return parse


def text() -> Parser:
    def parse(value: Any, dotted: str, base: Path) -> str:
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise _fail(dotted, "must be a string")
        return str(value)
    return parse


_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*"
                   r"(:[0-9]{1,5})?$")


def host_name() -> Parser:
    """A host name with an optional ``:port`` (1-65535); no scheme, path or spaces."""
    def parse(value: Any, dotted: str, base: Path) -> str:
        text = value.strip() if isinstance(value, str) else None
        if text and _HOST.match(text):
            port = text.partition(":")[2]
            if not port or 1 <= int(port) <= 65535:
                return text
        raise _fail(dotted, f"must be a host name with an optional :port, got {value!r}")
    return parse


def items(parse_one: Parser, *, unique: bool = True, nonempty: bool = True) -> Parser:
    """A list of ``parse_one`` values, returned as a tuple."""
    def parse(value: Any, dotted: str, base: Path) -> tuple:
        if not isinstance(value, list):
            raise _fail(dotted, "must be a list")
        if nonempty and not value:
            raise _fail(dotted, "must not be empty")
        out = []
        for item in value:
            parsed = parse_one(item, dotted, base)
            if unique and parsed in out:
                raise _fail(dotted, f"duplicate {item!r}")
            out.append(parsed)
        return tuple(out)
    return parse


def even_int(lo: int, hi: int) -> Parser:
    """A whole number from lo to hi that is even (video dimensions)."""
    def parse(value: Any, dotted: str, base: Path) -> int:
        if type(value) is not int or value % 2 or not lo <= value <= hi:
            raise _fail(dotted, f"must be an even whole number from {lo} to {hi}, got {value!r}")
        return value
    return parse


def choice_set(*values: str) -> Parser:
    """A non-empty list of distinct ``values``, as a tuple in the order ``values`` lists them
    (a set: the order it is written in does not matter)."""
    each = items(choice(*values))

    def parse(value: Any, dotted: str, base: Path) -> tuple[str, ...]:
        given = each(value, dotted, base)
        return tuple(v for v in values if v in given)
    return parse


def say_map() -> Parser:
    """``audio.say``: a mapping of a word or phrase to how it is spoken (a respelling, or
    ``/ipa/`` for the Kokoro engines), returned as a tuple of pairs sorted by word."""
    def parse(value: Any, dotted: str, base: Path) -> "SayMap":
        if not isinstance(value, dict):
            raise _fail(dotted, "must be a mapping of a word to how it is spoken")
        pairs = []
        for word, spoken in value.items():
            if not isinstance(word, str) or not word or word != word.strip():
                raise _fail(dotted, f"each word must be text without leading or trailing "
                                    f"spaces, got {word!r}")
            if isinstance(spoken, bool) or not isinstance(spoken, (str, int, float)):
                raise _fail(dotted, f"{word!r}: the spoken form must be text")
            spoken = str(spoken)
            if spoken != spoken.strip():
                raise _fail(dotted, f"{word!r}: the spoken form must not start or end with "
                                    f"spaces, got {spoken!r}")
            if not spoken:
                raise _fail(dotted, f"{word!r}: the spoken form must not be empty")
            if (spoken.startswith("/") or spoken.endswith("/")) and not is_phonemes(spoken):
                raise _fail(dotted, f"{word!r}: phonemes are written /…/ with at least one "
                                    f"character between the slashes, got {spoken!r}")
            if is_phonemes(spoken):
                inner = spoken[1:-1]
                if "/" in inner or not inner.strip():
                    raise _fail(dotted, f"{word!r}: phonemes are written /…/ with no / "
                                        f"inside, got {spoken!r}")
                if "[" in word or "]" in word:
                    raise _fail(dotted, f"{word!r}: a word with a phoneme value cannot "
                                        f"contain [ or ]")
            pairs.append((word, spoken))
        return tuple(sorted(pairs))
    return parse


_PLACEHOLDER = re.compile(r"\{(\w*)\}")


def tts() -> Parser:
    """``audio.tts``: an argv list (``argv``), or a preset string (``voices.parse_preset``:
    ``piper:<voice>``, ``espeak-ng``, ``espeak-ng:<voice>``, ``kokoro:<voice>``,
    ``kokoro-torch:<voice>``)."""
    as_argv = argv(("out", "text"), ("out",))

    def parse(value: Any, dotted: str, base: Path) -> "tuple[str, ...] | TtsPreset":
        if isinstance(value, str):
            return parse_preset(value, dotted, base)
        return as_argv(value, dotted, base)
    return parse


def argv(placeholders: Sequence[str], required: Sequence[str]) -> Parser:
    """A command as an argv list (never run through a shell), with ``{name}`` placeholders."""
    def parse(value: Any, dotted: str, base: Path) -> tuple[str, ...]:
        if not isinstance(value, list):
            raise _fail(dotted, "must be a list")
        if not value:
            raise _fail(dotted, "must not be empty")
        if any(isinstance(a, bool) or not isinstance(a, (str, int, float)) for a in value):
            raise _fail(dotted, "must be a list of strings")
        args = tuple(str(a) for a in value)
        if not all(args):
            raise _fail(dotted, "must be a list of non-empty strings")
        found = [name for a in args for name in _PLACEHOLDER.findall(a)]
        for name in found:
            if name not in placeholders:
                raise _fail(dotted, f"unknown placeholder '{{{name}}}'")
        for name in required:
            if name not in found:
                raise _fail(dotted, f"needs the placeholder '{{{name}}}'")
        return args
    return parse


SIZE_PRESETS = {"720p": 720, "1080p": 1080, "1440p": 1440, "4k": 2160}
FORMATS = ("mp4", "webm", "gif")
ASPECTS = ("16:9", "9:16", "1:1", "4:5")
_SIZE = re.compile(r"^\s*(\d+)\s*[xX]\s*(\d+)\s*$")
MAX_SIDE = 7680  # px, either side of an explicit output size (8K UHD's width)


def output_size() -> Parser:
    """A preset name, or ``WIDTHxHEIGHT`` (positive, even, each side at most ``MAX_SIDE``)
    returned as ``"WxH"``."""
    def parse(value: Any, dotted: str, base: Path) -> str:
        bad = (f"must be one of {', '.join(SIZE_PRESETS)} or WIDTHxHEIGHT (positive, even "
               f"numbers), got {value!r}")
        if not isinstance(value, str):
            raise _fail(dotted, bad)
        if value.strip() in SIZE_PRESETS:
            return value.strip()
        match = _SIZE.match(value)
        if not match or any(int(g) <= 0 or int(g) % 2 for g in match.groups()):
            raise _fail(dotted, bad)
        size = f"{int(match.group(1))}x{int(match.group(2))}"
        if any(int(g) > MAX_SIDE for g in match.groups()):
            raise _fail(dotted, f"each side must be at most {MAX_SIDE} px, got {size!r}")
        return size
    return parse


_PERCENT = re.compile(r"^\s*(\d+)%\s*$")


def length_px_or_percent(lo_px: int, hi_px: int) -> Parser:
    """A whole number of px (returned as int) or ``"NN%"`` with NN 10..100 (returned as str)."""
    def parse(value: Any, dotted: str, base: Path) -> int | str:
        if type(value) is int and lo_px <= value <= hi_px:
            return value
        match = _PERCENT.match(value) if isinstance(value, str) else None
        if match and 10 <= int(match.group(1)) <= 100:
            return f"{int(match.group(1))}%"
        raise _fail(dotted, f"must be a whole number of px from {lo_px} to {hi_px} "
                            f"or 'NN%' from 10% to 100%, got {value!r}")
    return parse


# --- the schema -----------------------------------------------------------------------------

EASINGS = ("ease-in-out", "ease-out", "ease-in", "linear")
ZOOM_SCALE = 1.8  # style.zoom.scale when it is not set (at most max_scale)
ZOOM_VERBS = ("click", "fill", "select", "hover", "drag", "highlight")  # style.zoom.on

SCHEMA: dict[str, dict[str, Key]] = {
    "timing": {
        "glide_speed": Key(number(0, 20000, above=True), 1600.0, "record"),
        "glide_min": Key(duration(0, 5), 0.2, "record"),
        "glide_max": Key(duration(0, 5), 0.7, "record"),
        "click_pause": Key(duration(0, 10), 0.4, "record"),
        "scroll_pause": Key(duration(0, 10), 1.2, "record"),
        "settle": Key(duration(0, 10), 0.5, "record"),
        "drag_pause": Key(duration(0, 10), 0.2, "record"),
        "step_hold": Key(duration(0, 60), 0.0, "record"),
        "fade": Key(duration(0, 2), 0.4, "compose"),
        "caption_fade": Key(duration(0, 1), 0.15, "compose"),
        "ripple": Key(duration(0.1, 2), 0.35, "compose"),
        "still_hold": Key(duration(0, 600, above=True), 3.0, "compose"),
        "card_hold": Key(duration(0, 600, above=True), 3.0, "compose"),
    },
    "output": {
        # The browser's device scale factor: 2 films 2x pixels (crisp text). Video-wide.
        "scale": Key(int_choice(1, 2), 1, "record"),
        # The canvas (spec 5.2). None: the recorded size. Both reach the compose fingerprint as
        # one derived "canvas" input (cache.py), not as these keys.
        "size": Key(output_size(), None, "compose"),
        "aspect": Key(choice(*ASPECTS), None, "compose"),
        # Extra files written next to the mp4 (spec 5.3); the mp4 is always written.
        "formats": Key(choice_set(*FORMATS), ("mp4",), "compose"),
        # None: min(canvas width, 960), resolved at build time (the canvas is not known here).
        "gif_width": Key(even_int(160, 1920), None, "compose"),
        # GIF frame delays are whole centiseconds: 12 plays at 12.5 fps (5, 10, 20, 25 are exact).
        "gif_fps": Key(number(5, 25, integer=True), 12, "compose"),
    },
    # Video-wide (scenario and bases, not a scene block). music: any file ffmpeg reads.
    "audio": {
        "music": Key(existing_file(), None, "compose", is_file=True),
        "music_volume": Key(number(0, 1), 0.25, "compose"),
        "music_fade": Key(duration(0, 10), 1.0, "compose"),
        "music_loop": Key(boolean(), True, "compose"),
        "duck": Key(number(0, 1), 0.35, "compose"),  # music level under a voice; 1: no ducking
        "voice_volume": Key(number(0, 2), 1.0, "compose"),
        # The voice of scenes and cards that set none: speak their captions, or silence.
        "voice": Key(voice_mode(), False, "compose"),
        # The TTS command, an argv run without a shell: {out} the wav to write, {text} the
        # text (else on stdin). Hashed by argv only: the engine and its model are not (D22).
        # Or a preset (piper:<voice>, espeak-ng[:<voice>]), hashed by the string and the
        # voice's .onnx size and .onnx.json bytes (fingerprint_inputs), never by a path.
        "tts": Key(tts(), None, "compose"),
        # Word -> how it is spoken (video-wide; bases merge per word). The caption on screen
        # is never changed. The whole map is a compose input; the voice cache keeps a rebuild
        # to the captions whose spoken text changed.
        "say": Key(say_map(), (), "compose"),
    },
    "style.caption": {
        "position": Key(choice("top", "bottom"), "bottom", "compose"),
        "size": Key(number(12, 96, integer=True), 31, "compose"),
        "color": Key(color(), "#fff", "compose"),
        "background": Key(color(), "rgba(20,16,24,.86)", "compose"),
        "max_width": Key(length_px_or_percent(200, 4000), None, "compose"),
        "margin": Key(number(0, 400, integer=True), 22, "compose"),
    },
    "style.cursor": {
        "style": Key(choice("arrow", "hand", "dot", "none"), "arrow", "compose"),
        "size": Key(number(0.5, 3), 1.0, "compose"),
        "ripple": Key(boolean(), True, "compose"),
        "ripple_color": Key(color(), None, "compose"),  # None: the accent
    },
    "style.highlight": {
        "color": Key(color(), None, "compose"),  # None: the accent
        "padding": Key(number(0, 64, integer=True), 6, "compose"),
        "ring": Key(boolean(), True, "compose"),
        "spotlight": Key(boolean(), False, "compose"),
        "dim": Key(number(0.1, 0.9), 0.55, "compose"),
    },
    "style.zoom": {
        "auto": Key(boolean(), False, "compose"),
        # None: ZOOM_SCALE, capped at max_scale (resolve). Only a written scale must fit.
        "scale": Key(number(1, 4), None, "compose"),
        "max_scale": Key(number(1, 4), 2.5, "compose"),
        "ease": Key(duration(0.1, 3), 0.6, "compose"),
        "easing": Key(choice(*EASINGS), "ease-in-out", "compose"),
        "linger": Key(duration(0, 10), 1.2, "compose"),
        "on": Key(choice_set(*ZOOM_VERBS), ("click", "fill", "select", "highlight"), "compose"),
    },
    # Site and scenario only (not a scene block). padding and background default by window
    # (resolve): 48 and #64748b with a window, 0 and #000 without.
    "style.frame": {
        "window": Key(choice("none", "browser", "plain"), "none", "compose"),
        "title": Key(text(), None, "compose"),
        "url": Key(bool_or_text(), True, "compose"),
        "host": Key(host_name(), None, "compose"),
        "theme": Key(choice("light", "dark"), "light", "compose"),
        "padding": Key(number(0, 400, integer=True), None, "compose"),
        "radius": Key(number(0, 40, integer=True), 12, "compose"),
        "shadow": Key(boolean(), True, "compose"),
        "background": Key(color_or_image(), None, "compose", is_file=True),
    },
}
TOP_BLOCKS = tuple(b for b in SCHEMA if "." not in b)  # timing, output, audio
STYLE_BLOCKS = tuple(b.split(".", 1)[1] for b in SCHEMA if b.startswith("style."))
SCENE_STYLE_BLOCKS = ("caption", "cursor", "highlight", "zoom")


def parse_blocks(raw: dict, base: Path, where: str, blocks: Iterable[str]) -> Tree:
    """Validate the mapping ``raw`` found at ``where``.

    With one top-level block (``["timing"]``), ``raw`` is that block's mapping and keys are
    named as is (``timing: key 'fade'``). With nested blocks (``["style.cursor", ...]``),
    ``raw`` is the parent mapping (``style``) and keys are named ``cursor.size``. Unknown keys
    are errors; null values and null blocks are "not set"."""
    blocks = list(blocks)
    tree: Tree = {}
    if len(blocks) == 1 and "." not in blocks[0]:
        sections = {"": (blocks[0], raw)}
    else:
        parents = {b.rsplit(".", 1)[0] for b in blocks}
        if len(parents) != 1 or any("." not in b for b in blocks):
            raise ValueError(f"parse_blocks: blocks must share one parent, got {blocks}")
        names = {b.rsplit(".", 1)[1]: b for b in blocks}
        for name in raw:
            if name not in names:
                raise ScenarioError(f"{where}: unknown key {str(name)!r}")
        sections = {}
        for name, value in raw.items():
            if value is None:
                continue
            if not isinstance(value, dict):
                raise ScenarioError(f"{where}: key {name!r}: must be a mapping")
            sections[f"{name}."] = (names[name], value)
    for prefix, (block, mapping) in sections.items():
        schema = SCHEMA[block]
        if "on" in schema:
            if False in mapping:  # ``off:`` (YAML 1.1 False)
                raise ScenarioError(f"{where}: unknown key {prefix + 'off'!r} (did you mean on?)")
            if True in mapping:  # an unquoted ``on:`` (or yes:/true:) is YAML 1.1 True
                if "on" in mapping:
                    raise ScenarioError(f"{where}: key {prefix + 'on'!r} is duplicated")
                mapping = {("on" if k is True else k): v for k, v in mapping.items()}
        for key in mapping:
            if key not in schema:
                raise ScenarioError(f"{where}: unknown key {prefix + str(key)!r}")
        values = {}
        for key, value in mapping.items():
            if value is None:
                continue
            try:
                values[key] = schema[key].parse(value, prefix + key, origin(value, base))
            except ScenarioError as exc:
                raise ScenarioError(f"{where}: {exc}") from None
        if values:
            tree[block] = values
    return tree


def merge(*layers: Tree) -> Tree:
    """Per key, the last layer that sets it wins. Inputs are not modified."""
    out: Tree = {}
    for layer in layers:
        for block, values in layer.items():
            out.setdefault(block, {}).update(values)
    return out


def effective_tree(sc: "Scenario", scene: str | None = None) -> Tree:
    """The scenario (bases merged in), then the scene's ``style`` (none for cards or
    ``scene=None``)."""
    layers = [sc.settings]
    if scene is not None and scene in sc.scenes:
        layers.append(sc.scenes[scene].style)
    return merge(*layers)


# --- resolved settings ----------------------------------------------------------------------

@dataclass(frozen=True)
class Timing:
    glide_speed: float = 1600.0
    glide_min: float = 0.2
    glide_max: float = 0.7
    click_pause: float = 0.4
    scroll_pause: float = 1.2
    settle: float = 0.5
    drag_pause: float = 0.2
    step_hold: float = 0.0
    fade: float = 0.4
    caption_fade: float = 0.15
    ripple: float = 0.35
    still_hold: float = 3.0
    card_hold: float = 3.0


@dataclass(frozen=True)
class CaptionLook:
    """``style.caption``. ``template`` is the flat ``style.caption_template`` file (not a
    schema key: ``effective_settings`` fills it from the effective ``Style``)."""
    position: str = "bottom"
    size: int = 31
    color: str = "#fff"
    background: str = "rgba(20,16,24,.86)"
    max_width: int | str | None = None  # px, "NN%", or None = min(1500px, 90vw)
    margin: int = 22
    template: Path | None = None


@dataclass(frozen=True)
class CursorLook:
    """``style.cursor``. ``ripple_color`` None means the accent."""
    style: str = "arrow"
    size: float = 1.0
    ripple: bool = True
    ripple_color: str | None = None


@dataclass(frozen=True)
class HighlightLook:
    """``style.highlight``. ``color`` None means the accent; ``padding`` is px between the
    element and the ring (and the spotlight's box); ``dim`` is how much the spotlight darkens."""
    color: str | None = None
    padding: int = 6
    ring: bool = True
    spotlight: bool = False
    dim: float = 0.55


@dataclass(frozen=True)
class OutputLook:
    """``output``. ``scale`` is the device scale factor scenes are recorded at (1 or 2);
    ``size`` a preset or ``"WxH"``; ``aspect`` the canvas shape (None: not set)."""
    scale: int = 1
    size: str | None = None
    aspect: str | None = None
    formats: tuple[str, ...] = ("mp4",)
    gif_width: int | None = None
    gif_fps: int = 12


@dataclass(frozen=True)
class FrameLook:
    """``style.frame``, video-wide. ``url``: True shows the scene's page URL, False hides the
    field, a string is shown as is. ``host`` replaces ``base_url``'s host:port in the shown
    URL. ``padding`` (CSS px) and ``background`` (a safe colour or an image path) are
    resolved: their defaults depend on ``window`` (see ``resolve``).
    ``window`` is ``none``, ``browser`` or ``plain`` as written, or one of the internal values
    ``phone``, ``tablet`` (a touch scene's device) and ``mail`` (a desktop email scene) that
    ``effective_settings`` sets per scene (``devices.scene_window``); they cannot be written."""
    window: str = "none"
    title: str | None = None
    url: bool | str = True
    host: str | None = None
    theme: str = "light"
    padding: int = 0
    radius: int = 12
    shadow: bool = True
    background: str | Path = "#000"


@dataclass(frozen=True)
class ZoomLook:
    """``style.zoom``: the automatic mode (``auto`` on the verbs in ``on``) and every move's
    look. ``scale`` and ``max_scale`` are zoom factors (``scale`` resolved: 1.8 when not set,
    capped at ``max_scale``); ``ease`` and ``linger`` seconds."""
    auto: bool = False
    scale: float = 1.8
    max_scale: float = 2.5
    ease: float = 0.6
    easing: str = "ease-in-out"
    linger: float = 1.2
    on: tuple[str, ...] = ("click", "fill", "select", "highlight")


@dataclass(frozen=True)
class AudioLook:
    """``audio``, video-wide. ``music`` is a file (resolved, exists at load) or None;
    ``music_fade`` seconds in at 0 and out at the end; ``duck`` multiplies the music while a
    voice plays (1: no ducking)."""
    music: Path | None = None
    music_volume: float = 0.25
    music_fade: float = 1.0
    music_loop: bool = True
    duck: float = 0.35
    voice_volume: float = 1.0
    voice: Literal["captions", False] = False
    tts: "tuple[str, ...] | TtsPreset | None" = None
    say: SayMap = ()


WINDOW_PADDING = 48  # px around a window when padding is not set
WINDOW_BACKGROUND = "#64748b"  # behind a window when background is not set


@dataclass(frozen=True)
class Settings:
    timing: Timing = Timing()
    caption: CaptionLook = CaptionLook()
    cursor: CursorLook = CursorLook()
    highlight: HighlightLook = HighlightLook()
    output: OutputLook = OutputLook()
    frame: FrameLook = FrameLook()
    zoom: ZoomLook = ZoomLook()
    audio: AudioLook = AudioLook()


# Block -> the dataclass its keys resolve into; the Settings field is the block's last name
# segment (``style.cursor`` -> ``Settings.cursor``). Blocks without keys yet are absent.
SECTIONS: dict[str, type] = {"timing": Timing, "style.caption": CaptionLook,
                             "style.cursor": CursorLook, "style.highlight": HighlightLook,
                             "output": OutputLook, "style.frame": FrameLook,
                             "style.zoom": ZoomLook, "audio": AudioLook}
assert all(block in SECTIONS for block, keys in SCHEMA.items() if keys), \
    "every SCHEMA block with keys needs a SECTIONS entry"


def _where(block: str, key: str) -> str:
    """How errors name a key: ``timing: key 'glide_max'`` or ``style: key 'zoom.scale'``."""
    if "." in block:
        parent, name = block.rsplit(".", 1)
        return f"{parent}: key {f'{name}.{key}'!r}"
    return f"{block}: key {key!r}"


def resolve(tree: Tree) -> Settings:
    """Fill defaults (contextual ones included) and check cross-key rules."""
    sections = {}
    for block, cls in SECTIONS.items():
        given = tree.get(block, {})
        values = {k: given.get(k, key.default) for k, key in SCHEMA[block].items()}
        sections[block.rsplit(".", 1)[-1]] = cls(**values)
    frame = sections["frame"]
    window = frame.window != "none"
    sections["frame"] = replace(
        frame,
        padding=frame.padding if frame.padding is not None else (WINDOW_PADDING if window else 0),
        background=(frame.background if frame.background is not None
                    else WINDOW_BACKGROUND if window else "#000"))
    settings = Settings(**sections)
    t = settings.timing
    if t.glide_max < t.glide_min:
        raise ScenarioError(f"{_where('timing', 'glide_max')}: must be at least glide_min "
                            f"({_g(t.glide_min)}), got {_g(t.glide_max)}")
    out = settings.output
    if out.size is not None and out.aspect is not None and out.size not in SIZE_PRESETS:
        raise ScenarioError(f"{_where('output', 'aspect')}: cannot be combined with an "
                            f"explicit size")
    if "mp4" not in out.formats:
        raise ScenarioError(f"{_where('output', 'formats')}: must include mp4 "
                            f"(the build always writes it)")
    z = settings.zoom
    if z.scale is None:  # not written at any level: the default, within max_scale
        settings = replace(settings, zoom=replace(z, scale=min(ZOOM_SCALE, z.max_scale)))
    elif z.scale > z.max_scale:
        raise ScenarioError(f"{_where('style.zoom', 'scale')}: must be from 1 to max_scale "
                            f"({_g(z.max_scale)}), got {_g(z.scale)}")
    return settings


DEFAULT_SETTINGS = resolve({})

GIF_DEFAULT_MAX = 960  # px: the default gif width is min(canvas width, this)


def gif_size_for(out: OutputLook, canvas_width: int) -> tuple[int, int]:
    """The (width, fps) the gif is written at: ``gif_width`` (default ``GIF_DEFAULT_MAX``)
    never wider than the canvas, rounded down to even. Shared by the build and the
    fingerprint, so writing the default out changes nothing."""
    width = min(out.gif_width or GIF_DEFAULT_MAX, canvas_width)
    return width // 2 * 2, out.gif_fps


def effective_settings(sc: "Scenario", scene: str | None = None) -> Settings:
    """Resolved settings for a scene (or video-wide with ``None``). Not cached: tests mutate
    scenarios."""
    from annai.render import safe_accent  # render imports this module
    from annai.sprites import parse_color

    tree = effective_tree(sc, scene)
    window = scene_window(sc, scene)
    if window is not None:  # internal: padding and background then take the window defaults
        tree = {**tree, "style.frame": {**tree.get("style.frame", {}), "window": window}}
    settings = resolve(tree)
    style = effective_style(sc)
    accent = parse_color(safe_accent(style))
    # The accent written out is the default: it must not move the fingerprint.
    ripple = settings.cursor.ripple_color
    if ripple is not None and parse_color(ripple) == accent:
        settings = replace(settings, cursor=replace(settings.cursor, ripple_color=None))
    ring = settings.highlight.color
    if ring is not None and parse_color(ring) == accent:
        settings = replace(settings, highlight=replace(settings.highlight, color=None))
    template = style.caption_template
    if template is None:
        return settings
    return replace(settings, caption=replace(settings.caption, template=template))


def scene_voice(sc: "Scenario", scene: str) -> "Path | Literal['captions', False]":
    """A scene's or card's voice: its own ``voice``, else ``audio.voice``."""
    own = (sc.intro if scene == "_intro" else sc.outro if scene == "_outro"
           else sc.scenes[scene])
    if own is not None and own.voice is not None:
        return own.voice
    return effective_settings(sc, None).audio.voice


# Keys hashed through a derived input instead of by value (the canvas, see cache.py).
DERIVED_INPUTS = ("output.size", "output.aspect", "output.gif_width", "output.gif_fps")


def _record_extras(sc: "Scenario", scene: str, settings: Settings) -> dict[str, Any]:
    """Record-side inputs derived from compose-looking settings. A top caption moves the
    clearance ``highlight`` scrolls to, which only matters in a scene that can highlight while
    filmed (a ``highlight`` or ``run`` step) or whose ``setup`` scrolls the page."""
    one = sc.scenes.get(scene)
    if one is None or settings.caption.position != "top":
        return {}
    if one.setup is not None or any(step.verb in ("highlight", "run") for step in one.steps):
        return {"caption_clearance": "top"}
    return {}


def fingerprint_inputs(sc: "Scenario", scene: str, side: Side) -> tuple[dict[str, Any], list[Path]]:
    """The ``side`` keys whose resolved value differs from ``DEFAULT_SETTINGS``, keyed
    ``block.key``, plus the files named by such ``is_file`` keys. Paths are left as Paths
    for the caller to make portable."""
    settings = effective_settings(sc, scene)
    inputs: dict[str, Any] = {}
    files: list[Path] = []
    for block in SECTIONS:
        name = block.rsplit(".", 1)[-1]
        mine, default = getattr(settings, name), getattr(DEFAULT_SETTINGS, name)
        for field in fields(mine):
            key = SCHEMA[block].get(field.name)
            if key is None or key.side != side or f"{block}.{field.name}" in DERIVED_INPUTS:
                continue
            value = getattr(mine, field.name)
            if value == getattr(default, field.name):
                continue
            if isinstance(value, TtsPreset):  # the string, .onnx size and .onnx.json bytes
                inputs[f"{block}.{field.name}"] = value.fingerprint()
                if value.config is not None:
                    files.append(value.config)
                continue
            inputs[f"{block}.{field.name}"] = value
            if key.is_file and isinstance(value, Path):
                files.append(value)
    if side == "record":
        inputs.update(_record_extras(sc, scene, settings))
    return inputs, files

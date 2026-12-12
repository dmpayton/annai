"""Scenario and site models, and the YAML loader."""

import math
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from annai.durations import parse_duration

VERBS = (
    "go", "click", "hover", "fill", "select", "drag", "scroll",
    "highlight", "caption", "hold", "wait_for", "screenshot", "run",
)
RESERVED_SCENES = ("_intro", "_outro")
DEFAULT_VIEWPORT = (1920, 1080)
_NTH_PERCENT = re.compile(r"^\d+%$")
_SCENE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
SCENARIO_KEYS = ("title", "site", "viewport", "intro", "outro", "scenes", "blur")
SITE_KEYS = {
    "base_url": None, "blur": None,
    "auth": ("hook",), "browser": ("executable",), "style": ("caption_font", "accent", "logo"),
}


class ScenarioError(Exception):
    """A scenario or site file is invalid. The message names scene/step/key."""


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
        if self.name is not None and self.role is None:
            raise ValueError("'name' is only valid with 'role'")
        return self

    @field_validator("nth")
    @classmethod
    def _check_nth(cls, value: int | str | None) -> int | str | None:
        if isinstance(value, str) and not _NTH_PERCENT.match(value):
            raise ValueError(f"nth must be an index or 'NN%', got {value!r}")
        return value


LOCATOR_VERBS = ("click", "hover", "highlight", "wait_for")


def _locator(value: Any, key: str) -> Locator:
    try:
        return Locator.model_validate(value)
    except ValidationError as exc:
        detail = "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())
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
    """

    verb: str
    arg: Any = None
    caption: str | None = None
    hold: float | None = None

    @classmethod
    def from_raw(cls, raw: Any, root: Path | None = None) -> "Step":
        """Build from a YAML step mapping; raises ValueError describing the problem."""
        if not isinstance(raw, dict):
            raise ValueError("step must be a mapping")
        keys = [k for k in raw if k not in ("caption", "hold")]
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
        else:
            raise ValueError("empty step")
        try:
            hold = None if "hold" not in raw else parse_duration(raw["hold"])
        except ValueError as exc:
            raise ValueError(f"key 'hold': {exc}") from None
        caption = raw.get("caption")
        if caption is not None and not isinstance(caption, str):
            raise ValueError("key 'caption': must be a string")
        if verb == "caption" and not keys:
            return cls(verb="caption", arg=caption, hold=hold)
        if verb == "hold" and not keys:
            return cls(verb="hold", arg=hold)
        return cls(verb=verb, arg=_build_arg(verb, raw[verb], root), caption=caption, hold=hold)


def _build_arg(verb: str, value: Any, root: Path | None) -> Any:
    if verb == "highlight" and (value is None or (isinstance(value, str) and not value.strip())):
        return None  # clears the ring
    if verb in LOCATOR_VERBS:
        return _locator(value, verb)
    if verb in ("fill", "select"):
        if not isinstance(value, dict) or "value" not in value:
            raise ValueError(f"key {verb!r}: needs a locator and 'value'")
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


class Scene(BaseModel):
    start: str | None = None
    setup: Path | None = None
    steps: list[Step] = []
    still: Path | None = None
    caption: str | None = None
    hold: float | None = None


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card: str
    subtitle: str | None = None


class Style(BaseModel):
    caption_font: str | None = None
    accent: str | None = None
    logo: Path | None = None


class Site(BaseModel):
    base_url: str
    auth_hook: Path | None = None
    browser_executable: Path | None = None
    style: Style = Style()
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

    def ordered_scene_names(self) -> list[str]:
        names = list(self.scenes)
        if self.intro:
            names.insert(0, "_intro")
        if self.outro:
            names.append("_outro")
        return names


def _read_yaml(path: Path, what: str) -> dict:
    try:
        data = yaml.safe_load(path.read_text())
    except OSError as exc:
        raise ScenarioError(f"cannot read {what} {path}: {exc.strerror}") from None
    except yaml.YAMLError as exc:
        raise ScenarioError(f"{what} {path}: invalid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise ScenarioError(f"{what} {path}: expected a mapping at top level")
    return data


def _resolve(value: Any, base: Path) -> Path | None:
    if value is None:
        return None
    return (base / Path(str(value)).expanduser()).resolve()


def _fmt_validation(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}" for e in exc.errors()
    )


def _reject_unknown(data: dict, allowed, what: str, prefix: str = "") -> None:
    unknown = [str(k) for k in data if k not in allowed]
    if unknown:
        raise ScenarioError(f"{what}: unknown key {prefix + sorted(unknown)[0]!r}")


def load_site(path: Path) -> Site:
    data = _read_yaml(path, "site file")
    base = path.parent
    _reject_unknown(data, SITE_KEYS, f"site file {path}")
    sections = {}
    for key in ("auth", "browser", "style"):
        sections[key] = data.get(key) or {}
        if not isinstance(sections[key], dict):
            raise ScenarioError(f"site file {path}: {key!r} must be a mapping")
        _reject_unknown(sections[key], SITE_KEYS[key], f"site file {path}", f"{key}.")
    auth, browser, style = sections["auth"], sections["browser"], sections["style"]
    try:
        return Site(
            base_url=data.get("base_url"),
            auth_hook=_resolve(auth.get("hook"), base),
            browser_executable=_resolve(browser.get("executable"), base),
            style=Style(
                caption_font=style.get("caption_font"),
                accent=style.get("accent"),
                logo=_resolve(style.get("logo"), base),
            ),
            blur=data.get("blur") or [],
        )
    except ValidationError as exc:
        raise ScenarioError(f"site file {path}: {_fmt_validation(exc)}") from None


def _parse_viewport(value: Any) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d+)\s*x\s*(\d+)\s*", str(value))
    if not match:
        raise ScenarioError(f"viewport: expected WIDTHxHEIGHT, got {value!r}")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ScenarioError(
            f"viewport: width and height must be positive even numbers (H.264 yuv420p), "
            f"got {width}x{height}")
    return width, height


def _parse_scene(name: str, raw: Any, root: Path) -> Scene:
    if not isinstance(raw, dict):
        raise ScenarioError(f"scene {name!r}: must be a mapping")
    unknown = set(raw) - {"start", "setup", "steps", "still", "caption", "hold"}
    if unknown:
        raise ScenarioError(f"scene {name!r}: unknown key {sorted(unknown)[0]!r}")
    if raw.get("still") and raw.get("steps"):
        raise ScenarioError(f"scene {name!r}: cannot have both 'still' and 'steps'")
    if not raw.get("still") and not raw.get("steps"):
        raise ScenarioError(f"scene {name!r}: needs either 'still' or 'steps'")
    if raw.get("steps") is not None and not isinstance(raw["steps"], list):
        raise ScenarioError(f"scene {name!r}: 'steps' must be a list")
    if raw.get("still"):
        for key in ("start", "setup"):
            if raw.get(key) is not None:
                raise ScenarioError(f"scene {name!r}: {key!r} is not allowed on a still scene")
    caption = raw.get("caption")
    if caption is not None and not isinstance(caption, str):
        raise ScenarioError(f"scene {name!r}: key 'caption': must be a string")
    try:
        hold = None if raw.get("hold") is None else parse_duration(raw["hold"])
    except ValueError as exc:
        raise ScenarioError(f"scene {name!r}: key 'hold': {exc}") from None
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
            still=_resolve(raw.get("still"), root),
            caption=caption,
            hold=hold,
        )
    except (ValueError, ValidationError) as exc:
        raise ScenarioError(f"scene {name!r}: {exc}") from None


def load_scenario(path: Path) -> Scenario:
    path = Path(path).resolve()
    root = path.parent
    data = _read_yaml(path, "scenario")
    _reject_unknown(data, SCENARIO_KEYS, f"scenario {path}")
    site_name = data.get("site")
    if not site_name:
        raise ScenarioError("missing key 'site'")
    site = load_site(root / "sites" / f"{site_name}.yaml")
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, dict) or not raw_scenes:
        raise ScenarioError("missing key 'scenes' (expected a mapping of scenes)")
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
    try:
        return Scenario(
            name=path.stem,
            path=path,
            root=root,
            title=data.get("title"),
            site=site,
            viewport=_parse_viewport(data["viewport"]) if "viewport" in data else DEFAULT_VIEWPORT,
            intro=data.get("intro"),
            outro=data.get("outro"),
            scenes=scenes,
            blur=data.get("blur") or [],
        )
    except ValidationError as exc:
        raise ScenarioError(f"scenario {path.name}: {_fmt_validation(exc)}") from None

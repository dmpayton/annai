"""Scenario and site models, and the YAML loader."""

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
        return {"css": data} if isinstance(data, str) else data

    @field_validator("nth")
    @classmethod
    def _check_nth(cls, value: int | str | None) -> int | str | None:
        if isinstance(value, str) and not _NTH_PERCENT.match(value):
            raise ValueError(f"nth must be an index or 'NN%', got {value!r}")
        return value


class Step(BaseModel):
    verb: str
    arg: Any = None
    caption: str | None = None
    hold: float | None = None

    @classmethod
    def from_raw(cls, raw: Any) -> "Step":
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
        return cls(verb=verb, arg=raw[verb], caption=caption, hold=hold)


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


def load_site(path: Path) -> Site:
    data = _read_yaml(path, "site file")
    base = path.parent
    auth = data.get("auth") or {}
    browser = data.get("browser") or {}
    style = data.get("style") or {}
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
    return int(match.group(1)), int(match.group(2))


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
    steps = []
    for index, raw_step in enumerate(raw.get("steps") or [], start=1):
        try:
            steps.append(Step.from_raw(raw_step))
        except ValueError as exc:
            raise ScenarioError(f"scene {name!r}, step {index}: {exc}") from None
    try:
        hold = raw.get("hold")
        return Scene(
            start=raw.get("start"),
            setup=_resolve(raw.get("setup"), root),
            steps=steps,
            still=_resolve(raw.get("still"), root),
            caption=raw.get("caption"),
            hold=None if hold is None else parse_duration(hold),
        )
    except (ValueError, ValidationError) as exc:
        raise ScenarioError(f"scene {name!r}: {exc}") from None


def load_scenario(path: Path) -> Scenario:
    path = Path(path).resolve()
    root = path.parent
    data = _read_yaml(path, "scenario")
    site_name = data.get("site")
    if not site_name:
        raise ScenarioError("missing key 'site'")
    site = load_site(root / "sites" / f"{site_name}.yaml")
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, dict) or not raw_scenes:
        raise ScenarioError("missing key 'scenes' (expected a mapping of scenes)")
    scenes = {}
    for name, raw in raw_scenes.items():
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

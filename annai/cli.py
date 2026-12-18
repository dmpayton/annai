"""The ``annai`` command line."""

import sys
import time
import warnings
from importlib import metadata
from pathlib import Path
from typing import Annotated, Optional

import typer

from annai import voices as voice_lookup
from annai.builder import BuildError, build, parse_size
from annai.cache import MigrationError, migrate, output_paths, recorded, status
from annai.languages import canonical_tag, tag_slug
from annai.models import Scenario, ScenarioError, load_scenario, scenario_languages
from annai.recorder import RecordError, record_scene
from annai.settings import effective_settings

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Record scripted browser scenes and build them into an mp4.")

ScenarioArg = Annotated[Path, typer.Argument(help="Path to the scenario YAML file.")]


def _version(value: bool) -> None:
    if value:
        typer.echo(f"annai {metadata.version('annai')}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[Optional[bool], typer.Option(
        "--version", callback=_version, is_eager=True, help="Show the version and exit.")] = None,
) -> None:
    pass


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code)


LangOpt = Annotated[Optional[list[str]], typer.Option(
    "--lang", help="Language tag to run (repeatable; default: every language the scenario lists).")]


def _languages(path: Path, wanted: Optional[list[str]]) -> list[Optional[str]]:
    """The languages to run, in the scenario's listed order; ``[None]`` without ``languages:``."""
    try:
        listed = scenario_languages(path)
    except ScenarioError as exc:
        raise _fail(str(exc), 2) from None
    if not listed:
        if wanted:
            raise _fail("--lang needs a top-level languages: list in the scenario", 2)
        return [None]
    if not wanted:
        return list(listed)
    chosen: set[str] = set()
    for value in wanted:
        try:
            tag = canonical_tag(value)
        except ValueError:
            tag = None
        if tag not in listed:
            names = ", ".join(tag_slug(t) for t in listed)
            raise _fail(f"--lang {value}: not one of the scenario's languages ({names})", 2)
        chosen.add(tag)
    return [t for t in listed if t in chosen]


def _name_language(message: str, path: Path, lang: Optional[str]) -> str:
    """Say which language a load error is about. Plain scenarios and per-language-set errors
    (``scenario <name>: ...``, about the set, not one language) keep their text; a message that
    starts ``scenario <full path>:`` gets the tag after the path; anything else gets a prefix.
    Either name may carry `` (with bases)`` (the scenario extends base files)."""
    def starts(label: str) -> str | None:
        for head in (label, f"{label} (with bases)"):
            if message.startswith(f"{head}:"):
                return head
        return None

    if lang is None or starts(f"scenario {path.name}"):
        return message
    slug = tag_slug(lang)
    full = starts(f"scenario {path.resolve()}")
    if full:
        return f"{full} ({slug}){message[len(full):]}"
    return f"scenario {path.name} ({slug}): {message}"


def _load(path: Path, fetch_voices: bool = False, lang: Optional[str] = None) -> Scenario:
    try:
        if lang is None:
            return load_scenario(path, fetch_voices=fetch_voices)
        return load_scenario(path, fetch_voices=fetch_voices, lang=lang)
    except voice_lookup.VoiceDownloadError as exc:  # the network, not the scenario: exit 1
        raise _fail(str(exc), 1) from None
    except ScenarioError as exc:
        # with languages, every load error names its language, in this one place
        raise _fail(_name_language(str(exc), path, lang), 2) from None


def _load_all(path: Path, wanted: Optional[list[str]],
              fetch_voices: bool = False) -> list[Scenario]:
    """Every selected language, loaded before any work starts."""
    return [_load(path, fetch_voices, lang) for lang in _languages(path, wanted)]


def _slug(sc: Scenario) -> Optional[str]:
    return tag_slug(sc.lang) if sc.lang else None


@app.command()
def record(
    scenario: ScenarioArg,
    scenes: Annotated[Optional[list[str]], typer.Argument(
        help="Scenes to record (default: all, including _intro/_outro).")] = None,
    lang: LangOpt = None,
) -> None:
    """Record all scenes, or only the named ones."""
    scs = _load_all(scenario, lang)
    if scenes:
        for sc in scs:
            valid = sc.ordered_scene_names()
            unknown = [n for n in scenes if n not in valid]
            if unknown:
                where = f" in {_slug(sc)}" if sc.lang else ""
                raise _fail(f"unknown scene(s){where}: {', '.join(unknown)}. "
                            f"Valid scenes: {', '.join(valid)}", 2)
    for index, sc in enumerate(scs):
        pad = "  " if sc.lang else ""
        if sc.lang:
            if index:
                typer.echo("")
            typer.echo(_slug(sc))
        try:
            migrate(sc)
        except MigrationError as exc:
            raise _fail(str(exc), 1) from None
        failed = False
        for name in scenes or sc.ordered_scene_names():
            if not recorded(sc, name):
                typer.echo(f"{pad}- {name} (rendered at build)")
                continue
            started = time.monotonic()
            try:
                record_scene(sc, name)
            except (RecordError, ScenarioError) as exc:
                failed = True
                typer.echo(f"{pad}✗ {name} {exc}", err=True)
            except Exception as exc:
                failed = True
                typer.echo(f"{pad}✗ {name} {type(exc).__name__}: {exc}", err=True)
            else:
                typer.echo(f"{pad}✓ {name} {time.monotonic() - started:.1f}s")
        if failed:
            raise typer.Exit(1)


HINTS = {
    "missing": "run annai record",
    "stale": "re-record",
    "rebuild": "run annai build (no re-record needed)",
    "ok": "",
}


@app.command(name="status")
def status_cmd(scenario: ScenarioArg, lang: LangOpt = None) -> None:
    """Show ok / rebuild / stale / missing for each scene."""
    for index, sc in enumerate(_load_all(scenario, lang)):
        pad = "  " if sc.lang else ""
        if sc.lang:
            if index:
                typer.echo("")
            typer.echo(_slug(sc))
        tts = effective_settings(sc).audio.tts
        if isinstance(tts, voice_lookup.TtsPreset) and tts.missing:  # status never downloads
            typer.echo(f"{pad}missing voice {tts.spec} (downloads on build)")
        try:
            states = status(sc)
        except MigrationError as exc:
            raise _fail(str(exc), 1) from None
        width = max(len(n) for n in states)
        state_width = max(len(s) for s in states.values())
        for name, state in states.items():
            typer.echo(f"{pad}{name:<{width}}  {state:<{state_width}}  {HINTS[state]}".rstrip())


@app.command(name="build")
def build_cmd(
    scenario: ScenarioArg,
    strict: Annotated[bool, typer.Option("--strict", help="Fail on stale scenes.")] = False,
    max_size: Annotated[Optional[str], typer.Option(
        "--max-size", help="Target file size, e.g. 10M, 500K.")] = None,
    lang: LangOpt = None,
) -> None:
    """Concatenate recorded clips into out/<scenario>.mp4."""
    try:
        size = parse_size(max_size) if max_size is not None else None
    except ValueError as exc:
        raise _fail(str(exc), 2) from None
    # a voice not installed yet is downloaded now, for every language before any build
    for sc in _load_all(scenario, lang, fetch_voices=True):
        prefix = f"{_slug(sc)}: " if sc.lang else ""
        try:
            with warnings.catch_warnings(record=True) as caught:
                # Only user-facing warnings (annai's stale notice, MoviePy's frame-read notices);
                # library DeprecationWarning/ResourceWarning noise stays hidden. So annai's own
                # warnings must be UserWarning (warnings.warn's default) or a subclass of it:
                # any other category is silently dropped here.
                warnings.simplefilter("ignore")
                warnings.simplefilter("always", UserWarning)
                try:
                    out = build(sc, strict=strict, max_size=size)
                finally:
                    for w in caught:
                        if issubclass(w.category, UserWarning):
                            typer.echo(f"warning: {prefix}{w.message}", err=True)
        except BuildError as exc:
            raise _fail(f"{prefix}{exc}", 1) from None
        typer.echo(str(out))
        for fmt, path in output_paths(sc, effective_settings(sc).output.formats).items():
            if fmt != "mp4":
                typer.echo(str(path))


@app.command(name="voices")
def voices_cmd(
    names: Annotated[Optional[list[str]], typer.Argument(
        help="Voices to show, or to download with --get: e.g. en_US-amy-medium, "
             "piper:en_US-amy-medium or hub:<slug>.")] = None,
    get: Annotated[bool, typer.Option(
        "--get", help="Download the named voices: piper voices from Hugging Face "
                      "(rhasspy/piper-voices), hub:<slug> voices via piperhub.org, "
                      "and the model files of kokoro or kokoro-torch. "
                      "ANNAI_OFFLINE=1 refuses.")] = False,
) -> None:
    """List the installed TTS engines and voices, show the named voices, or download them
    with --get."""
    if not get:
        if not names:
            voice_lookup.report(typer.echo)
            return
        for index, name in enumerate(names):
            if index:
                typer.echo("")
            try:
                voice_lookup.details(name, typer.echo)
            except ValueError as exc:
                raise _fail(str(exc), 2) from None
            except voice_lookup.VoiceError as exc:
                raise _fail(str(exc), 1) from None
        return
    if not names:
        raise _fail("--get needs at least one voice name, e.g. en_US-amy-medium", 2)
    try:
        voice_lookup.get(names, voice_lookup.download_dir(), voice_lookup.Progress(sys.stdout))
    except voice_lookup.VoiceError as exc:
        raise _fail(str(exc), 1) from None

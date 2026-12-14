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
from annai.cache import output_paths, recorded, status
from annai.models import Scenario, ScenarioError, load_scenario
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


def _load(path: Path, fetch_voices: bool = False) -> Scenario:
    try:
        return load_scenario(path, fetch_voices=fetch_voices)
    except voice_lookup.VoiceDownloadError as exc:  # the network, not the scenario: exit 1
        raise _fail(str(exc), 1) from None
    except ScenarioError as exc:
        raise _fail(str(exc), 2) from None


@app.command()
def record(
    scenario: ScenarioArg,
    scenes: Annotated[Optional[list[str]], typer.Argument(
        help="Scenes to record (default: all, including _intro/_outro).")] = None,
) -> None:
    """Record all scenes, or only the named ones."""
    sc = _load(scenario)
    valid = sc.ordered_scene_names()
    wanted = scenes or valid
    unknown = [n for n in wanted if n not in valid]
    if unknown:
        raise _fail(
            f"unknown scene(s): {', '.join(unknown)}. Valid scenes: {', '.join(valid)}", 2)
    failed = False
    for name in wanted:
        if not recorded(sc, name):
            typer.echo(f"- {name} (rendered at build)")
            continue
        started = time.monotonic()
        try:
            record_scene(sc, name)
        except (RecordError, ScenarioError) as exc:
            failed = True
            typer.echo(f"✗ {name} {exc}", err=True)
        except Exception as exc:
            failed = True
            typer.echo(f"✗ {name} {type(exc).__name__}: {exc}", err=True)
        else:
            typer.echo(f"✓ {name} {time.monotonic() - started:.1f}s")
    if failed:
        raise typer.Exit(1)


HINTS = {
    "missing": "run annai record",
    "stale": "re-record",
    "rebuild": "run annai build (no re-record needed)",
    "ok": "",
}


@app.command(name="status")
def status_cmd(scenario: ScenarioArg) -> None:
    """Show ok / rebuild / stale / missing for each scene."""
    sc = _load(scenario)
    tts = effective_settings(sc).audio.tts
    if isinstance(tts, voice_lookup.TtsPreset) and tts.missing:  # status never downloads
        typer.echo(f"missing voice {tts.spec} (downloads on build)")
    states = status(sc)
    width = max(len(n) for n in states)
    state_width = max(len(s) for s in states.values())
    for name, state in states.items():
        typer.echo(f"{name:<{width}}  {state:<{state_width}}  {HINTS[state]}".rstrip())


@app.command(name="build")
def build_cmd(
    scenario: ScenarioArg,
    strict: Annotated[bool, typer.Option("--strict", help="Fail on stale scenes.")] = False,
    max_size: Annotated[Optional[str], typer.Option(
        "--max-size", help="Target file size, e.g. 10M, 500K.")] = None,
) -> None:
    """Concatenate recorded clips into out/<scenario>.mp4."""
    try:
        size = parse_size(max_size) if max_size is not None else None
    except ValueError as exc:
        raise _fail(str(exc), 2) from None
    sc = _load(scenario, fetch_voices=True)  # a voice not installed yet is downloaded now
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
                        typer.echo(f"warning: {w.message}", err=True)
    except BuildError as exc:
        raise _fail(str(exc), 1) from None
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
                      "(rhasspy/piper-voices), hub:<slug> voices via piperhub.org. "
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

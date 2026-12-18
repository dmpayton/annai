# CLI reference

```
annai record SCENARIO [SCENE ...] [--lang TAG]
annai status SCENARIO [--lang TAG]
annai build  SCENARIO [--strict] [--max-size SIZE] [--lang TAG]
annai voices [NAME ...] [--get]
annai --version
annai --help
```

`SCENARIO` is the path to a scenario YAML file. Relative paths inside it, and
the `.build/` and `out/` folders, are relative to the scenario file's folder,
not the working directory. Every command loads and checks the whole scenario
and its base files first; see [Load errors](#load-errors).

## `annai record`

Record all scenes, or only the ones named.

```sh
annai record tour.yaml               # every scene, in build order
annai record tour.yaml add_task      # just one
annai record tour.yaml home email    # several, in the order given
```

- Names are checked before anything is recorded. An unknown name prints
  `unknown scene(s): x. Valid scenes: ...` and exits 2. `_intro` and `_outro`
  are valid names when the scenario defines them.
- Named scenes are recorded in the order given (a name given twice is recorded
  twice). With no names, every scene is recorded in build order.
- Each steps scene runs in a fresh headless Chromium. Output per scene:
    - `✓ <scene> <seconds>s` on stdout when it succeeds;
    - `✗ <scene> <reason>` on stderr when it fails, where the reason starts
      with the step or phase: `step 3: ...`, `setup: ...`, `start: ...`;
    - `- <scene> (rendered at build)` on stdout for cards, stills, email and
      SMS scenes, which are not recorded (no browser is started for them).
- A failure does not stop the run: the other scenes are still recorded. The
  failed scene keeps its previous clip and gets a `<scene>.fail.png`.

| Exit code | When |
| --- | --- |
| 0 | every recorded scene succeeded |
| 1 | at least one scene failed |
| 2 | the scenario or a base file is invalid, a scene name is unknown, or `--lang` is wrong |

## `annai status`

Show the state of each scene, in build order.

```
_intro    ok
overview  rebuild  run annai build (no re-record needed)
add_task  stale    re-record
board     missing  run annai record
```

| State | Hint |
| --- | --- |
| `ok` | (none) |
| `rebuild` | `run annai build (no re-record needed)` |
| `stale` | `re-record` |
| `missing` | `run annai record` |

See [Status and caching](../guides/status-and-caching.md) for what each state
means. Exits 0, 2 if the scenario or a base file is invalid, or 1 if the one-time move of a pre-`.build/` project fails (`cannot move ...; move it by hand`).

On a project laid out the old way (`clips/<scenario>/`, `out/<scenario>.json`), `status`, `record` and `build` first move those files into `.build/` once, and print one line on stderr when they do. `screenshot` PNGs move too, to `.build/<scenario>/[<lang>/]clips/`.

If the scenario speaks its captions with a voice that is not installed yet,
`status` prints `missing voice piper:NAME (downloads on build)` above the
scenes and never downloads it.

## `annai build`

Render cards, stills, email and SMS screens, frames and captions, composite the overlay onto each clip, and
encode `out/<scenario>.mp4` (and `.webm` and `.gif` when `output.formats` lists
them). Prints the path of the mp4 on stdout, then the other files.

| Option | Meaning |
| --- | --- |
| `--strict` | Fail if any scene is `stale`, instead of warning and building from the old clip. |
| `--max-size SIZE` | Target file size: bytes, or a number with `K`, `M` or `G` (1024-based, case-insensitive), such as `500K`, `1.5M`, `1G`. Picks a bitrate from the total duration; the file lands close to it, not necessarily under. |

- Any `missing` scene fails the build.
- A `stale` scene prints `warning: stale scenes: <names>` to stderr and is
  built from its old clip, unless `--strict` is given.
- A clip recorded at a different `viewport` always fails the build.
- Chromium starts only if a caption, card, still, email or SMS screen or frame
  needs rendering (it is not in the render cache); otherwise the build only composites and
  encodes.
- Warnings from the build are printed as `warning: <message>` on stderr.
- A failed build leaves the previous mp4 and manifest untouched and writes no
  partial file.

| Exit code | When |
| --- | --- |
| 0 | the mp4 was written |
| 1 | the build failed (a missing scene, a stale scene with `--strict`, a render or encode error) |
| 2 | `--max-size` is invalid (checked first), or the scenario or a base file is invalid, or `--lang` is wrong |

An invalid size prints
`invalid size '<value>': use e.g. 10M, 500K, 1G or bytes`.

## `--lang`

`record`, `status` and `build` take `--lang TAG` (repeatable) to run only some
of the languages a scenario lists in `languages:`. Without it every listed
language runs. A tag the scenario does not list is a usage error that names
the valid ones, and `--lang` on a scenario without `languages:` exits 2. With
languages, `record` and `status` print one block per language, and a failure in
one language stops the command with exit 1 while the languages already finished
keep their outputs. See [Languages](../guides/languages.md).

## `annai voices`

```sh
annai voices                            # engines and voices annai can find
annai voices en_US-amy-medium           # one installed voice, with its speakers
annai voices --get en_US-amy-medium     # download a piper voice
annai voices --get hub:glados-english-us-high-quality
annai voices --get kokoro               # the Kokoro model files (or kokoro-torch)
```

Lists the text-to-speech engines (`piper`, `espeak-ng`, `kokoro`, `kokoro-torch`) that are installed, the
piper voices annai finds (by search directory), the PiperHub voices with their
licences, and where downloads go. With names it shows those voices; with
`--get` it downloads them (a name is `NAME`, `piper:NAME`, `hub:SLUG`, `kokoro` or `kokoro-torch`).
`voices --get` and a `build` that needs a missing voice are the only commands
that use the network; `ANNAI_OFFLINE=1` turns that off. A download that fails, an unknown name or a voice that is not
installed exits 1; `--get` with no name, or a name that is not `NAME`,
`piper:NAME` or `hub:SLUG` (without `--get`), exits 2. See
[Text to speech](../guides/audio-and-voice.md#text-to-speech).

## `annai --version`

Prints `annai <version>` and exits 0. `annai` with no arguments prints the help
and exits 2.

## Environment

| Variable | Meaning |
| --- | --- |
| `ANNAI_CHROMIUM` | Path to a Chromium or Chrome executable to use instead of Playwright's. The `browser.executable` setting takes precedence. Ignored if empty. |
| `ANNAI_VOICES` | Directories searched for piper voices (separated by `:`, `;` on Windows); the first one is where downloads go. |
| `ANNAI_OFFLINE` | Set to `1` so annai never downloads a voice: a missing voice is a load error. |
| `ANNAI_LANG` | Set by annai while a hook runs: the language being recorded, such as `es-US`. |

## Load errors

Before doing anything, every command loads the scenario and its base files (`extends:`),
merged.
The first problem found is printed on stderr as one message, and annai exits 2
before opening a browser. Messages name where the problem is:

```
scene 'add_task', step 3: unknown verb 'clik'
scene 'email': key 'still': file not found: /path/to/emails/remind.html
intro: key 'accent': invalid colour '#zzz'
base file /path/to/base.yaml: unknown key 'blurr'
viewport: width and height must be positive even numbers (H.264 yuv420p), got 1281x720
```

Unknown keys are errors everywhere: in the scenario, its scenes, steps,
cards and style, and in the base files. Invalid values are errors too: a bad
colour or font, a `nth` that is neither an integer nor `"NN%"`, or a still,
logo, background image, `html:` card or card template that does not exist.
The full list of messages is in the
[scenario format reference](scenario-format.md#10-errors-and-exit-codes).

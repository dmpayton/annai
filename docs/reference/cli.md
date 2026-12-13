# CLI reference

```
annai record SCENARIO [SCENE ...]
annai status SCENARIO
annai build  SCENARIO [--strict] [--max-size SIZE]
annai --version
annai --help
```

`SCENARIO` is the path to a scenario YAML file. Relative paths inside it, and
the `clips/` and `out/` folders, are relative to the scenario file's folder,
not the working directory. Every command loads and checks the whole scenario
and its site file first; see [Load errors](#load-errors).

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
    - `- <scene> (rendered at build)` on stdout for cards and stills, which
      are not recorded (no browser is started for them).
- A failure does not stop the run: the other scenes are still recorded. The
  failed scene keeps its previous clip and gets a `<scene>.fail.png`.

| Exit code | When |
| --- | --- |
| 0 | every recorded scene succeeded |
| 1 | at least one scene failed |
| 2 | the scenario or site file is invalid, or a scene name is unknown |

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
means. Exits 0, or 2 if the scenario or site file is invalid.

## `annai build`

Render cards, stills and captions, composite the overlay onto each clip, and
encode `out/<scenario>.mp4`. Prints the path of the mp4 on stdout.

| Option | Meaning |
| --- | --- |
| `--strict` | Fail if any scene is `stale`, instead of warning and building from the old clip. |
| `--max-size SIZE` | Target file size: bytes, or a number with `K`, `M` or `G` (1024-based, case-insensitive), such as `500K`, `1.5M`, `1G`. Picks a bitrate from the total duration; the file lands close to it, not necessarily under. |

- Any `missing` scene fails the build.
- A `stale` scene prints `warning: stale scenes: <names>` to stderr and is
  built from its old clip, unless `--strict` is given.
- A clip recorded at a different `viewport` always fails the build.
- Chromium starts only if a caption, card or HTML/SVG still needs rendering
  (it is not in the render cache); otherwise the build only composites and
  encodes.
- Warnings from the build are printed as `warning: <message>` on stderr.
- A failed build leaves the previous mp4 and manifest untouched and writes no
  partial file.

| Exit code | When |
| --- | --- |
| 0 | the mp4 was written |
| 1 | the build failed (a missing scene, a stale scene with `--strict`, a render or encode error) |
| 2 | `--max-size` is invalid (checked first), or the scenario or site file is invalid |

An invalid size prints
`invalid size '<value>': use e.g. 10M, 500K, 1G or bytes`.

## `annai --version`

Prints `annai <version>` and exits 0. `annai` with no arguments prints the help
and exits 2.

## Environment

| Variable | Meaning |
| --- | --- |
| `ANNAI_CHROMIUM` | Path to a Chromium or Chrome executable to use instead of Playwright's. The site setting `browser.executable` takes precedence. Ignored if empty. |

## Load errors

Before doing anything, every command loads the scenario and its site file.
The first problem found is printed on stderr as one message, and annai exits 2
before opening a browser. Messages name where the problem is:

```
scene 'add_task', step 3: unknown verb 'clik'
scene 'email': key 'still': file not found: /path/to/emails/remind.html
intro: key 'accent': invalid colour '#zzz'
site file /path/to/sites/demo.yaml: unknown key 'blurr'
viewport: width and height must be positive even numbers (H.264 yuv420p), got 1281x720
```

Unknown keys are errors everywhere: in the scenario, its scenes, steps,
cards and style, and in the site file. Invalid values are errors too: a bad
colour or font, a `nth` that is neither an integer nor `"NN%"`, or a still,
logo, background image, `html:` card or card template that does not exist.
The full list of messages is in the
[scenario format reference](scenario-format.md#10-errors-and-exit-codes).

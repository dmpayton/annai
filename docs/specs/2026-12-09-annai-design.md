# annai — design

*annai (案内): guidance, showing someone around.*

## Why

Tutorial and demo videos for web apps (Root Access, SJVAir) go stale every time
the UI changes. Re-recording by hand is slow, so the videos stop getting made.
The keyholders demo (Dec 2026) proved the alternative: a script drives a real
browser, captions live in the page, and a re-run produces a fresh video. annai
turns that one-off script into a reusable tool.

## Goals

- A scenario file (YAML) describes a video as scenes of steps; no code needed
  for common actions.
- Record scenes individually or all at once; build the final video from the
  recorded clips without opening a browser.
- Know which clips are missing or stale after a scenario edit.
- One tool serves several sites via a per-site settings file.
- Output an mp4 small enough for Discord (target ≤ 10 MB) and fine for YouTube.

## Non-goals (v1)

- Voiceover, background music, picture-in-picture, clip reuse across videos.
  (Voiceover via piper-tts is the likely v2; MoviePy only if music/PiP arrive.)
- A GUI or recorder that captures a human's clicks.
- Hosting or uploading videos.

## Anti-goals

- A per-frame Python pipeline. Frames never pass through Python: the browser
  records itself, ffmpeg joins clips.
- Scenes that silently depend on an earlier scene's side effects.

## Approaches considered

1. **Python Playwright + ffmpeg, one clip per scene (chosen).** Captions, cards,
   highlights, and fades are HTML/CSS injected in the page, so they use real
   fonts and need no subtitle timing. Clips join with ffmpeg concat.
2. **Playwright + MoviePy for assembly.** Readable compositing, but every frame
   goes through Python (minutes per render), and the main thing it adds
   (subtitles) is easier in the page. Deferred until music/PiP are wanted.
3. **Hosted demo tools (Arcade, Supademo, Scribe).** Fast, but not re-runnable
   when the UI changes and not ours. Rejected.

Language: Python (owner's choice; matches the Django sites).

## Design

### Commands

```
annai record <scenario.yaml> [scene ...]   # all scenes, or only those named
annai status <scenario.yaml>               # per scene: ok / missing / stale
annai build  <scenario.yaml>               # clips -> out/<scenario>.mp4
```

Packaged with uv; CLI via typer. Run as `uvx annai ...` or installed.

### Scenario file

```yaml
title: Keyholder schedules
site: rootaccess              # loads sites/rootaccess.yaml
viewport: 1920x1080

intro: { card: "Keyholder schedules", subtitle: "Root Access Hackerspace" }
outro: { card: "Questions? Ask in #keyholders" }

scenes:
  overview:
    start: /account/keyholders/
    steps:
      - caption: "The overview shows this week's coverage at a glance."
        hold: 3s
      - scroll: 470
      - hover: { css: ".coverage-grid td.has-tip", nth: [15%, 40%, 62%] }
        hold: 2s
      - highlight: ".coverage-grid .is-mine"
        caption: "Your shifts get a blue outline."

  calendar:
    start: /account/keyholders/calendar/
    setup: ./steps/reset_shifts.py
    steps:
      - click: { role: button, name: "Add shift" }
      - fill: { css: "#id_date", value: "2026-12-13" }
      - drag: { from: ".fc-timegrid-slot-lane[data-time='14:00:00']",
                to:   ".fc-timegrid-slot-lane[data-time='16:00:00']",
                within: ".fc-timegrid-col[data-date='2026-12-16']" }
        caption: "Or drag across the calendar to pick the times."
      - run: ./steps/open_my_shift.py

  emails:
    still: emails/shifts.png
    caption: "Every Sunday at 6pm you get your next two weeks."
    hold: 4s
```

Step verbs (v1): `go`, `click`, `hover`, `fill`, `select`, `drag`, `scroll`,
`highlight`, `caption`, `hold`, `wait_for`, `screenshot`, `run`.
Any step may carry `caption:` (shown when the step starts, stays until replaced
or cleared with `caption: ""`) and `hold:` (pause after the step).

Locators: `{ text: ... }`, `{ role: ..., name: ... }`, `{ css: ... }`, or a bare
string (CSS). Optional `nth` (index or percentage of matches).

`run:` loads a Python file and calls `step(page, ctx)`; `ctx` exposes the same
helpers the verbs use (move, click, caption, hold, base_url). It is the escape
hatch for anything the verbs can't express.

The file is validated with pydantic; errors name the scene, step index, and key.

### Scenes

- One scene = one clip = one fresh browser context.
- Each scene must run on its own: it declares `start:` and optional `setup:`
  (a Python file, `def setup(ctx)`, run before recording starts and not filmed).
- `still:` scenes show an image (or local HTML file) full-screen in the browser
  and are recorded like any other scene, so build treats every scene the same.
- `intro`/`outro` cards are HTML pages rendered from a template and recorded as
  scenes named `_intro` / `_outro`.

### In-page overlay

Injected via `add_init_script` on every page:
- fake cursor that follows mouse moves (Playwright's real cursor isn't recorded);
- caption bar (text persists across navigations within a scene via
  sessionStorage);
- highlight ring around an element;
- fade-in at scene start and fade-out at scene end (so concat needs no
  transitions);
- `blur:` selectors from site or scenario settings, for private data such as
  calendar feed URLs.

Mouse moves are animated in steps so the cursor glides; clicks pause briefly
before firing. Defaults are tunable in site settings.

### Site settings (`sites/<name>.yaml`)

```yaml
base_url: http://localhost:8003
auth:
  hook: ./auth.py          # def cookies(ctx) -> list[dict]; e.g. mint a Django session
browser:
  executable: ~/.cache/ms-playwright/chromium-1228/chrome-linux64/chrome   # optional
style:
  caption_font: Inter
  accent: "#871d75"
  logo: ./logo.svg
blur: ['input[readonly][value*="/calendar/"]']
```

Auth is a hook, not built-in: each site knows how to make a session. For a
Django site the hook can create a session for a test user directly.

### Recording, caching, status

- `record` writes `clips/<scenario>/<scene>.webm` plus a sidecar
  `<scene>.json` with the scene's fingerprint (hash of the scene definition,
  site settings it uses, and any `setup`/`run` files it references) and the
  recording time.
- `status` recomputes fingerprints: `ok`, `missing`, or `stale`.
- A failed scene leaves no clip (record to a temp file, move on success) and
  saves a failure screenshot to `clips/<scenario>/<scene>.fail.png`.

### Build

- Fails if any scene is missing; warns (or fails with `--strict`) if stale.
- Order: `_intro`, scenes in file order, `_outro`.
- ffmpeg concat of the webm clips → H.264 mp4 at the scenario's viewport.
  One encode pass; `--max-size 10M` picks a bitrate from total duration.
- Output: `out/<scenario>.mp4`.

### Repo layout

```
annai/                 the package (cli, scenario models, recorder, overlay, builder)
annai/overlay/         overlay JS + CSS, card template
examples/keyholders/   the keyholders demo ported to a scenario (first test case)
tests/                 scenario parsing/validation, fingerprinting, status, build command assembly
```

Tests cover the Python rules (parsing, validation errors, fingerprints, status,
ffmpeg argument building). Recording itself is checked by running the example.

## Left to the builder

- Exact overlay styling within the site `style` settings.
- Internal module structure.
- How percentages in `nth` round.

## First milestone

Port the keyholders v5 script (`run5.js` + `lib.js`) to
`examples/keyholders/`, record it, build it, and compare against v5.

# annai

Record scripted browser scenes from a YAML scenario with Playwright, then build
them into one H.264 mp4 with ffmpeg. Scenes are cached, so you can re-record
just the one you changed.

Annai is site-agnostic: everything specific to your app lives in a site settings
file and optional Python hooks.

## Install

```sh
uv tool install .          # or run without installing: uvx --from . annai ...
playwright install chromium
```

Instead of `playwright install chromium` you can point annai at an existing
Chromium with the `ANNAI_CHROMIUM` environment variable or the site setting
`browser.executable` (the site setting wins if both are set). `ffmpeg` and `ffprobe` must be on `PATH`.

## Quick start

```
project/
  tour.yaml
  sites/demo.yaml
```

```yaml
# sites/demo.yaml
base_url: http://localhost:8000
```

```yaml
# tour.yaml
title: Tour
site: demo
scenes:
  home:
    start: /
    steps:
      - caption: "This is the home page."
        hold: 3s
      - click: { role: button, name: "Get started" }
```

```sh
annai record tour.yaml     # clips/tour/home.webm
annai build tour.yaml      # out/tour.mp4
```

## Commands

```
annai record SCENARIO [SCENE ...]   record all scenes, or only those named
annai status SCENARIO               per scene: ok / missing / stale
annai build  SCENARIO [--strict] [--max-size 10M]
annai --version
```

- `record`: scene names are checked first; an unknown name exits 2 and lists
  the valid ones. `_intro` and `_outro` are valid names. Prints `✓ name 12.3s`
  or `✗ name <reason>` per scene, keeps going after a failure, and exits 1 if
  any scene failed.
- `status`: one line per scene.
- `build`: prints the output path. Missing scenes fail the build; stale scenes
  print `warning: ...` to stderr (or fail with `--strict`). `--max-size`
  (`500K`, `10M`, `1G`, or bytes) picks a video bitrate from the total duration.
- A bad scenario or site file exits 2 with a message naming the scene, step and
  key. Build errors exit 1.

Relative paths in a scenario resolve against the scenario file's directory, so
you can run annai from anywhere. `clips/` and `out/` are created next to it.

## Scenario file

```yaml
title: Getting started
site: demo                    # loads sites/demo.yaml next to this file
viewport: 1920x1080           # default
blur: [".api-key"]            # CSS selectors blurred in every scene (optional)

intro: { card: "Getting started", subtitle: "A two-minute tour" }
outro: { card: "Questions?" }

scenes:                       # order here is the build order
  overview:
    start: /
    steps:
      - caption: "The list shows everything due this week."
        hold: 3s
      - scroll: 470
      - hover: { css: ".task-list li", nth: "40%" }
      - highlight: ".task-list li.is-overdue"
        caption: "Overdue tasks get a red outline."

  add_task:
    start: /tasks/
    setup: ./steps/reset_tasks.py
    steps:
      - click: { role: button, name: "Add task" }
      - fill: { css: "#title", value: "Water the plants" }
      - drag: { from: ".card", to: ".col-done" }
      - run: ./steps/open_first_task.py

  email:
    still: emails/reminder.html     # an image or local HTML file
    caption: "You also get an email."
    hold: 4s
```

Each scene is one clip recorded in a fresh browser context, so it must stand on
its own. A scene has either `steps` or `still`, never both. `start:` is the
first page loaded (relative to `base_url`); `setup:` runs before recording and
is not filmed. `intro`/`outro` cards are recorded as scenes `_intro` and
`_outro`; the build order is `_intro`, your scenes, `_outro`.

Durations (`hold`) accept seconds as a number or strings like `3s`, `500ms`.

### Step verbs

| Verb | Value |
| --- | --- |
| `go` | path or URL to navigate to |
| `click`, `hover`, `highlight`, `wait_for` | a locator |
| `fill`, `select` | a locator plus `value:` |
| `drag` | `{from: loc, to: loc, within: loc}`; `within` is optional and fixes the horizontal axis to that element's centre |
| `scroll` | pixels from the top of the page |
| `caption` | text shown in the caption bar |
| `hold` | seconds to pause |
| `screenshot` | a name; saves a PNG next to the clips |
| `run` | path to a Python file defining `step(page, ctx)` |

Any step may also carry `caption:` (shown when the step starts, kept until
replaced; `caption: ""` clears it) and `hold:` (a pause after the step). A step
with only `caption:` or only `hold:` is valid.

### Locators

`{text: ...}`, `{role: ..., name: ...}`, `{css: ...}`, or a bare string (CSS).
Add `nth:` to pick among several matches: an integer index, or a percentage
string like `"40%"` (floor of that fraction of the matches).

## Site settings

`sites/<name>.yaml`, next to the scenario. Paths in it resolve against the site
file.

```yaml
base_url: http://localhost:8000
auth:
  hook: ./auth.py            # optional
browser:
  executable: /path/to/chrome   # optional (takes precedence over ANNAI_CHROMIUM)
style:
  caption_font: Inter
  accent: "#3b5bdb"
  logo: ./logo.svg
blur: [".api-key"]           # selectors blurred in every scene
```

`blur:` may be set on the site, the scenario, or both.

## Hooks

Hooks are Python files loaded by path.

| Where | File defines | Runs |
| --- | --- | --- |
| scene `setup:` | `def setup(ctx)` | before recording, not filmed |
| step `run:` | `def step(page, ctx)` | during recording, as a step |
| site `auth.hook` | `def cookies(ctx) -> list[dict]` | before each scene; the returned Playwright cookie dicts are added to the context. No hook, no cookies |

`ctx` gives hooks the same helpers the verbs use:

- attributes: `ctx.page`, `ctx.scenario`, `ctx.scene`, `ctx.base_url`
- `ctx.url(path)` absolute URL for a path
- `ctx.go(path)`, `ctx.click(loc)`, `ctx.move(loc)` (glide the cursor to an element and return it)
- `ctx.drag(src, dst, within)`, `ctx.highlight(loc)`, `ctx.scroll(px)`
- `ctx.caption(text)`, `ctx.hold(seconds)`
- `ctx.resolve(loc)` returns a Playwright locator. Every `loc` argument above (`click`, `move`, `drag`, `highlight`, `resolve`) accepts a CSS string, a `annai.models.Locator` (e.g. `Locator(role="button", name="Save")`), or a Playwright locator such as `page.get_by_text("x")`. Plain dicts are not accepted.

Use `ctx.click` and `ctx.move` rather than raw `page.click` so the on-screen
cursor moves.

## Clips, status and caching

`record` writes `clips/<scenario>/<scene>.webm` plus a `<scene>.json` sidecar
holding a fingerprint of everything that affects the clip: the scene
definition, viewport, site settings it uses, and the contents of its `setup`,
`run`, `still` and auth hook files (and the logo for cards). `status` recomputes
fingerprints:

- `ok`: clip exists and matches
- `missing`: no clip yet
- `stale`: clip exists but something it depends on changed

Changes to the app being recorded (its own pages, scripts and styles) do not
mark scenes stale; only the scenario, the site file and the hook, still and
logo files it references do. Re-record by name after changing the app.

A failed scene keeps its previous good clip and writes
`clips/<scenario>/<scene>.fail.png`. The build trims each clip to its first
visible frame and adds no transitions (scenes fade in and out themselves).

## Limitations

- The overlay (cursor, captions, highlight ring) is drawn in the page, so it
  cannot appear over a modal `<dialog>` or popover in the browser top layer.
- The overlay keeps caption state in `sessionStorage`, which is per origin; on
  navigating to a different origin annai restores the caption, but custom code
  that bypasses `ctx.go` will not.

# annai

Record scripted browser scenes from a YAML scenario, then build them into one
H.264 mp4. Playwright records each scene clean (no cursor, captions or other
overlay in the page) and logs a timeline of what happened; MoviePy then
composites the cursor, captions, highlight ring, click ripple and fades onto the
clips and encodes the video. Because the overlay is added at build time, editing
a caption only needs a rebuild, not a re-record. Scenes are cached, so you can
re-record just the one you changed.

Annai is site-agnostic: everything specific to your app lives in a site settings
file and optional Python hooks.

## Install

```sh
uv tool install . --with-executables-from playwright   # puts both annai and playwright on PATH
playwright install chromium
```

Plain `uv tool install .` installs only `annai`; the `playwright` command
stays inside the tool's environment. If you installed that way, run it from
there: `"$(uv tool dir)/annai/bin/playwright" install chromium`. To run without
installing, prefix commands with `uv run` from a checkout (e.g.
`uv run annai record tour.yaml`, `uv run playwright install chromium`).

Instead of `playwright install chromium` you can point annai at an existing
Chromium with the `ANNAI_CHROMIUM` environment variable or the site setting
`browser.executable` (the site setting wins if both are set). In that case also
run `playwright install ffmpeg`: Playwright needs its own ffmpeg to record video
(`playwright install chromium` fetches it too).

You do not need a system `ffmpeg` or `ffprobe`: MoviePy bundles the encoder
(imageio-ffmpeg). annai requires Playwright 1.61 or newer.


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
annai status SCENARIO               per scene: ok / rebuild / stale / missing
annai build  SCENARIO [--strict] [--max-size 10M]
annai --version
```

- `record`: scene names are checked first; an unknown name exits 2 and lists
  the valid ones. `_intro` and `_outro` are valid names. Prints `✓ name 12.3s`
  (stdout) or `✗ name <reason>` (stderr) per recorded scene (cards and stills
  print `- name (rendered at build)`), keeps going after a
  failure, and exits 1 if any scene failed.
- `status`: one line per scene with its state and a hint (see
  [Clips, status and caching](#clips-status-and-caching)).
- `build`: composites and encodes, then prints the output path. Missing scenes
  fail the build; stale scenes print `warning: ...` to stderr (or fail with
  `--strict`). `--max-size` (`500K`, `10M`, `1G`, or bytes) picks a video
  bitrate from the total duration. Cards and HTML/SVG stills are rendered
  here, not recorded, so `build` needs Chromium only when a caption, card or
  HTML still has changed since the last render; otherwise it just composites.
  A failed build leaves no partial mp4.
- A bad scenario or site file exits 2 with a message naming the scene, step and
  key. Unknown keys (a typo like `blurr:`) are errors, in the scenario, its
  scenes and steps, and the site file. Invalid values are errors too: a bad
  `accent`, `caption_font` or card colour, or a `logo`, `background`, `html` or
  `card_template` file that does not exist, fails to load (these used to fall
  back silently). Build errors exit 1.

Relative paths in a scenario resolve against the scenario file's directory, so
you can run annai from anywhere. `clips/` and `out/` are created next to it.

## Scenario file

```yaml
title: Getting started
site: demo                    # loads sites/demo.yaml next to this file
viewport: 1920x1080           # default; width and height must be even
blur: [".api-key"]            # CSS selectors blurred on recorded pages and HTML/SVG stills (optional)
style: { accent: "#e8590c" }  # overrides the site's style (optional, see Cards and style)

intro: { card: "Getting started", subtitle: "A two-minute tour" }
outro: { card: "Questions?" }

scenes:                       # order here is the build order
  overview:
    start: /
    caption: "A tour of the dashboard."   # scene caption, shown from the start
    hold: 2s                              # pause after the last step
    steps:
      - caption: "The list shows everything due this week."
        hold: 3s
      - scroll: 470
      - hover: { css: ".task-list li", nth: "40%" }
      - highlight: ".task-list li.is-overdue"
        caption: "Overdue tasks get a red outline."
      - highlight: ""                     # end the ring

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
its own. Scene names use letters, digits, `_`, `.` and `-`, and must not start
with `.` or `-`. A scene has either `steps` or `still`, never both. `caption:`
and `hold:` work on both kinds: on a steps scene the caption shows from the
scene's start and the hold pauses after the last step; on a still they are the
caption and how long it shows (default 3s). `start:` is
the first page loaded (relative to `base_url`); `setup:` runs before it and is
not filmed: the setup time and anything it shows are trimmed off the video, and
any caption it sets is cleared. `intro`/`outro` cards are scenes named `_intro`
and `_outro`; the build order is `_intro`, your scenes, `_outro`. Cards and stills
are not recorded: the build renders them (see below).

Durations (`hold`) accept seconds as a number or strings like `3s`, `500ms`.

### Step verbs

| Verb | Value |
| --- | --- |
| `go` | path or URL to navigate to |
| `click`, `hover`, `highlight`, `wait_for` | a locator; `highlight: ""` (or null) ends the ring |
| `fill`, `select` | a locator plus `value:` |
| `drag` | `{from: loc, to: loc, within: loc}`; `within` is optional and fixes the horizontal axis to that element's centre |
| `scroll` | pixels from the top of the page |
| `caption` | text shown in the caption bar |
| `hold` | seconds to pause |
| `screenshot` | a name; saves a PNG of the clean page (no overlay) next to the clips |
| `run` | path to a Python file defining `step(page, ctx)` |

A `highlight` rings its element until the next `highlight`, a `highlight: ""`,
a navigation, or the element being removed or hidden; the ring follows the element while the page scrolls. `click`
also shows a ripple at the pointer.

Any step may also carry `caption:` (shown when the step starts, kept until
replaced; `caption: ""` clears it) and `hold:` (a pause after the step). A step
with only `caption:` or only `hold:` is valid.

### Locators

`{text: ...}`, `{role: ..., name: ...}`, `{css: ...}`, or a bare string (CSS).
Add `nth:` to pick among several matches: an integer index, or a percentage
string like `"40%"` (floor of that fraction of the matches).

## Cards and style

`intro:` and `outro:` are cards. The built-in card shows the title and optional
subtitle on an accent-coloured background (with a soft sheen), with a short
accent bar between the title and the subtitle. Each card takes:

```yaml
intro:
  card: "Getting started"      # title
  subtitle: "A two-minute tour"
  accent: "#e8590c"            # accent bar (and the default background)
  background: "#101828"        # a colour, or an image path (default: accent)
  text_color: "#ffffff"
  font: "Georgia, serif"
  logo: ./brand/logo.svg       # path; false hides the scenario/site logo
  hold: 4s                     # default 3s
```

`background` is a colour if it parses as one (hex, `rgb(...)`, a name such as
`navy`), otherwise an image path relative to the scenario file. A bare word is
read as a colour name, so write `./bg` for a suffix-less image file called `bg`.

Instead of `card:` a card can be `html: ./cards/intro.html`, a page rendered as
is. It cannot be combined with `card`, `subtitle` or the styling keys
(`accent`, `background`, `text_color`, `font`, `logo`); `hold` is allowed.
Relative assets an HTML card (or HTML still) loads, such as images or
stylesheets, are not tracked: change one and the cached render does not
refresh. Edit the HTML file too (or delete `clips/<scenario>/render/`) to
rebuild.

`style:` sets defaults. It can appear in the site file and in the scenario;
precedence is card, then scenario `style`, then site `style`.

```yaml
style:
  caption_font: Inter
  accent: "#3b5bdb"             # colours the highlight ring, click ripple and card accent bar
  logo: ./logo.svg              # false hides an inherited logo
  card_template: ./card.html    # replaces the built-in card page
```

A `card_template` is an HTML file with `{{title}}`, `{{subtitle}}`,
`{{accent}}`, `{{background}}`, `{{text_color}}`, `{{font}}`, `{{logo}}`,
`{{width}}` and `{{height}}` placeholders (spaces inside the braces are fine).
Unknown placeholders are a load error. Paths in `style:` resolve against the
file that contains it.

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
  card_template: ./card.html
blur: [".api-key"]           # selectors blurred on recorded pages and HTML/SVG stills
```

`blur:` applies to recorded pages and HTML/SVG stills; cards (including `html:`
cards) and raster stills are not blurred. It may be set on the site, the scenario, or both. The scenario's `style:`
overrides the site's key by key.

## Hooks

Hooks are Python files loaded by path.

| Where | File defines | Runs |
| --- | --- | --- |
| scene `setup:` | `def setup(ctx)` | before the scene starts, not filmed (trimmed off) |
| step `run:` | `def step(page, ctx)` | during recording, as a step |
| site `auth.hook` | `def cookies(ctx) -> list[dict]` | before each scene, not filmed (like `setup`); the returned Playwright cookie dicts are added to the context. No hook, no cookies |

`ctx` gives hooks the same helpers the verbs use:

- attributes: `ctx.page`, `ctx.scenario`, `ctx.scene`, `ctx.base_url`
- `ctx.url(path)` absolute URL for a path
- `ctx.go(path)`, `ctx.click(loc)`, `ctx.move(loc)` (glide the cursor to an element and return it)
- `ctx.drag(src, dst, within)`, `ctx.highlight(loc)` (`ctx.highlight(None)` clears the ring), `ctx.scroll(px)`
- `ctx.caption(text)` (`""` or `None` clears it), `ctx.hold(seconds)`
- `ctx.mouse`: a drop-in for `page.mouse` that moves, presses and clicks through the logged cursor (`move`, `down`, `up`, `click`)
- `ctx.resolve(loc)` returns a Playwright locator. Every `loc` argument above (`click`, `move`, `drag`, `highlight`, `resolve`) accepts a CSS string, a `annai.models.Locator` (e.g. `Locator(role="button", name="Save")`), or a Playwright locator such as `page.get_by_text("x")`. Plain dicts are not accepted.

The overlay is built from a timeline that `ctx` writes as it acts, so route
cursor movement and waiting through `ctx`. Raw `page.mouse`, `page.click` and
`page.wait_for_timeout` still work on the page, but the overlay does not see
them: the cursor will not move, no ripple appears, and time spent in a raw wait
leaves the highlight ring frozen at its last position. Use `ctx.click`,
`ctx.move`, `ctx.mouse` and `ctx.hold` instead.

`ctx.click` logs the click (the ripple) just before it performs the real click.
If Playwright's actionability wait stalls (the element is still moving or
covered), the ripple may appear slightly before the click lands.

A hook may import sibling modules from its own directory, but only at module
top level: that directory is on `sys.path` only while the hook file is being
loaded, so an `import` inside `setup()`/`step()`/`cookies()` will fail.

## Clips, status and caching

`record` films each scene clean (nothing is drawn in the page) and writes, in
`clips/<scenario>/`: `<scene>.webm`, a `<scene>.timeline.json` (times of steps,
cursor positions, clicks, highlight boxes and hook captions from `ctx.caption`; scenario
`caption:` text is read from the scenario at build time), and a
`<scene>.json` sidecar. `build` composites the overlay from the timeline and
writes `out/<scenario>.mp4` and `out/<scenario>.json`, a manifest of what that
video was made of.

There are two fingerprints per recorded scene:

- the record fingerprint covers what is filmed: the scene's steps (without
  their captions), `hold`s, viewport, `blur`, base URL, and the contents of its
  `setup`, `run` and auth hook files. It is stored in the sidecar, with an id
  for the take (each recording gets a new one).
- the compose fingerprint covers what the build draws: caption text, the
  style (caption font, accent), a card's text, style and files (logo, background image,
  `html:` card file, card template), a still's file, hold and caption (and `blur`, for
  HTML/SVG stills), and the built-in page templates. It is stored in the manifest, with
  the record fingerprint and take of each clip the build used.

`status` compares both:

- `ok`: the clip matches and the mp4 was built from it with the current captions
  and style
- `rebuild`: a caption, card, still or style changed, or there is no mp4 yet;
  run `annai build`, no re-record needed. Also shown after a re-record (a new
  take), and for every scene when scenes are added, removed or reordered (the
  video must change)
- `stale`: the filmed inputs changed (steps, `blur`, hooks, a step or scene
  `hold` on a recorded scene); re-record. `build` warns and still uses the old clip
  (`--strict` fails instead), except after a `viewport` change: a clip of another
  size always fails the build, since it cannot be joined with the rest
- `missing`: no clip yet, or a clip recorded by an older annai (no timeline);
  run `annai record`

Editing only caption text (a step `caption:`, a scene `caption:`, a style
colour) gives `rebuild`, never `stale`. Cards and stills are never `missing`
or `stale`.

Changes to the app being recorded (its own pages, scripts and styles) do not
change a scene's status; only the scenario, the site file and the hook, still and
logo files it references do (filmed inputs make a scene stale, the rest rebuild). Re-record by name after changing the app; the new take shows `rebuild` until the next build.

Rendered captions, cards and stills are cached as PNGs in
`clips/<scenario>/render/`, keyed by a hash of their content, so a rebuild with
unchanged captions does not start Chromium. A successful build removes the PNGs it
did not use. A failed scene keeps its previous
good clip and writes `clips/<scenario>/<scene>.fail.png`. The build trims off
setup and the page load before each scene starts, and fades scenes in and out
itself.

## Limitations

- The caption bar is drawn over the bottom of the video and can cover the
  bottom of the page. `highlight` scrolls its target clear of the bar.
- Waits outside `ctx` (raw `page.wait_for_timeout` and friends) freeze the
  highlight ring at its last box.
- Blur is the one thing annai injects into recorded pages (a `<style>` element
  with id `annai-blur`). Everything else is added at build.
- The build re-encodes the whole video every time (roughly 2x realtime).

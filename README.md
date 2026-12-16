# annai

Record scripted browser scenes from a YAML scenario, then build them into one
H.264 mp4 (plus optional webm and gif). Playwright records each scene clean (no cursor, captions or other
overlay in the page) and logs a timeline of what happened; MoviePy then
composites the cursor, captions, highlight ring, click ripple and fades onto the
clips and encodes the video. Because the overlay is added at build time, editing
a caption only needs a rebuild, not a re-record. Scenes are cached, so you can
re-record just the one you changed.

Annai is site-agnostic: everything specific to your app lives in the scenario
file (optionally sharing settings through base files, see
[Sharing settings with extends](#sharing-settings-with-extends)) and optional
Python hooks.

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
Chromium with the `ANNAI_CHROMIUM` environment variable or the `browser.executable`
setting (the setting wins if both are set). In that case also
run `playwright install ffmpeg`: Playwright needs its own ffmpeg to record video
(`playwright install chromium` fetches it too).

You do not need a system `ffmpeg` or `ffprobe`: MoviePy bundles the encoder
(imageio-ffmpeg). annai requires Playwright 1.66 or newer.


## Quick start

```
project/
  tour.yaml
  base.yaml
```

```yaml
# base.yaml
base_url: http://localhost:8000
```

```yaml
# tour.yaml
title: Tour
extends: base.yaml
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
annai record SCENARIO [SCENE ...] [--lang TAG]   record all scenes, or only those named
annai status SCENARIO [--lang TAG]               per scene: ok / rebuild / stale / missing
annai build  SCENARIO [--strict] [--max-size 10M] [--lang TAG]
annai voices [--get NAME ...]                    list TTS engines and voices, or download piper voices
annai --version
```

- `record`: scene names are checked first; an unknown name exits 2 and lists
  the valid ones. `_intro` and `_outro` are valid names. Prints `✓ name 12.3s`
  (stdout) or `✗ name <reason>` (stderr) per recorded scene (cards, stills and
  SMS scenes print `- name (rendered at build)`), keeps going after a
  failure, and exits 1 if any scene failed.
- `status`: one line per scene with its state and a hint (see
  [Clips, status and caching](#clips-status-and-caching)).
- `build`: composites and encodes, then prints the output path. Missing scenes
  fail the build; stale scenes print `warning: ...` to stderr (or fail with
  `--strict`). `--max-size` (`500K`, `10M`, `1G`, or bytes) picks a video
  bitrate from the total duration. Cards, HTML/SVG stills, email and SMS screens and
  frames are rendered here, not recorded, so `build` needs Chromium only when one of
  them or a caption has changed since the last render; otherwise it just composites.
  A failed build leaves no partial mp4.
- `--lang TAG` (repeatable) limits `record`, `build` and `status` to some of
  the languages a scenario lists; see [Languages](#languages). It is an error
  on a scenario without `languages:`.
- `voices`: see [Text to speech](#text-to-speech). `--get` downloads voices;
  with `build`, the only commands that use the network (and only to download a
  voice; `ANNAI_OFFLINE=1` turns that off).
- A bad scenario or base file exits 2 with a message naming the scene, step and
  key. Unknown keys (a typo like `blurr:`) are errors, in the scenario, its
  scenes and steps, and its base files. Invalid values are errors too: a bad
  `accent`, `caption_font` or card colour, or a `logo`, `background`, `html` or
  `card_template` file that does not exist, fails to load (these used to fall
  back silently). Build errors exit 1.

Relative paths in a scenario resolve against the scenario file's directory, so
you can run annai from anywhere. `clips/` and `out/` are created next to it.

## Scenario file

```yaml
title: Getting started
base_url: http://localhost:8000   # required: here or in a base file (see Sharing settings with extends)
extends: base.yaml            # optional: a path or a list of base files to merge under this one
viewport: 1920x1080           # default; width and height must be even
blur: [".api-key"]            # CSS selectors blurred on recorded pages and HTML/SVG stills (optional)
style: { accent: "#e8590c" }  # merges over the base's style (optional, see Cards and style)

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
with `.` or `-`. A scene has exactly one of `steps`, `still` or `sms:` (an SMS
screen, see [SMS scenes](#sms-scenes)). Besides those it takes `start`, `setup`,
`caption`, `hold`, `style`, `voice`, `device` (see
[Devices](#devices-phone-and-tablet-scenes)) and `email` (see
[Email scenes](#email-scenes)). `caption:`
and `hold:` work on every kind: on a steps scene the caption shows from the
scene's start and the hold pauses after the last step; on a still or SMS scene they are the
caption and how long it shows (default 3s). `start:` is
the first page loaded (relative to `base_url`); `setup:` runs before it and is
not filmed: the setup time and anything it shows are trimmed off the video, and
any caption it sets is cleared. `intro`/`outro` cards are scenes named `_intro`
and `_outro`; the build order is `_intro`, your scenes, `_outro`. Cards, stills and
SMS scenes are not recorded: the build renders them (see below).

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
  logo: ./brand/logo.svg       # path; false hides the scenario/base logo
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

`style:` sets defaults. It can appear in a base file and in the scenario;
precedence is card, then scenario `style`, then base `style` (key by key).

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

## Sharing settings with extends

Settings that every scenario of a project shares (the app's URL, the accent
colour, selectors to blur, a browser, an auth hook) live in a base file. A
scenario names it with `extends:`.

```yaml
# base.yaml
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

```yaml
# tour.yaml
extends: base.yaml           # or a list: [base.yaml, team.yaml]
title: Tour
style: { accent: "#e8590c" } # merges over the base's style, key by key
scenes:
  home: { start: /, steps: [{ caption: "Hello." }] }
```

A base file takes the same keys as a scenario (`title`, `extends`, `base_url`,
`auth`, `browser`, `viewport`, `intro`, `outro`, `scenes`, `blur`, `style`,
`timing`, `output`, `audio`, `languages`, `device`, `devices`), and unknown keys are errors there too.
Only the merged result has to be a complete scenario: a base needs no `scenes`,
`title` or `base_url`, but `base_url` is required once everything is merged (and
`scenes` too: `annai record base.yaml` fails with `missing key 'scenes'`).

**Order.** `extends:` takes one path or a list. Later entries win over earlier
ones, and the file that names them wins over all of them. A base may extend
another base. A cycle is an error naming the files in the loop
(`extends: cycle: tour.yaml -> base.yaml -> tour.yaml`).

**Merge rules.**

- Mappings merge key by key: set `style: {accent: ...}` in the scenario and the
  base's `caption_font` stays. The same goes for `timing`, `output`, `audio`,
  `auth`, `browser` and every nested block.
- Lists and scalars replace the base's value. `steps` and `formats` are never
  appended to.
- `blur` is the one exception: it adds up. The base's selectors come first, then
  the scenario's, with duplicates dropped. A scenario cannot drop a selector a
  base blurs (that keeps a base's `.api-key` from being un-blurred by accident),
  and `blur: []` does not clear it either.
- `null` keeps the base value; it does not unset it. To switch something off,
  give an explicit value: `logo: false`, `music_volume: 0`. A base value with no
  such off value (a `base_url`, an `auth.hook`) can only be replaced.
- `scenes` merge by name: the base's scenes come first in order, then the
  scenario's new ones. A scene with the same name replaces the base's scene
  whole (its steps are not merged). A `null` scene is not a way to delete one;
  it is an error.
- `intro` and `outro` cards are mappings too, so they merge key by key: a
  scenario cannot swap a base's text card (`card:`) for an `html:` card, or drop
  its `background`, because the base's keys stay. Keep such cards out of the
  base and write them in each scenario.

**Paths.** The path in `extends:` is relative to the file that names it, and so
is every other path in a base (`auth.hook`, `browser.executable`, `logo`,
`card_template`, `music`, a `background` image, a scene's `setup` hook
and so on): it resolves against the base file it is written in, not against the
scenario. An `extends` path must stay inside the scenario's folder (the folder
of the file you run `annai` on, and below it): `..` escapes and symlinks that
point out are an error (`key 'extends': ../x.yaml is outside the project
folder ...`). A base reached through a symlink that stays inside the folder
resolves its own relative paths against the link's target, not the link.

**Languages.** `languages:` and per-language sets may live in a base. The files
are merged first and the sets are resolved once, on the result. A set merges with
what is under the same key in the other file, so a key that varies by language
must be a set in the base too, or not set there: a base `intro: {card: Hi}` with
a scenario `intro: {en-us: {...}, es-us: {...}}` is an error (`intro: key 'card'
is not one of the languages`), because the scenario cannot remove `card`.

**Errors.** Mistakes in a file are reported against it (`base file ...`,
`scenario ...`), exit 2. A mistake that only shows after the merge says
`scenario ... (with bases)`: the key may be written in one of the base files. A
missing or unreadable base, a bad `extends:` value and a cycle all exit 2. The
old `site:` key is an error too, and says how to migrate.

**Caching.** Fingerprints follow the merged result, so editing a base re-records
or rebuilds exactly what the same edit in the scenario would (see
[Clips, status and caching](#clips-status-and-caching)).

`blur:` applies to recorded pages, HTML/SVG stills and email bodies; cards (including `html:`
cards), raster stills and SMS screens are not blurred.

**Migrating from site files.** Site files (`sites/<name>.yaml`, `site: <name>`)
are gone. Move the file next to your scenarios as a base file (for example
`base.yaml`), fix its relative paths so they resolve from its new place, and
replace `site: <name>` with `extends: base.yaml` in each scenario. Nothing is
re-recorded or rebuilt: the scenario's fingerprints are the same as before. A
scenario's own `blur:` adds to the base's, as it did with a site file. (A
selector written in both counts once now, which re-records a scene that
repeated one.)

## Customizing the video

Everything below is optional: a scenario that sets none of it builds exactly as
before. The examples/demo/showcase.yaml scenario switches most of it on.

Settings live in blocks. `timing`, `output` and `audio` are top-level keys of
the scenario or a base file; `caption`, `cursor`, `highlight`, `zoom` and
`frame` live under `style:` (next to the older `accent`, `caption_font`, `logo`
and templates). A scene's own `style:` may set `caption`, `cursor`, `highlight`
and `zoom` for that scene only. Per key, the scene wins over the scenario, the
scenario over the base file, and the base file over the default. A `null` value means "not
set" (it keeps the base's value). Unknown keys and out-of-range values are load errors naming the dotted key
(`style: key 'caption.size': must be a whole number from 12 to 96, got 3000`),
exit 2. A file named by a key (music, a frame background) must exist.

Each key is either record-side (the browser waits or moves differently, so a
change needs a re-record) or compose-side (only the drawing changes, so a change
needs a rebuild); see [status](#clips-status-and-caching).

### Captions

```yaml
style:
  caption_font: Inter
  caption:
    position: top                       # top | bottom (default bottom)
    size: 28                            # font size in px, 12-96 (default 31)
    color: "#0f172a"                    # text (default #fff)
    background: "rgba(255,255,255,.92)" # the box (default rgba(20,16,24,.86))
    max_width: 70%                      # px (200-4000) or NN% (10-100) (default min(1500px, 90vw))
    margin: 40                          # px from the canvas edge, 0-400 (default 22)
  caption_template: ./caption.html      # optional, replaces the built-in page
```

With the defaults the caption is pixel for pixel what it always was. A
`caption_template` is an HTML file filled in one pass from `{{text}}`
(required, HTML-escaped), `{{font}}`, `{{size}}`, `{{color}}`, `{{background}}`,
`{{max_width}}`, `{{accent}}`, `{{width}}` and `{{shadow}}`. Unknown
placeholders and a missing `{{text}}` are load errors. Mind the units:
`{{size}}` and `{{max_width}}` are CSS lengths (`31px`, `min(1500px, 90vw)`),
`{{width}}` is the canvas width in CSS px with its unit (`1920px`), and
`{{shadow}}` is a bare number of px. The page needs an element with
`id="wrap"` (the PNG is cut from it, on a transparent background) and should
leave `{{shadow}}` px of transparent room on each side, as the built-in page
does. Use the placeholders in `<style>` and text, not inside a double-quoted
attribute (`{{font}}` contains double quotes). A template can load URLs, but
those are not offline and not fingerprinted; the template's own bytes are.

The caption is centred on the video canvas, `margin` px from its top or
bottom edge. Caption lengths (`size`, `margin`, `max_width` and the ones below) are CSS px
of the scenario's `viewport`, multiplied on the canvas by the UI scale: the canvas's short
side over the viewport's (1 when the canvas is the viewport's size; 2 with `output.scale: 2`
and no `size`; 1.5 for a 1280x720 viewport built at `size: 1080p`). In a framed scene (a `browser` or `plain` window, a mail window, a
phone or a tablet) with at least one caption (a `caption:` in the scenario, or one a
hook sets with `ctx.caption`), the caption and the frame share the canvas:

- **Phone:** the phone keeps its size and place, and the caption moves beside it,
  to the lower left of the canvas (upper left with `position: top`): its left edge
  `margin` px from the canvas's left, and at most as wide as the room left of the
  phone less `margin` and a 32 px buffer (48 canvas px at a UI scale of 1.5), whatever
  `frame.padding` is (or `max_width`, when that is narrower). Its text aligns to the start
  of its own direction (left for English, right for Arabic or Hebrew); the box itself stays
  at the left. A long caption wraps onto
  more lines inside that width, a long unbroken word such as a URL is broken to fit, and
  the caption never reaches the phone. The column is narrow: at the default `size` even a
  short caption may take two lines (lower `size` or `margin` to fit more).
  Where there is less than 160 px of room (a portrait canvas), the phone is treated like a
  tablet. A `caption_template` beside a phone gets that width as `{{max_width}}`; its text
  direction, alignment and word breaking are up to the template.
- **Tablet, desktop window and mail window:** the frame is fitted into the canvas
  less a caption band at the caption's edge, so its outer edge (shadow aside) stays
  clear of a one-line caption box. The band is `margin` + the box for one line at
  `size` (12 px padding above and below, line height 1.25) + a 16 px gap; it replaces
  `frame.padding` on that edge when it is larger. With the defaults that is
  22 + 24 + 38.75 + 16 = 100.75 px, times the UI scale. A caption of two or more lines
  is taller than the band and may still overlap the frame's edge a little. The band is
  measured on the built-in caption page: a `caption_template` with more padding is not
  allowed for. Because
  only captioned scenes take the band, the desktop window changes size at a cut between
  a captioned and an uncaptioned desktop scene (the scene fade covers it).

Scenes without a caption, and unframed scenes, keep the frame's usual layout. This is
compose-side only: the page and the recordings do not change, so a framed scene with
a caption shows `rebuild` once. `highlight` scrolls its target clear of a fixed 140 px band at the
caption's edge of the page, whatever `size` and `margin` are, so with a very
large caption a highlighted element can still end up under it. It does so on phones too,
although their caption sits beside the screen. `position: top`
moves that band to the top, which is the one record-side effect of captions: a
scene with a `highlight` or `run` step, or a `setup`, is `stale` after you
change `position`.

### Timing

```yaml
timing:                 # base or scenario
  glide_speed: 1200     # cursor px/s                     record
  glide_min: 0.3s       # shortest glide                  record
  glide_max: 1s         # longest glide (>= glide_min)    record
  click_pause: 0.6s     # after a click                   record
  scroll_pause: 1.5s    # after a scroll                  record
  settle: 0.8s          # end of every scene              record
  drag_pause: 0.3s      # around a drag                   record
  step_hold: 0.5s       # after each step with no hold    record
  fade: 0.6s            # scene fade in and out           compose
  caption_fade: 0.25s   #                                 compose
  ripple: 0.5s          # click ripple length             compose
  still_hold: 4s        # default hold of a still or SMS  compose
  card_hold: 3.5s       # default hold of a card          compose
```

| Key | Default | Range | Side |
| --- | --- | --- | --- |
| `glide_speed` | 1600 px/s | above 0, at most 20000 | record |
| `glide_min` | 0.2 s | 0 to 5 s | record |
| `glide_max` | 0.7 s | `glide_min` to 5 s | record |
| `click_pause` | 0.4 s | 0 to 10 s | record |
| `scroll_pause` | 1.2 s | 0 to 10 s | record |
| `settle` | 0.5 s | 0 to 10 s | record |
| `drag_pause` | 0.2 s | 0 to 10 s | record |
| `step_hold` | 0 s | 0 to 60 s | record |
| `fade` | 0.4 s | 0 to 2 s | compose |
| `caption_fade` | 0.15 s | 0 to 1 s | compose |
| `ripple` | 0.35 s | 0.1 to 2 s | compose |
| `still_hold` | 3 s | above 0, at most 600 s | compose |
| `card_hold` | 3 s | above 0, at most 600 s | compose |

Durations take the usual forms (`0.5s`, `500ms`, `1.5`). `step_hold` is the
pause after every step that has no `hold:` of its own; a step's `hold: 0` is
"no pause", overriding it, and a `hold:` step (a pause by itself) never gets
`step_hold` on top. A scene always ends with `settle` plus 0.4 s of tail,
whatever `fade` is; a `fade` longer than that starts earlier and dims the end
of the last step, and `fade: 0` gives hard cuts.

### Cursor

```yaml
style:
  cursor:
    style: hand             # arrow | hand | dot | none (default arrow)
    size: 1.4               # multiplier, 0.5-3 (default 1)
    ripple: true            # the click ripple (default true)
    ripple_color: "#f59e0b" # default: the accent
scenes:
  email:
    style: { cursor: { style: none, ripple: false } }   # hidden in this scene
```

`hand` points with a fingertip hotspot; `dot` is a translucent dark disc with a
white outline (good for touch-style demos); `none` draws no cursor, and the
ripple has its own switch. Phone and tablet scenes draw a tap marker instead and ignore
`style` (`size` scales the marker); see [Devices](#devices-phone-and-tablet-scenes).

### Highlight and spotlight

```yaml
style:
  accent: "#2563eb"
  highlight:
    color: "#f43f5e"    # ring colour (default: the accent)
    padding: 10         # px between element and ring, 0-64 (default 6)
    ring: true          # draw the ring (default true)
    spotlight: true     # dim everything but the element (default false)
    dim: 0.6            # how dark the spotlight is, 0.1-0.9 (default 0.55)
```

The spotlight darkens the page outside the padded element and fades in and out
over 0.25 s at the start and end of each highlight, so two highlights in a row
fade out and in again. The ring, ripple and cursor are not dimmed. With
`ring: false` and `spotlight: true` you get a pure spotlight; with both off a
`highlight` step draws nothing but still gives auto-zoom a target. On a phone or tablet the
ring and the spotlight stay inside the device's screen, as they stay inside a browser
window.

### Output: scale, size, aspect and formats

```yaml
output:
  scale: 2              # 1 | 2: film at this device scale factor     record
  size: 1080p           # 720p | 1080p | 1440p | 4k | WIDTHxHEIGHT    compose
  aspect: "16:9"        # 16:9 | 9:16 | 1:1 | 4:5                     compose
  formats: [mp4, webm, gif]   # mp4 is required and always written    compose
  gif_width: 720        # px, even, 160-1920                          compose
  gif_fps: 12           # 5-25                                        compose
```

`scale` is about sharpness: `2` records 2x pixels (a 1280x720 viewport is filmed
as 2560x1440) so text stays crisp, and every drawn sprite and caption is
rendered at that density too. Annai does it with Chromium's
`--force-device-scale-factor`, which makes the browser paint more per frame and
Playwright may repeat frames on a busy machine; the picture stays correct but
motion can look steppy. Keep a machine quiet while recording at 2x. `size` and
`aspect` are about the canvas: they decide the shape and pixel size of the
finished video. With neither, the canvas is the recorded size (viewport times
`scale`) and nothing is resampled. `scale` changes what is filmed (a re-record,
and the build refuses clips recorded at another scale); `size` and `aspect`
only change the build.

A preset sets the short side (`720p` is 720, `1080p` 1080, `1440p` 1440, `4k`
2160); `aspect` sets the long side (default `16:9`, so `1080p` is 1920x1080,
`9:16` is 1080x1920, `1:1` 1080x1080, `4:5` 1080x1350). `aspect` alone keeps
the recorded short side. `size: WIDTHxHEIGHT` (even, at most 7680 a side) gives
the canvas directly and cannot be combined with `aspect`. The page is contained,
never cropped, centred on the frame background (black without a frame). If it
is shown larger than it was recorded the build warns once, for example `output
1920x1080 upscales the 1280x720 recording; set output.scale: 2`.

The mp4 (H.264, plus AAC when there is audio) is always written. `webm` is VP9
(Opus with audio) and `gif` loops forever with no audio; both are transcoded
from the finished mp4 with the bundled ffmpeg, so the webm is one generation
softer than a direct encode. Outputs land at `out/<name>.mp4`, `.webm`, `.gif`;
all of them are written to part files and moved into place only when every one
succeeded. `--max-size` applies to the mp4 only. GIF frame delays are whole
centiseconds, so `gif_fps` values that do not divide 100 are rounded (12 plays
at 12.5 fps; 5, 10, 20 and 25 are exact). `gif_width` defaults to the canvas
width capped at 960 and is never wider than the canvas.

### Frame

```yaml
style:
  frame:
    window: browser            # none | browser | plain (default none)
    title: "Taskboard"         # title bar text
    url: true                  # true: the page URL; false: hide the field; or fixed text
    host: taskboard.app        # shown instead of base_url's host:port
    theme: dark                # light | dark title bar (default light)
    padding: 64                # px around the window, 0-400 (default 48 with a window, else 0)
    radius: 12                 # window corner radius, 0-40 (default 12)
    shadow: true               # drop shadow (default true)
    background: ./brand/bg.png # a colour, or an image path (default #64748b with a window, else #000)
```

`browser` draws a title bar with traffic lights, title and address field;
`plain` is the rounded page without a bar. The frame is video-wide (base or
scenario, not per scene), with two exceptions chosen per scene: a phone or tablet scene is
drawn in its device (see [Devices](#devices-phone-and-tablet-scenes)) and a desktop email
scene in a mail window (see [Email scenes](#email-scenes)), whatever `window` is, even
`none`. Those frames take the window defaults for `padding` (48) and `background`
(`#64748b`) when the keys are not set; `theme` and `shadow` apply to both, `url` and
`host` to a device's address bar, `radius` to the mail window only (a device's corners are
its own) and `title` to neither. A
captioned framed scene also makes room for its caption (see [Captions](#captions)). The page is fitted inside the padding, cards fill the
whole canvas with no window, and a still is shown in the window like a page
(its address field shows the file name). Like card backgrounds, `background` is
a colour if it parses as one and otherwise an image path. With `window: none`,
padding 0 and the recorded canvas size nothing is drawn around the page and the
build takes the same fast path as without the block.

The address field starts at `base_url` plus the scene's `start` and changes at
each `go` step. It shows the whole URL minus the scheme and any credentials
(`user:pass@` is stripped), but query strings are shown: if one carries a token,
set `url:` to fixed text so it never reaches the video.

`host` is a display alias for recording against `localhost:8765` while the frame
shows your production domain: a host name with an optional `:port` (no scheme or
path). Where a shown URL's host and port are `base_url`'s (a missing port counts as the
scheme's default, 80 or 443), they are replaced by `host` and the path, query and
fragment are kept
(`localhost:8765/tasks.html` shows as `taskboard.app/tasks.html`); other hosts are
shown unchanged. `url: false` still hides the field and fixed `url:` text still
wins. It can be set in a base file or the scenario, or per language, and changing
it rebuilds without re-recording. The same rules drive the address bar of phone and
tablet web scenes, which shows the host only (no path or query): see "Status and
address bars" under Devices. There `url: false` hides the address bar and gives its
height to the page, so it re-records those scenes.

### Zoom and pan

```yaml
style:
  zoom:
    auto: true            # zoom on actions automatically (default false)
    scale: 1.8            # zoom for an action, 1-max_scale (default 1.8)
    max_scale: 2.5        # cap on fitted and explicit zooms, 1-4 (default 2.5)
    ease: 0.6s            # length of each move, 0.1-3 s
    easing: ease-in-out   # ease-in-out | ease-out | ease-in | linear
    linger: 1.2s          # stay zoomed this long after an action, 0-10 s
    on: [click, fill, select, highlight]   # any of click, fill, select, hover, drag, highlight
scenes:
  add_task:
    steps:
      - click: { role: button, name: "Add task" }
        zoom: 2           # zoom to 2x and stay (sticky)
      - fill: { css: "#title", value: "Water the plants" }   # pans to the field
      - zoom: out         # a step of its own: ease back out
      - highlight: ".col-todo .card"
        zoom: 1.5
```

`style.zoom` is the automatic mode and the look of every move; it can be set per
scene. With `auto: true` the camera eases to the element of each step whose verb
is in `on`, holds for `linger` after the step, and eases back, unless the next
target comes first. A step's `zoom:` key takes a number from 1 to the scene's
`max_scale` (1 means out) or `out`; it is sticky: the camera stays there and
later steps with a target pan to it, whether or not `auto` is on, until a
`zoom: out`, another explicit zoom or the end of the scene. `zoom:` as the only
key is a step of its own that does nothing in the browser; its target is the open
highlight, else the cursor, else the page centre. `zoom: null` is an error. A
pan is skipped when the target is already inside the middle 60% of the view,
and the view never leaves the page.

The default `scale` is capped at `max_scale` (set `max_scale: 1.5` and the
default zoom is 1.5); a written `scale` above it is an error. A box target
zooms to the smaller of `scale`, `max_scale` and the factor that makes the
element plus a margin fill the page, never below 1.

Where it points: new recordings log the bounding box of each element the cursor
goes to (a focus box), and zoom fits those boxes. Clips recorded before this
feature have none: they stay `ok`, and zoom falls back to a point (a click's
position, or where the cursor stopped) at the fixed `scale`. Re-record to get
boxes. Zoom is compose-side, so the pass-through fast path is lost only in
scenes where the camera actually moves: `auto: true` on a scene with no
matching targets, and no explicit zoom, still builds as fast as before. A frame
or a resized canvas puts every scene on the staged path.

When the camera moves, the page, spotlight, ring, ripple and cursor zoom
together, while captions, the frame and the fades stay put.

### Audio and voice

```yaml
audio:                        # base or scenario
  music: brand/bed.ogg        # any file ffmpeg reads
  music_volume: 0.25          # 0-1 (default 0.25)
  music_fade: 1.5s            # in at the start, out at the end (default 1s)
  music_loop: true            # repeat to the video length (default true)
  duck: 0.35                  # music level while a voice plays, 0-1; 1 = no ducking
  voice_volume: 1.0           # 0-2 (default 1)
  voice: captions             # default for scenes and cards: captions | false
  tts: piper:en_US-amy-medium # or espeak-ng:en-us, or an argv list (below)
intro: { card: "Taskboard", voice: vo/intro.wav }
scenes:
  overview:
    voice: vo/overview.wav    # this scene's voiceover file
  add_task:
    voice: captions           # speak this scene's captions with `tts`
  board:
    voice: false              # silent even if audio.voice says captions
```

One music track runs under the whole video, cards included, from 0 (looped to
the length if `music_loop`), fading in and out over `music_fade` and ducked by
`duck` (with short ramps) while any voice plays. Mono music and voice files are
upmixed to stereo at -3 dB, so a mono file is 3 dB quieter than the same level
in a stereo file. Music and voice files are read by ffmpeg, so a playlist file (HLS, concat) could fetch
URLs: use plain audio files to stay offline. A scenario cannot switch off music a base file set: `null`
does not override it, so set `music_volume: 0` instead. With any audio the mp4
has AAC 160 kb/s and the webm Opus; without audio the mp4 has no audio track.

A scene or card `voice:` is a file (must exist at load), `captions` or `false`;
`audio.voice` is the default for those that set none. A file starts just after
the scene's fade-in. `captions` speaks each caption of the scene from the later
of its start and the end of the fade-in, using `audio.tts` (see below). A card
has no captions, so `voice: captions` written on a card is an error
(`audio.voice: captions` just leaves cards silent). A file literally named
`captions` is written `./captions`.

A voice is never cut off and never overlaps the next caption. Where it would, the
picture freezes at the latest calm frame (no glide in progress, no ripple, no
fade or camera move) at or before the point it must wait for, and the cursor,
ring and captions freeze with it. Cards and stills just hold longer (at least
fade, voice, 0.3 s and fade). When a scene's freezes add up to more than 1 s the
build warns and names the fix:

```
scene 'add_task', step 3: voice overruns by 2.4 s (frozen picture); add 'hold: 2.4s' to step 3 for a live picture (needs a re-record)
```

The `hold:` makes the browser wait during recording, so the picture stays alive
while the voice plays, at the price of a re-record.

### Text to speech

annai runs nothing unless you configure `audio.tts`, and it ships no engine.
`tts` is a preset or an argv list. A preset names an engine and a voice:

```yaml
audio:
  voice: captions
  tts: piper:en_US-amy-medium        # a piper voice, found by name (below)
  # tts: piper:en_US-arctic-medium@slt   # one speaker of a multi-speaker voice
  # tts: hub:glados-english-us-high-quality   # a community voice from piperhub.org
  # tts: piper:voices/amy.onnx       # or a .onnx path, relative to this file
  # tts: espeak-ng:en-us             # an espeak-ng voice (espeak-ng alone: its default)
```

`piper:<voice>` runs `piper --model <voice>.onnx --output_file <wav>` with the
text on stdin; `espeak-ng:<voice>` runs `espeak-ng -v <voice> -w <wav> --stdin`.
Any other string is a load error. When captions are spoken (`voice: captions`
in `audio` or on a scene), the scenario load checks that the engine is on PATH
and finds a piper voice by name: the first `<voice>.onnx` with its
`<voice>.onnx.json` beside it, searching each directory recursively, in this order:

1. each directory in `ANNAI_VOICES` (separated by `:`, `;` on Windows);
2. `$XDG_DATA_HOME/piper-voices` (default `~/.local/share/piper-voices`);
3. `/usr/local/share/piper-voices`;
4. `/usr/share/piper-voices`, where the AUR packages (`paru -S piper-voices-en-us`
   and the like) install them, nested as `en/en_US/<voice>/<quality>/`; they
   work as is.

A voice that is not installed is downloaded the first time a build needs it
(below). `annai voices` shows which engines are installed, every piper voice it
finds (name, language, quality, speaker count, size and directory, by search
directory), the PiperHub voices with their licences, where downloads go, and
espeak-ng's voices when espeak-ng is installed. `annai voices NAME` (`NAME`,
`piper:NAME` or `hub:SLUG`) shows one installed voice: its path, language,
quality, size, licence for a hub voice, and its speakers as `id name` (the
first 50, with the total).

```sh
uv tool install piper-tts                 # the engine
annai voices --get en_US-amy-medium       # a voice, from Hugging Face
annai voices                              # what annai can find
```

`annai voices --get NAME [NAME...]` downloads piper voices (the `.onnx` and
`.onnx.json`) from the official `rhasspy/piper-voices` repository on Hugging
Face into the first search directory: `ANNAI_VOICES`' first entry if set, else
`~/.local/share/piper-voices`. It reads the repository's `voices.json`, follows
redirects only to https, checks each file's length and md5 and moves it into
place only once complete; voices already
there are skipped, and a misspelt name lists close matches. `NAME` may also be
`piper:NAME` or `hub:SLUG` (below); an `@speaker` is ignored.

**Downloads on first use.** When a build speaks captions with a `piper:` or
`hub:` voice that is not installed, `annai build` downloads it at load, the same
way, into the same directory, printing one line per file with its progress.
`annai status` and `annai record` never download: status prints
`missing voice piper:NAME (downloads on build)` above the scenes (which show
`rebuild` until the build has spoken them). A download that fails (unknown
voice, no network, bad checksum) stops the build with exit 1 and says why. Network access
is download-on-demand only: `annai voices --get`, and a build whose voice is
missing. Set `ANNAI_OFFLINE=1` to turn it off: a missing voice is then a load
error that lists the directories searched and says
`run: annai voices --get NAME`, and `--get` refuses.

**PiperHub voices: `hub:<slug>`.** [PiperHub](https://piperhub.org) indexes
several hundred community piper voices (characters, other languages). The slug
is the last part of a voice's page URL, `https://piperhub.org/model/<slug>/`:
lowercase letters, digits and hyphens. annai reads PiperHub's own catalog,
`models.json` in its GitHub repository `fox3000foxy/piper-bank` (no HTML is
scraped), cached as `<voices dir>/hub/models.json` for a day. The files come
from the voice's Hugging Face repository only (https, huggingface.co). Every
download, catalog included, follows redirects only to https on Hugging Face
(`huggingface.co`, `hf.co` and their subdomains, where its CDN lives) or
`raw.githubusercontent.com`. PiperHub publishes no checksums, so annai asks
Hugging Face for each file's checksum first (the sha256 of a large file, the
git sha1 of a small one, and its size) and checks the download against it,
never reading past that size; a file with no checksum or no size is refused,
and so is a voice PiperHub flags unusable. If PiperHub cannot be reached, an
older cached catalog is used, with a note. A hub voice is stored as
`<voices dir>/hub/<slug>.onnx` and `<slug>.onnx.json` (whatever the source
file was called), plus `<slug>.source.json` recording the page, the file URLs,
their sha256s, the licence and the date; `hub:<slug>` is looked up only in the
`hub/` folder of each search directory, and `piper:<name>` never looks there.

Each hub voice keeps its own licence. `--get` and the first-use download print
it, and warn (without failing) when PiperHub lists none or it is
non-commercial (`NC`) or limited to research or personal use: check it before you publish a video made with that
voice. Text that comes from a catalog or a voice file is shown with control
characters removed.

**Speakers: `@<speaker>`.** A multi-speaker voice takes a speaker after `@`:
`piper:en_US-arctic-medium@slt` or `hub:<slug>@3`. A name is looked up in the
voice's `speaker_id_map` (a name wins over a number that looks the same); a
number is a speaker id below its `num_speakers`. annai passes it to piper as
`--speaker <id>`; without `@`, a multi-speaker voice speaks as speaker 0. An
unknown name or an id out of range is a load error listing the voice's
speakers (up to 20, with the total). `annai voices NAME` lists them. The
speaker is part of the preset string, so changing it means `rebuild`, never
re-record, and the captions are spoken again.

Some community voices claim several speakers in their `.onnx.json` although the
model has only one; piper then fails with `Invalid input name: sid`. annai
catches this at load: it reads the model's input names straight from the
`.onnx` file (a few KB of its protobuf header, no onnxruntime needed) and, when
the json says `num_speakers` is above 1 but the model has no `sid` input, the
load error names the json and tells you to set `"num_speakers": 1` in it. A
model it cannot read this way is not judged.

To download a whole language at once, piper's own downloader prints the full
voice list when run without a name; feed it back to fetch, say, every US
English voice (29 voices, roughly 1.5-2 GB; voices already downloaded are
skipped). The path assumes `uv tool install piper-tts`:

```fish
set P ~/.local/share/uv/tools/piper-tts/bin/python   # bash: P=~/.local/share/uv/tools/piper-tts/bin/python
$P -m piper.download_voices | grep '^en_US' | xargs $P -m piper.download_voices --download-dir ~/.local/share/piper-voices
```

Add `| grep -v -- -low` before `xargs` to skip the low-quality duplicates.

A spoken preset is hashed by its string, the bytes of the voice's
`.onnx.json` and the size of its `.onnx` (not its bytes: hashing a 60 MB model
on every `status` would be slow), never by where the voice is installed, so the
same project builds the same on another machine. Naming another voice, editing
its `.onnx.json`, or replacing its `.onnx` with one of a different size means
`rebuild`, and the spoken captions are made again. A replacement `.onnx` of
exactly the same size, with the same `.onnx.json`, is not noticed: delete
`clips/<name>/voice/` after such a swap.

**The escape hatch: an argv list.** Any other engine, or other flags, go in a
raw argv list, run directly without a shell, once per distinct caption text:

```yaml
audio:
  voice: captions
  tts: [piper, --model, ~/voices/en_US-amy-medium.onnx, --length_scale, "1.1", --output_file, "{out}"]
  # tts: [espeak-ng, -w, "{out}", --stdin]
  # tts: [espeak-ng, -w, "{out}", --, "{text}"]
```

`{out}` (required) is the wav the command must write. `{text}` is the caption
text; without it the text is written to the command's stdin as UTF-8, which is
the safe default: a caption that starts with `-` passed as `{text}` looks like an
option, so when you do use `{text}` put it after `--`. Other `{...}` words are
load errors. A leading `~` in an argument is expanded to your home directory
(no shell does it), and only in the argv as written, never in the caption text.
Line breaks and runs of spaces in a caption collapse to single
spaces, and that is what is spoken. A relative first element such as
`./voices/say.sh` resolves against the directory you run annai from, not the
scenario's. A caption that is only whitespace is not spoken. Each call has 120 s;
a non-zero exit or an empty file fails the build with the last lines of the
command's stderr. Results are cached in `clips/<scenario>/voice/` by the argv (or
the preset) and the text, and pruned after a successful build, so a rebuild with
unchanged captions runs no TTS. For an argv list only the argv is hashed, not
the engine or its model: after upgrading the engine or changing the voice model,
delete `clips/<name>/voice/` (`clips/<name>/<lang>/voice/` with languages) to re-speak everything.

## Devices: phone and tablet scenes

A video can mix desktop, phone and tablet scenes. One key, `device:`, picks per scene
between `desktop` (today's behaviour), `phone` and `tablet`. Phone and tablet are the
touch devices: a touch browser at the device's size (less its status and address bars),
filmed inside a generic device frame, with a tap marker instead of a mouse pointer.

```yaml
device: desktop            # optional default for every scene (also allowed in a base file)
devices:                   # optional tuning of the presets
  phone: { viewport: 390x844 }
  tablet: { viewport: 1180x820 }   # landscape; default 820x1180
scenes:
  overview: { start: /index.html, steps: [...] }
  alerts:
    device: phone
    start: /alerts/
    steps: [...]
  inbox:
    device: phone
    still: screens/inbox.png
  dashboard:
    device: tablet
    start: /dashboard/
    steps: [...]
```

- **Precedence.** `device:` may be set in a base file (via `extends`), the scenario or a
  scene; the most specific wins (base, then scenario, then scene). With no `device:`
  anywhere, nothing changes: same fingerprints, clips and output as before.
- **`devices:`** tunes the presets and accepts only `phone.viewport` (default `390x844`)
  and `tablet.viewport` (default `820x1180`); any other key is an error. The viewport is
  the device's whole screen, bars included (see "Status and address bars" below). Both
  must be even and positive, and tall enough for the bars (at least 94 px on a phone, 90
  on a tablet). The phone must be portrait (width below height); the tablet may be
  portrait or landscape. A base file's and the scenario's `devices:` merge per key, the
  scenario winning. An explicit `device: desktop`, or a `devices:` block with no touch
  scene, changes nothing.
- **`desktop`** is the scenario's `viewport` and `style.frame` exactly as before. The
  canvas, captions and cards stay tied to the scenario `viewport` and `output.size`; cards
  ignore `device:`. For a portrait video, set `output.size` or `aspect` as usual.
- **Emulation and user agents.** A touch scene gets its own browser context: the page
  viewport (the screen less its bars) on a screen of the device's size, touch on, mobile viewport handling, and a generic Chrome user agent (the phone's
  carries the `Mobile` token, the tablet's does not, so sites serve their tablet layout).
  `output.scale` sets the pixel density as for any scene. An `auth` hook runs in every
  scene's own context, touch included, and its cookies are added there, so they sign the
  user in on every device.
- **Touch model.** On a touch scene `click` is a tap and shows the tap marker. `fill` and
  `select` work as usual and also show the dot on the field. `hover` stays a hover, with no
  dot. `drag` uses mouse events, as on the desktop.
- **Tap marker and `style.cursor`.** The cursor is a dot that appears where a tap lands,
  presses and fades; no pointer travels between taps. The click ripple
  (`cursor.ripple`, `ripple_color`) plays on each tap. On touch scenes `cursor.style` is
  ignored (the dot is the cursor) and `cursor.size` scales the dot. Desktop scenes keep
  their cursor settings. Hooks can read `ctx.device` and `ctx.touch`, and on touch
  `ctx.click` taps.
- **Frames.** `phone` and `tablet` are generic, unbranded frames: a rounded body, a slim
  bezel, a camera dot centred on the top bezel and a 1 px rim around the body (light on a
  dark body, dark on a light one) so it stands off any background. The bezel is 2.5% of
  the screen's short side on a phone and 3.5% on a tablet; the body's corners are 10% of
  its short side on a phone and 7% on a tablet, and the screen's corners follow them. These
  scale with the device on the canvas, never with `frame.radius`. The frames are chosen only by
  `device:` (writing `phone` as `style.frame.window` is an error). The device is fitted
  inside the canvas minus `frame.padding` (default 48) and centred, so portrait and
  landscape outputs both work, with no cropping. `frame.theme` (`dark` or `light`) sets the
  body colour; `background` (default `#64748b`), `padding` and `shadow` apply as for any
  frame; `title` and `radius` do not. Zoom,
  highlight, spotlight and blur act inside the page. A captioned phone scene puts its
  caption beside the phone, at the lower left; a captioned tablet is fitted
  above (or below) the caption band. See [Captions](#captions).
- **Status and address bars.** Every phone and tablet scene has a status bar at the top of
  the screen (28 CSS px on a phone, 24 on a tablet): `9:41` at the left, signal, Wi-Fi and
  battery at the right, dark on light or white on near-black by `frame.theme` (an SMS scene
  sets its own colours, see below). The clock and icons are inset from the screen's sides by the screen's corner radius or 5% of its width,
  whichever is larger, so they clear the rounded corners. A web scene
  adds a 44 px address bar under it: a rounded pill with a lock and the host only, no path.
  The host follows the desktop frame's rules: `frame.host` replaces `base_url`'s host,
  a `go` to another site shows that site, a fixed-text `url:` is shown as written, and
  `url: false` hides the address bar and gives its height to the page. An email scene has
  its header strip under the status bar; an HTML or SVG still and an SMS scene (see "SMS
  scenes" below) the status bar only; an image still (`.png`, `.jpg`, ...) no bars at all, since a phone screenshot has its own.
- **Which page size the site sees.** The page is the screen less the bars above it. With
  the default phone (390x844) a web scene's page is 390x772 (390x816 with `url: false`),
  an email body 390x752 and an HTML still 390x816; on the default tablet (820x1180) a web
  page is 820x1112. `window.innerHeight` reports that height and `screen.height` the
  screen's. Changing the bars' size (a device viewport, or `url: false`) re-records the
  touch web scenes it affects; desktop scenes never change.
- **Image stills.** A `.png`, `.jpg` or `.webp` still on a touch device sets the screen's
  shape: the device is built around the image's own aspect ratio, and the image fills the
  whole screen with no bars. For a sharp result the
  image should be at least as tall as the device's screen on the canvas: about 900 px for
  1080p and 1800 px for 4K. A phone screenshot such as 1080x2400 is plenty. HTML and SVG
  stills on a touch device render without mobile emulation, at the screen size less the
  status bar.
- **Your site needs a viewport meta tag** for its phone layout:
  `<meta name="viewport" content="width=device-width">`. Without it a phone shows the
  desktop layout, squeezed.

A video's scenes may change frame freely; each scene is staged with its own geometry and
the scene fade covers the change.

## Email scenes

A still is an email scene when it has an `email:` key or its `still:` is a `.eml` file.
`email:` is allowed only on still scenes.

```yaml
scenes:
  reminder:
    still: emails/reminder.html
    email: { from: "Taskboard <noreply@taskboard.app>", to: sam@example.com,
             subject: "3 tasks are overdue", date: "Mon 8:02 AM" }
  overdue:
    device: phone
    still: emails/overdue.eml
```

- `email:` takes `from`, `to`, `subject` and `date`, all optional strings (each may be a
  per-language set); one you leave out is not shown. The date is shown as written.
- A `.eml` still is read with Python's standard `email` package. Its From, To, Subject and
  Date headers fill the header, and the scene's `email:` keys override them. The body is
  the `text/html` part, else the `text/plain` part escaped and wrapped to keep its line
  breaks. `cid:` inline images are resolved from the message's parts. Attachments are not
  shown.
- **Desktop look.** An email scene is drawn in a mail window whatever `style.frame.window`
  is: rounded, no traffic lights or address bar, the subject in the title bar, then a
  header with the sender (name in bold), To and Date, a divider and the body. It uses the
  frame's `background`, `padding`, `theme`, `radius` and `shadow` (with the window defaults,
  padding 48 and `#64748b`, when they are not set). A header line left out is not drawn,
  and the header block shrinks to the lines it has.
- **Touch look.** On `device: phone` or `tablet` the header is a compact 64 px strip
  under the device's status bar: the subject in bold, then sender and date on one line.
  The body renders at the screen less both (390x752 on the default phone). It does not
  scroll; it is a still.
- **Safety and offline rendering.** Email HTML renders with JavaScript off and nothing is
  fetched from the network. The top frame loads the still once, and every other
  navigation, a refresh of the still included, is ignored. `data:` URLs load. For `.html` stills only images, stylesheets and fonts
  inside the still's own folder load; frames, `<object>`/`<embed>` and directory listings
  are blocked. Remote loads are blocked, so a remote image shows broken: inline it
  (a `data:` URL) or, in an `.eml`, use `cid:`. `blur:` still applies whatever the
  email's markup or CSP says, unless an element's own `style` attribute sets `filter`
  with `!important` (as in any HTML still). Each email render has a 15 s limit; a timeout,
  or any other browser error, names the scene, and nothing is cached.
- Not shown: attachments, threads, reply UI and mail-client branding.

## SMS scenes

A scene with an `sms:` key shows a phone messaging screen drawn from the YAML alone: no
screenshot, nothing recorded.

```yaml
text_alert:
  device: phone
  sms:
    look: android                # optional: android (default) or ios
    name: Taskboard              # required: the contact shown in the app bar
    time: "Today 8:02 AM"        # optional: the separator above the first message
    accent: "#0f9d76"            # optional: app bar and outgoing bubbles
    placeholder: "Text message"  # optional: composer hint
    messages:                    # required, at least one
      - them: "3 tasks are overdue: ..."
      - me: "Snooze the domain one to Friday"
  caption: "A text message tells you when tasks are overdue."
  hold: 3s
```

| Key | Default | |
|---|---|---|
| `look` | `android` | `android` or `ios` |
| `name` | required | the contact, in the app bar (iOS: under the avatar) |
| `time` | none | the separator above the first message; none when left out |
| `accent` | Android: the scenario's `style.accent` when it is a hex colour, else `#0f9d76`; iOS: `#0a84ff` | a `#rgb` or `#rrggbb` colour: the app bar (iOS: the avatar, the chevron and the send button) and your bubbles |
| `placeholder` | `Text message` (iOS: `Text Message`) | the composer's hint |
| `messages` | required | a list, each `them: text` (left, grey) or `me: text` (right, accent) |

- **Where.** An SMS scene needs `device: phone` or `tablet`, from the scene, the scenario
  or a base file; anything else is an error naming the scene.
- **A scene kind of its own.** `sms:` cannot be combined with `still`, `steps`, `start`,
  `setup` or `email`. It takes `caption`, `hold`, `voice`, `style` and `device`. Like a
  still, it shows for `hold` (default `timing.still_hold`, 3 s), which must be above 0.
  Unknown keys under `sms:` are errors, and so is `delivered` (there is no delivery
  receipt).
- **Errors.** Each names the scene, for example `scene 'text_alert': key 'sms.name' is
  required`. The others: an empty `name`; a `look` other than `android` or `ios`; an
  `accent` that is not `#rgb` or `#rrggbb` (named colours and `rgb()` are refused); a
  missing or empty `messages` list; a message that is not one `them:` or `me:` key with a
  text (`sms message 3: must be one key, them or me, with a text`) or whose text is blank;
  a non-text `name`, `time` or `placeholder`; and `sms:` combined with one of the keys above.
  A `null` value counts as not set, so `time: null` shows no separator.
- **Text.** Numbers become text, so quote a time such as `"8:02"`, which YAML would read
  as a number. Every text may be a per-language set, like a caption. Right-to-left text
  (Arabic, Hebrew) reads in its own direction, in a bubble on its sender's side. Markup in
  any text is shown as written, never parsed.
- **The screen.** It is the device screen under the status bar; on the Android look the
  status bar takes the accent 15% darker with white clock and icons. Messages from the same
  side group with tighter spacing. A conversation that fits starts at the top, under the app
  bar; one taller than the screen keeps the newest
  messages and the composer in view, and the oldest are cut off under the app bar. On a
  tablet the same layout spans the wider screen. Bubbles
  wrap at about 74% of a phone's width (60% on a tablet), long words and URLs included,
  and keep their line breaks (runs of spaces collapse to one); a bubble that wraps is as
  wide as its longest line.
- **The `ios` look.** An iMessage-like thread: a pale header in one band with the status
  bar, a back chevron, a round avatar with the name's initial on the accent and the name
  centred under it, no call or menu icons; grey incoming and accent outgoing bubbles, with
  a tail on the last bubble of each group; a rounded field with a round accent send arrow
  inside its right end. The default accent is the iOS blue `#0a84ff`: the scenario's
  `style.accent` is not used (set `sms.accent` to change it). The placeholder defaults to
  `Text Message`. The status bar stays light with dark clock and icons whatever
  `frame.theme` is.
- **Languages.** The default placeholder is English whatever the language. When the
  scenario lists `languages:`, give `placeholder` a per-language set:

  ```yaml
  placeholder: {en-us: "Text message", es-us: "Mensaje de texto"}
  ```
- **Rendering.** The screen is rendered offline with JavaScript off, like an email still;
  it loads nothing (the icons are inline SVG) and `blur:` does not apply (every text on it
  is your own). Nothing is recorded: an edit to `sms:` shows `rebuild` in `annai status`,
  never `stale` or `missing`.
- **Not shown:** animation (bubbles appearing, a typing indicator), images, reactions, read
  or delivery receipts and group chats. The screen is a still.

## Languages

One scenario file can film the same tour in several languages: captions, cards
and the spoken voice in each language, and the app itself in that language
wherever it translates itself. The translations sit inline, next to the text
they translate.

```yaml
languages: [en-us, es-us]
audio:
  tts:
    en-us: hub:hfc-male-english-us-medium
    es-us: hub:claude-mexican-spanish-high-piper-voices
scenes:
  overview:
    steps:
      - caption:
          en-us: "My tasks lists everything assigned to you."
          es-us: "Mis tareas muestra todo lo que tienes asignado."
```

A complete two-language scenario is in `examples/demo/languages.yaml`.

- `languages:` is a list of BCP 47 tags, matched case-insensitively (`en-us` is
  `en-US`). There is no primary language: every command covers every listed
  language, and list order is only the order they are processed and reported
  in. Duplicates are an error. Quote tags YAML would read as something else
  (`'no'` for Norwegian). Without `languages:` nothing changes: one video, the
  same paths, outputs and fingerprints as before.
- A per-language set is a mapping whose keys are every listed language. The keys
  must be the full tags exactly as listed in `languages:` (`en-us`, not `en`).
  A set with some of the languages, or with extra keys beside them, is an error
  naming its YAML path (for example `scenes.overview.steps[0].caption: no value
  for es-us`). A set cannot nest inside another set, and a set in a scenario
  without `languages:` is an error.
- A set can stand in for any value, at any depth, in the scenario and in base
  files: captions, card text, `title`, `audio` settings and `tts:` argv lists,
  `hold:` and other durations, locators and their fields, `fill` values, and
  `go` / `start` paths. Each language gets the same pass of validation as a
  plain value.
- The browser is started with that language as its locale, so a site that
  honours `Accept-Language` or `navigator.language` is filmed translated. A site
  that ignores them is filmed as it is.
- Outputs are `out/<name>.<lang>.<ext>` and `out/<name>.<lang>.json` (for
  example `out/tour.es-us.mp4`), with the tag in lower case. Clips live under
  `clips/<name>/<lang>/`.
- `record`, `build` and `status` run every language; `record` and `status` print
  one block per language. `--lang es-us` (repeatable) runs only the ones you name; a tag the
  scenario does not list is a usage error. A failure in one language stops the
  command with exit 1, and languages already finished keep their outputs. A
  scenario error in any language exits 2 before anything runs.
- Staleness is per language: editing the Spanish caption or Spanish voice
  rebuilds Spanish only, and editing a Spanish locator re-records Spanish only.
- Each language's captions are spoken by its own `tts:`. A voice that runs long
  in one language is fixed with a per-language `hold:`.
- Use full tags when a bare one is also a scenario key: Tongan `to` clashes with
  `drag: {to: ...}` and fails to load, so write `to-TO`.
- Hooks see the language as `ctx.lang` and `ANNAI_LANG` (see [Hooks](#hooks)).

Non-Latin scripts: captions and cards are drawn by Chromium with the default
font stack (Inter, Helvetica Neue, Arial, sans-serif), and Chromium falls back
to whatever font the machine has for a character that stack lacks. CJK, Arabic
and Devanagari render when a font for the script is installed; without one,
expect empty boxes (not tested). Install a font for each script on the machine
that runs `annai build`, or name one for that language with a set under
`style:`, for example `style: {caption_font: {en-us: Inter, ja-jp: Noto Sans JP}}`.
The caption and card pages set no `lang` attribute, so characters shared by
Chinese, Japanese and Korean may be drawn with another language's regional
glyph forms. Right-to-left layout is not supported: Arabic text is shaped
correctly, but boxes, cards and captions are not mirrored. A caption beside a phone aligns
its lines to the start of its own direction, though its box stays at the left; SMS
bubbles, names and the composer hint follow their text's direction too (see
[SMS scenes](#sms-scenes)).

Prefer finding elements by css or a test id (`css: "[data-testid=add-task]"`)
over their visible text (`role` with `name`, or `text`). Text lookups break when
the site is translated, and every one then needs a per-language set. Keep text
lookups for sites that are only filmed in one language.

## Hooks

Hooks are Python files loaded by path.

| Where | File defines | Runs |
| --- | --- | --- |
| scene `setup:` | `def setup(ctx)` | before the scene starts, not filmed (trimmed off) |
| step `run:` | `def step(page, ctx)` | during recording, as a step |
| `auth.hook` | `def cookies(ctx) -> list[dict]` | before each scene, not filmed (like `setup`); the returned Playwright cookie dicts are added to the context. No hook, no cookies |

`ctx` gives hooks the same helpers the verbs use:

- attributes: `ctx.page`, `ctx.scenario`, `ctx.scene`, `ctx.base_url`, `ctx.lang`,
  `ctx.device` (`"desktop"`, `"phone"` or `"tablet"`), `ctx.touch` (true on a phone or
  tablet, where `ctx.click` taps), `ctx.timing` (the scene's resolved `timing` block)
- `ctx.lang` is the language being recorded as a canonical tag (`"es-US"`), or
  `None` when the scenario has no `languages:`. `ANNAI_LANG` holds the same tag
  in the environment while a hook runs, for any process the hook starts.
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
  their captions), `hold`s, viewport, `blur`, a touch scene's `device:` and its page
  viewport (the device viewport less its bars), base URL, and the contents of its
  `setup`, `run` and auth hook files. It is stored in the sidecar, with an id
  for the take (each recording gets a new one).
- the compose fingerprint covers what the build draws: caption text, the
  style (caption font, accent), a card's text, style and files (logo, background image,
  `html:` card file, card template), a still's file, hold and caption (and `blur`, for
  HTML/SVG stills), a still's device and an email scene's header fields and `.eml`
  contents, an SMS scene's `sms:` keys, a touch scene's device, screen size and bars,
  whether a framed scene is captioned (so it is laid out around its caption: hook captions
  count), and the built-in page templates (changing `mail.html`, `device.html` or
  `sms.html` is compose-side: it rebuilds). It is stored in the manifest, with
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

A scene's `device:` and its page viewport (the device viewport less its status and
address bars) are record-side: switching one scene's device, or changing a device
viewport, marks that scene `stale` and re-records it only. The device on a still, an
email scene's header and everything under `sms:` are compose-side (`rebuild`). Adding a
touch scene to a video may rebuild its desktop scenes (compose side only, never a
re-record). Giving a framed scene its first caption, or removing its last, rebuilds it
(its frame moves or shrinks), never re-records it.

Editing only caption text (a step `caption:`, a scene `caption:`, a style
colour) gives `rebuild`, never `stale`. Cards, stills and SMS scenes are never `missing`
or `stale`.

Customization keys sort the same way. These are record-side and give `stale`
when changed: `timing.glide_speed`, `glide_min`, `glide_max`, `click_pause`,
`scroll_pause`, `settle`, `drag_pause`, `step_hold`; `output.scale`; and
`style.caption.position` (only for a scene with a `highlight` or `run` step or a
`setup`). Everything else gives `rebuild`: the rest of `timing`, `output.size`,
`aspect`, `formats`, `gif_width`, `gif_fps`, all of `audio`, and
`style.caption`, `cursor`, `highlight`, `zoom` and `frame`, except that
`frame.url: false` makes phone and tablet web scenes `stale` (it removes their address
bar, so their page is taller). So are a step's
`zoom:` key and a scene or card `voice:`. A standalone `- zoom:` step is a new
step, so adding one is `stale`, like adding a caption step. Writing a key at its
default changes nothing. `rebuild` is also shown when a listed output file is
missing.

Changes to the app being recorded (its own pages, scripts and styles) do not
change a scene's status; only the scenario, its base files and the hook, still and
logo files it references do (filmed inputs make a scene stale, the rest rebuild). Re-record by name after changing the app; the new take shows `rebuild` until the next build.

A scenario with `languages:` keeps all of this per language: clips, sidecars,
fingerprints, voice cache, render cache and status live under
`clips/<scenario>/<lang>/`, so editing one language never touches another's.

Rendered captions, cards and stills are cached as PNGs in
`clips/<scenario>/render/`, keyed by a hash of their content, so a rebuild with
unchanged captions does not start Chromium. A successful build removes the PNGs it
did not use. A failed scene keeps its previous
good clip and writes `clips/<scenario>/<scene>.fail.png`. The build trims off
setup and the page load before each scene starts, and fades scenes in and out
itself.

## Limitations

- In an unframed scene the caption bar is drawn over the bottom of the video and can
  cover the bottom of the page. `highlight` scrolls its target clear of the bar. Framed
  scenes keep a one-line caption clear of the frame; a caption of two or more lines
  may still overlap a tablet, desktop or mail frame a little.
- Waits outside `ctx` (raw `page.wait_for_timeout` and friends) freeze the
  highlight ring at its last box.
- Blur is the one thing annai injects into recorded pages (a `<style>` element
  with id `annai-blur`). Everything else is added at build.
- The build re-encodes the whole video every time (roughly 2x realtime).
- The address bar in a frame (desktop or device) follows `start` and `go` steps only: a
  page a click navigated to is not seen, so the URL stays as it was.
- Clips recorded before focus boxes existed zoom to a fixed scale at the click
  or cursor position instead of fitting the element. Re-record to fix it.
- A voice that outruns its scene freezes the picture (see
  [Audio and voice](#audio-and-voice)); add a `hold:` and re-record for a live one.
- `webm` and `gif` are transcoded from the finished mp4, not encoded from the
  frames, and `--max-size` applies to the mp4 only.
- `output.scale: 2` roughly quadruples the pixels to decode, so a build is
  slower, and recording at 2x on a slow or busy machine may drop frames
  (Playwright repeats them).
- In scenes that are staged (a frame, a resized canvas or a moving camera) captions
  stack above the cursor; in pass-through scenes they are drawn below it (D10).
- No landscape phones and no device variants (iPhone, Pixel, notch styles); the tablet may
  be landscape. The status bar always shows `9:41` and full signal.
- A very long caption beside a phone wraps into a tall box that can run off the canvas;
  keep phone captions short.
- `highlight` keeps a 140 px band clear at the bottom (or top) of a phone's page although the
  phone's caption sits beside it.
- SMS scenes are a still screen: no animation, images, reactions, receipts or group chats.
- `drag` on a touch device uses mouse events, not touch events.
- Email scenes do not show attachments, threads or reply UI, and have no Gmail or
  Outlook look.
- 4k output is slow: expect several times the build time of 1080p.
- Remote URLs in a `caption_template`, `card_template` or HTML stills are neither
  offline nor tracked.

# Scenario format reference

This is the normative reference for annai's scenario and site files, hooks,
recording, cache and build. It describes what the code does; where another
page of these docs says something different, this page wins (and the code
wins over this page). The guides cover the same ground with more examples:
start with [Scenarios and steps](../guides/scenarios-and-steps.md) if you are
new.

The key words MUST, MUST NOT, REQUIRED, SHOULD, SHOULD NOT and MAY are used as
in RFC 2119. "Error at load" means `annai` exits 2 before opening a browser
(§10.1). "Error at record" means the scene fails with a `RecordError` (§10.2).
"Error at build" means `annai build` fails with a `BuildError` and exits 1
(§10.3).

Overlay behaviour (cursor, captions, highlight ring, click ripple, fades) is
described by what you see in the video and when. annai records each page
clean, logs a timeline of what the overlay should show (§11.2), and the build
draws the overlay over the clip with MoviePy (§11.6). Nothing but the blur
style (§7.4) is added to a recorded page. The overlay's remaining limits are
collected in §12.

---

## 1. Scope, terms, file discovery

### 1.1 Scope

This document covers:

- the scenario file;
- the site file;
- the Python hook interface;
- the recording semantics of every step, and the overlay the build draws;
- the clip cache, the timeline and the build manifest;
- the build;
- the CLI's error and exit behaviour.

### 1.2 Terms

| Term | Meaning |
| --- | --- |
| scenario | A YAML file describing one video. Its file stem (`tour` for `tour.yaml`) is the *scenario name*. |
| scenario dir | The directory that holds the scenario file, after symlinks are resolved. Called `root` in the code. |
| site | A YAML file (`sites/<name>.yaml`) holding site-specific settings: base URL, auth hook, browser, style, blur. |
| scene | One named unit of the video. Each steps scene is recorded to its own clip, in a fresh browser and context. Cards and stills are not recorded; the build renders them. |
| step | One action inside a scene. |
| verb | The key that says what a step does (`click`, `go`, …). |
| modifier | `caption:` or `hold:` added to a step that has a verb. |
| locator | A description of which element on the page to act on (§5). |
| recorded scene | A scene with steps. Only these are filmed. |
| clip | The recorded video of one steps scene: `clips/<scenario>/<scene>.webm`. It holds the clean page only, no overlay. |
| timeline | The JSON log written with a clip: step start times, pointer samples, clicks, highlight boxes, hook captions, and the scene's `start` and `end` (§11.2). |
| sidecar | The JSON file next to a clip that records its fingerprint and take (§11.3). |
| take | One recording of a scene. Each take gets a fresh id in its sidecar, so a re-record with unchanged inputs is still a different take. |
| manifest | `out/<scenario>.json`, written by a successful build: what the mp4 was made of (§11.4). |
| card | A full-screen title page, the reserved scene `_intro` or `_outro`, rendered at build (§9). |
| still | A scene that shows one image or local HTML file instead of running steps, rendered at build. |
| hook | A Python file loaded by path that defines `setup`, `step` or `cookies` (§8). |
| scene start | The first filmed moment of a recorded scene (timeline `start`): when the `start:` page has loaded, or just before the first step (§3.3). The build cuts everything before it. |
| scene end | The timeline `end`: after the last step, the scene `hold`, a settle pause and the fade-out time (§3.5). The build cuts everything after it. |

### 1.3 File discovery

- The scenario path is given on the command line. It is resolved to an
  absolute path, with symlinks resolved. The scenario dir is its parent.
- The site file MUST be at `<scenario dir>/sites/<site>.yaml`, where `<site>`
  is the value of the scenario's `site` key, converted with `str()`. No `~`
  expansion is applied. The value is not otherwise checked (§13).
- Clips, timelines, sidecars and the render cache go in
  `<scenario dir>/clips/<scenario name>/`. The video goes to
  `<scenario dir>/out/<scenario name>.mp4`, with its manifest
  `out/<scenario name>.json`. Both directories are created when needed
  (§11.1).
- The working directory does not matter. No path depends on it.

### 1.4 Path resolution

Every key that names a file is resolved in the same way, from a base
directory:

1. Convert the value with `str()`.
2. Expand `~` and `~user`.
3. Join it to the base directory. An absolute path stays as it is.
4. Resolve it to an absolute path, normalising `..` and following symlinks.

Some paths MUST exist when the file is loaded; a missing one is an error at
load that names the key (`key '<k>': file not found: <path>`). The others are
not checked at load: a missing one is an error at record when it is used, and
is fingerprinted as "missing" (§11.3).

| Key | File | Base directory | Checked at load |
| --- | --- | --- | --- |
| scene `setup` | scenario | scenario dir | no |
| scene `still` | scenario | scenario dir | yes |
| step `run` | scenario | scenario dir | no |
| `style.logo`, `style.card_template` | scenario | scenario dir | yes |
| card `logo`, `html`, image `background` | scenario | scenario dir | yes |
| `auth.hook` | site | site file's dir (`<scenario dir>/sites`) | no |
| `browser.executable` | site | site file's dir (a bare name like `chromium` becomes `<sites>/chromium`; `PATH` is not searched) | no |
| `style.logo`, `style.card_template` | site | site file's dir | yes |

A file checked at load can still disappear before the build reads it; that
is an error at build (§10.3).

`start` and `go` take URLs, not file paths (§4.3.1). `screenshot` takes a
name, not a path (§4.3.12).

---

## 2. Scenario file

The file MUST be YAML (it is parsed with `yaml.safe_load`) with a mapping at
the top level. If the same key appears twice in a mapping, the YAML parser
keeps the last value and gives no error (§13).

### 2.1 Top-level keys

The only allowed top-level keys are those below. Any other key is an error
at load: `scenario <path>: unknown key '<k>'`. When there are several unknown
keys, only the first in sorted order is reported.

| Key | Type | Req. | Default | Validation | Meaning |
| --- | --- | --- | --- | --- | --- |
| `site` | scalar | REQUIRED | – | MUST be truthy, else `missing key 'site'`. The site file must load (§7). | Name of the site file, `sites/<site>.yaml`. |
| `scenes` | mapping | REQUIRED | – | Non-empty mapping, else `missing key 'scenes' (expected a mapping of scenes)`. | Scenes in build order (§2.3, §3). |
| `title` | string \| null | optional | null | Must be a string. | Stored, but not used anywhere: not in cards, metadata or the fingerprint (§13). |
| `viewport` | string | optional | `1920x1080` | §2.2 | Browser viewport, clip size and output video size. |
| `intro` | mapping \| null | optional | null | Card schema (§9) | Adds the reserved scene `_intro`. |
| `outro` | mapping \| null | optional | null | Card schema (§9) | Adds the reserved scene `_outro`. |
| `blur` | list of strings \| null | optional | `[]` | Must be a list of strings. The selectors themselves are not checked. | CSS selectors to blur, added to the site's `blur` (§7.4). |
| `style` | mapping \| null | optional | none | Same keys and rules as the site `style` (§7.4); paths resolve against the scenario dir. Not a mapping: `scenario <path>: 'style' must be a mapping`. Unknown key: `scenario <path>: unknown key 'style.<k>'`. Other errors are prefixed `style: `. | Overrides the site's style key by key (§7.5). |

Keys are checked in this order, and the first failure is reported:

1. unknown top-level keys;
2. `site`;
3. the site file (all of §7);
4. `style`;
5. `intro`, then `outro`;
6. `scenes` and each scene in file order;
7. `viewport`, then `title` and `blur`.

### 2.2 `viewport`

- The value MUST match `^\s*(\d+)\s*x\s*(\d+)\s*$` after `str()`. The
  separator is a lowercase `x` only. Otherwise the error is
  `viewport: expected WIDTHxHEIGHT, got <value>`.
- Width and height MUST both be positive and even (needed for H.264 yuv420p).
  Otherwise the error is
  `viewport: width and height must be positive even numbers (H.264 yuv420p), got WxH`.
- If the key is present with a null value, the error is `expected WIDTHxHEIGHT`.

### 2.3 Scene names and order

- A scene name is the mapping key converted with `str()` (so YAML `1:`
  becomes `"1"`). It MUST fully match `[A-Za-z0-9_][A-Za-z0-9_.-]*` (ASCII
  only; it cannot start with `.` or `-`). Otherwise the error is
  `scene '<n>': invalid name (...)`.
- `_intro` and `_outro` are reserved. Using either as a key in `scenes` is an
  error: `scene '<n>': name is reserved`. Other names that start with `_` are
  allowed.
- Scene order is the order of keys in the file. The full order is `_intro`
  (if `intro` is set), then the scenes in file order, then `_outro` (if
  `outro` is set). This order is used by `status`, by `record` when no scenes
  are named, and by `build`.

---

## 3. Scene

Each value under `scenes` MUST be a mapping, else
`scene '<n>': must be a mapping`. The allowed keys are listed below. Any
other key gives `scene '<n>': unknown key '<k>'`.

| Key | Type | Default | Applies to | Meaning |
| --- | --- | --- | --- | --- |
| `steps` | list of step mappings | – | steps scenes | The steps (§4). |
| `still` | path | – | still scenes | Image, `.svg`, or `.html`/`.htm` file shown full screen. Resolved against the scenario dir; MUST exist at load. |
| `start` | string | null | steps scenes | First page to load (§3.3). An empty string means no start page. An error at load on a still scene. |
| `setup` | path | null | steps scenes | Hook file defining `setup(ctx)` (§3.4, §8). An error at load on a still scene. |
| `caption` | string \| null | null | both | Steps scene: the opening caption, shown from the scene start until a step replaces or clears it. Still scene: the caption shown for the whole still. |
| `hold` | duration | none (steps), 3.0 s `DEFAULT_HOLD` (still) | both | Steps scene: a pause after the last step, before the scene ends (§3.5). Still scene: how long the still is shown; MUST be greater than 0. |

### 3.1 Still or steps, never both

These checks use truthiness, so `still: ""` and `steps: []` count as absent.
They run in this order:

- If both are present: `scene '<n>': cannot have both 'still' and 'steps'`.
- If neither is present: `scene '<n>': needs either 'still' or 'steps'`.
- If `steps` is present but is not a list: `scene '<n>': 'steps' must be a list`.
- `start` or `setup` on a still scene: `scene '<n>': 'start' is not allowed
  on a still scene` (or `'setup'`).
- A non-string `caption`: `scene '<n>': key 'caption': must be a string`.
- An invalid `hold`: `scene '<n>': key 'hold': invalid duration: <v>`.
- A still `hold` of 0: `scene '<n>': key 'hold': must be greater than 0 on a
  still, got <v>`. On a steps scene `hold: 0` is allowed (no pause).
- A missing still file: `scene '<n>': key 'still': file not found: <path>`;
  a non-string `still`: `scene '<n>': key 'still': must be a file path`.
- A non-string `start` is an error at load. The message is pydantic's raw
  multi-line text, prefixed with `scene '<n>':` (§13).

### 3.2 Still scenes

Still scenes are not recorded. `annai record` skips them (§10.4), and the
build turns each into an image clip (§11.6):

- If the `still` path ends in `.html` or `.htm` (case-insensitive), headless
  Chromium opens it as a `file://` URL, waits for its `load` event and
  screenshots the viewport. The relative resources it uses (CSS, images) load
  relative to the file. Its bytes and path are tracked; the resources it
  loads are not (§11.3).
- An `.svg` file is embedded as a data URI (`image/svg+xml`) in a black page,
  scaled to fit the viewport (`object-fit: contain`), and screenshotted by
  Chromium.
- Any other file is a raster image (PNG, JPEG, GIF, WebP, anything Pillow
  opens). Pillow scales it to fit the viewport, keeping its aspect ratio, and
  centres it on black. No browser is used.
- Blur selectors (§7.4) apply to HTML and SVG stills, not to raster images.
- What you see: the still fades in from black over 0.4 s and out over the
  last 0.4 s. If the scene has a `caption`, it is shown for the whole still
  (with the caption's own 0.15 s fade). The clip lasts `hold` (default
  3.0 s), fades included.
- A still that cannot be rendered at build (file gone or unreadable) is an
  error at build.

### 3.3 Start page

- If `start` is non-empty, annai first navigates to `ctx.url(start)` (§4.3.1)
  and waits for the `load` event. That moment is the scene start: the video
  is cut there and fades in from black over 0.4 s. annai then waits `SETTLE`
  = 0.5 s and runs the steps. A failure here is reported in phase `start`.
- If there is no `start`:
  - If the first step is `go`, that step marks the scene start in the same
    way, after its page has loaded, and waits `SETTLE`.
  - Otherwise the scene starts on whatever page is showing (a blank page, or
    the page `setup` left) just before the first step runs. There is no
    `SETTLE` wait in this case.
- Everything before the scene start (annai's blank lead-in, the auth hook,
  setup, the start page loading) is in the clip but cut by the build.

### 3.4 Setup

- `setup` runs after the auth hook (§7.3) and before the start page, in the
  same browser context and page as the filmed part.
- It is not filmed: it runs before the scene start, so the build cuts it.
  `ctx.go` inside setup navigates but does not mark the scene start or wait
  `SETTLE`.
- Browser state carries over into the filmed part: cookies, storage, server
  side effects, and the current page (which is what you see if there is no
  `start`).
- The pointer position carries over: if setup moved the pointer, the cursor
  is drawn there from the scene start.
- Captions and highlights do not carry over. They are not logged during
  setup (`ctx.highlight` still scrolls the element, but no ring is kept).
  Clicks made during setup show no ripple.
- `setup` runs only for steps scenes.

### 3.5 Scene end (steps scenes)

After the last step, a recorded scene ends like this:

1. If the scene start was never marked, it is marked now.
2. Wait for the scene's `hold`, if any. A failure here is reported in phase
   `hold`.
3. Wait `SETTLE` + fade = 0.9 s, sampling any open highlight.
4. Mark the scene end. Any open highlight ends here.

The build cuts the clip at the scene end and fades it out over its last
0.4 s, so the page is still for 0.5 s and then fades to black. Every scene
(recorded, card or still) fades in from black and out to black; the build
adds no other transitions. A failure here is reported in phase `finish`.

### 3.6 Recording environment (per scene)

Every steps scene runs in its own environment:

- A fresh headless Chromium browser and context. The executable is chosen as
  in §7.2.
- Viewport set to the scenario's `viewport`, with `device_scale_factor` 1.
  The video is recorded at the same size.
- Default timeout for actions, locators and waits: `STEP_TIMEOUT_MS` =
  10 000 ms.
- Navigation timeout: `max(NAV_TIMEOUT_MS, STEP_TIMEOUT_MS)` = 30 000 ms.
- Blur selectors applied to every document (§7.4). This is the only init
  script; if there are no selectors, none is added.
- **Video origin.** Playwright's video starts at its first screencast frame,
  and Chromium only sends a frame when something repaints. Right after the
  page opens, annai starts the timeline clock, then repaints its own blank
  `about:blank` lead-in document (alternating `#fff` and `#fefefe`) every
  40 ms until the first frame arrives, for at most 2 s. A one-frame
  screencast client reads that frame's timestamp, and the saved timeline is
  shifted so that t = 0 is the video's first frame. If no frame ever arrives
  the shift is 0. This needs Playwright 1.61 or newer (§11.7).

Phases run in this order: `browser` (launch, context set-up, the lead-in),
`auth`, `setup`, `start`, the steps, `hold` (the scene `hold`), `finish`,
then `save`.

### 3.7 Timing model (informative)

Every duration in this document is a minimum. Real time also includes page
loads, Playwright's auto-waiting and browser latency. Waits made through
`ctx` (holds, glides, pauses) run in ticks of 40 ms on the wall clock, so a
hold is rounded up to a whole number of ticks. The only things that set exact
timing are the constants below and the user's `hold` values.

| Constant | Value | Where it is used |
| --- | --- | --- |
| `STEP_TIMEOUT_MS` | 10 000 ms | default wait for any element or action |
| `NAV_TIMEOUT_MS` | 30 000 ms | navigation timeout (the larger of this and `STEP_TIMEOUT_MS` applies) |
| `TICK` | 0.04 s | one frame; one pointer move or highlight sample per tick |
| `GLIDE_SPEED` | 1600 px/s | glide duration = distance / speed … |
| `GLIDE_MIN`, `GLIDE_MAX` | 0.2 s, 0.7 s | … clamped to this range (§4.3.2) |
| `CLICK_PAUSE` | 0.4 s | pause between arriving on an element and clicking it |
| `SCROLL_PAUSE` | 1.2 s | wait after a smooth scroll |
| `SETTLE` | 0.5 s | after the scene start (start page or first `go`), and before the fade-out |
| `FADE` | 0.4 s | every scene's fade-in and fade-out, drawn by the build |
| `CAPTION_FADE` | 0.15 s | caption fade-in and fade-out (at most half the caption's span) |
| `RIPPLE` | 0.35 s | click ripple, 4 frames |
| `DEFAULT_HOLD` | 3.0 s | default still hold |
| `CARD_HOLD` | 3.0 s | default card hold |
| `CAPTION_CLEARANCE` | 140 px | bottom band treated as hidden behind the caption bar (§4.3.9) |
| `FPS` | 25 | output frame rate |
| drag release pause | 0.2 s | between reaching the drop point and releasing |
| lead-in limit | 2 s | longest wait for the video's first frame (§3.6) |

---

## 4. Steps

### 4.1 Grammar: how the verb is chosen

A step MUST be a mapping, else `step must be a mapping`. Let K be the step's
keys other than `caption` and `hold`.

1. Every key in K MUST be a verb from this list: `go`, `click`, `hover`,
   `fill`, `select`, `drag`, `scroll`, `highlight`, `caption`, `hold`,
   `wait_for`, `screenshot`, `run`. Otherwise: `unknown verb '<k>'`.
2. K MUST NOT have more than one key, else `more than one verb: 'a', 'b'`.
3. The verb is chosen as follows:
   - If K has one key, that key is the verb, and `caption` and `hold` (if
     present) are modifiers.
   - If K is empty and `caption` is present, the verb is `caption`, and
     `hold` (if present) is a modifier.
   - If K is empty and only `hold` is present, the verb is `hold`.
   - If the step is empty: `empty step`.
4. `hold`, when present, MUST be a valid duration (§6.1), else
   `key 'hold': invalid duration: <v>`. An explicit `hold: null` is invalid.
5. `caption`, when present, MUST be a string or null, else
   `key 'caption': must be a string`.

So `caption` and `hold` can never be modifiers of each other. A step with
only `caption` and `hold` is a `caption` step with a `hold` modifier.

**The meaning of `caption: null` depends on where it appears.**

- As the verb (`- caption: null`), it clears the caption.
- As a modifier (`- click: x` + `caption: null`), it leaves the caption
  unchanged.
- `caption: ""` clears the caption in both positions.

Every load error from a step is prefixed with `scene '<n>', step <i>: `,
where `<i>` counts from 1.

### 4.2 Order of operations within a step

For step *i*:

1. **Scene start (first step only).** If the scene start has not been marked
   yet and the verb is not `go`, mark it now (§3.3).
2. **Step time.** Log step *i*'s start time in the timeline. The step's
   caption (a `caption` verb, or a non-null `caption` modifier) takes effect
   at this time: the build reads the text from the scenario, not from the
   timeline (§11.6).
3. **Action.** Perform the verb (§4.3).
4. **Hold.** Wait for the `hold` modifier's value. For the `hold` verb, wait
   for its value instead.

annai does not wait for a document's `load` event between steps; a `go`
waits for its own `load`, and a click that navigates is followed by the
step's hold or the next step's own waits.

**Caption lifetime.** A caption is visible from the moment it takes effect
until it is replaced or cleared. It stays across steps and navigations. The
scene `caption` takes effect at the scene start. After that the caption only
changes at the start of a step with a `caption` verb or a non-null `caption`
modifier, or when a hook calls `ctx.caption`. Captions set during setup are
dropped (§3.4).

Because captions are drawn by the build from the scenario, editing caption
text never needs a re-record (§11.5). When a stale clip is built (§11.6), the
current captions are placed at the old clip's step times; a step index the
clip does not have is skipped.

**Failure.** If any step raises an exception, the scene stops immediately
and fails with `step <i>: <message>` (§10.2).

### 4.3 Verbs

The "Load" column says what is checked when the file is loaded. Anything not
checked there fails at record time.

| Verb | Value | Load validation |
| --- | --- | --- |
| `go` | string (path or URL) | MUST be a non-empty string, else `key 'go': must be a path or URL`. |
| `click`, `hover`, `wait_for` | locator (§5) | locator rules |
| `highlight` | locator (§5), or `""` / whitespace / null | Empty or null clears the ring; anything else follows the locator rules. |
| `fill`, `select` | mapping: locator keys + `value` | MUST be a mapping containing `value`, else `key '<verb>': needs a locator and 'value'`. The other keys MUST form a valid locator mapping (a bare string is not possible here). |
| `drag` | mapping `{from, to, within?}` | `from` and `to` REQUIRED, else `key 'drag': needs 'from' and 'to'`. Only those three keys, else `key 'drag': unknown key '<k>'`. Each value must be a locator, with errors under `key 'drag.from'` etc. |
| `scroll` | number | MUST be a finite int or float, not a boolean, else `key 'scroll': must be a number of pixels`. |
| `caption` | string \| null | §4.1 |
| `hold` | duration | §6.1 |
| `screenshot` | string (name) | MUST be a non-empty string, else `key 'screenshot': must be a name`. |
| `run` | path string | MUST be a non-empty string, else `key 'run': must be a file path`. Resolved against the scenario dir. |

#### 4.3.1 `go`

- **URL rule (`ctx.url`).** The value is converted with `str()`.
  - If it matches `^[A-Za-z][A-Za-z0-9+.-]*://`, it is used as is.
  - Otherwise the URL is `base_url` with trailing `/` removed, then `/`, then
    the value with leading `/` removed. `mailto:x` or `data:...` without `//`
    are therefore treated as relative paths.
- **Behaviour.** End any highlight, then navigate and wait for the `load`
  event, with a 30 s timeout.
  - If the scene start has not been marked yet (and this is not setup), it
    is marked now, then annai waits `SETTLE`.
  - Otherwise no extra wait.
- **Visible effect.** The new page replaces the old one with no transition,
  on any origin. The caption and the cursor stay where they are. Any
  highlight ends when the navigation starts.

#### 4.3.2 Cursor glide (used by `click`, `hover`, `fill`, `select`, `drag`)

To glide to a locator:

1. Resolve the locator (§5).
2. Scroll the element into view if needed. This scroll is instant, not
   smooth, and waits for the element to be stable.
3. Take the centre of its bounding box. If there is none: `element is not
   visible (no bounding box)`.
4. Ease the pointer from its current position to that centre in a straight
   line.

A glide lasts distance / 1600 px/s, clamped to 0.2–0.7 s, rounded up to whole
40 ms ticks. annai sends one `mouse.move` per tick, eased in and out (sine),
and logs each position as a pointer sample. Before moving it logs a sample at
the current position, so the build holds the cursor still until the glide
begins. A move of less than 0.5 px is skipped. While gliding, any open
highlight is sampled once per tick.

The pointer starts each scene at the centre of the viewport: the first glide
(or the first press through `ctx.mouse`) moves the real mouse there before
anything else.

**Cursor visibility.** The build draws an arrow cursor from the first pointer
sample of the scene. If the pointer moved during setup, the cursor is shown
from the scene start at its last setup position. Between samples logged
within 80 ms (two ticks) of each other the cursor moves in a straight line;
across a longer gap it stays at the earlier position until the next sample,
so it rests between glides and never drifts. After the last sample it stays
put. Pointer moves Playwright makes on its own (for example inside `click()`
or `hover()`) are not logged and not drawn; they happen at the position the
glide already reached.

#### 4.3.3 `click`

1. Glide to the element.
2. Pause `CLICK_PAUSE` = 0.4 s.
3. Log a click at the pointer position. The build draws a ripple there.
4. Click with Playwright's `click()`: it waits until the element can be
   clicked (10 s), then clicks its centre.

The click is logged just before the real click. If Playwright's
actionability wait stalls (the element is still moving or covered), the
ripple may show slightly before the click lands.

**Ripple.** A ring in the accent colour, centred on the click point, grows
from 8 px to 28 px radius while fading from 90% to 20% opacity, in 4 frames
over 0.35 s. Clicks logged before the scene start (during setup) show no
ripple.

#### 4.3.4 `hover`

Glide to the element, then call Playwright's `hover()`, with no pause.

#### 4.3.5 `fill`

1. Glide to the element.
2. Fill it with `str(value)` at once. There is no typing animation, and the
   field's existing content is replaced.

Because the value goes through `str()`: YAML `null` becomes `"None"`,
`true` becomes `"True"`, and an unquoted date `2026-12-19` becomes
`"2026-12-19"` (§13).

#### 4.3.6 `select`

1. Glide to the element (a `<select>`).
2. Select one option, `str(value)`, which matches the option's value or
   label (Playwright `select_option`).

#### 4.3.7 `drag`

1. Glide to the centre of `from`. Call this point (x0, y0).
2. Take the centre of `to`, (x1, y1). It is not scrolled into view.
3. If `within` is given, set x0 = x1 = the centre x of `within`, and glide
   to (x0, y0). This locks the drag to a vertical line.
4. Log a click at (x0, y0) (a ripple on the press) and press the mouse
   button. There is no pause before pressing.
5. Glide to (x1, y1) (§4.3.2) with the button held.
6. Pause 0.2 s.
7. Release.

#### 4.3.8 `scroll`

- The value MUST be a finite int or float, not a boolean (checked at load,
  §4.3). `ctx.scroll` with a non-number raises `scroll needs a number of
  pixels, got <v>`.
- What it does: smooth-scroll the window to that many pixels from the top of
  the document. This is an absolute position, not relative. The browser
  clamps out-of-range values. Then wait `SCROLL_PAUSE` = 1.2 s, sampling any
  open highlight every 40 ms.

#### 4.3.9 `highlight`

With a locator:

1. Resolve the locator and wait until the element is visible (10 s).
2. If the element is not fully inside the viewport's band from the top to
   `innerHeight - CAPTION_CLEARANCE` (140 px), smooth-scroll it to the
   vertical centre and wait `SCROLL_PAUSE` = 1.2 s.
3. Take an element handle and read its box (`getBoundingClientRect`). If the
   element has vanished, the error at record is `highlight target vanished`.
4. End any previous ring and start a new one at that box.

The cursor does not move.

**Sampling.** While a ring is open, its element's box is read again after
every 40 ms tick of any `ctx` wait: holds, glides, `CLICK_PAUSE`, the scroll
pause, the drag release pause, and the scene-end pauses. The build moves the
ring in a straight line between samples, so it follows the element through
scrolling and animation. A wait outside `ctx` (a raw Playwright wait in a
hook) takes no samples, and the ring stays at its last box until the next
sample.

**End.** Only one ring exists at a time. It ends when:

- a new `highlight` starts;
- `highlight: ""` or `highlight: null` (or `ctx.highlight(None)`,
  `ctx.clear_highlight()`) clears it;
- `go` (or `ctx.go`) starts a navigation;
- a sample fails: the element was removed or disconnected, its box is 0×0
  (hidden), the document navigated away, or the box cannot be read;
- the scene ends.

A ring that ends on a failed sample ends at that sample's time, up to one
tick after the change. `highlight: ""` with no open ring does nothing.

**Appearance.** Drawn by the build in the accent colour (§7.4), behind the
caption, ripple and cursor:

- 6 px outside the element's box on every side;
- a 4 px border, 10 px corner radius;
- a 4 px white halo at 55% opacity just outside the border, and a soft accent
  glow (12 px) around it.

During setup, `highlight` still scrolls its target, but no ring is kept.

#### 4.3.10 `caption`

Set the caption to the text, from the step's start time. Null or `""`
clears it. See "Caption lifetime" in §4.2. Nothing happens in the page: the
caption is drawn by the build.

**Appearance (informative, current):** the caption is HTML/CSS
(`annai/assets/caption.html`) rendered by headless Chromium to a transparent
PNG at build (§11.6), then laid over the video:

- a bar centred at the bottom, 22 px above the edge;
- max width min(1500 px, 90% of the viewport), padding 12 px × 30 px,
  corner radius 14 px;
- background `rgba(20,16,24,.86)`, white text, weight 600, 31 px, line
  height 1.25, centred, with a drop shadow;
- font from the effective `caption_font` (§7.4, §7.5); the accent colour is
  not used.

Each caption fades in and out over 0.15 s (or half its span, if shorter).
The caption bar may cover the bottom of the page (§12).

#### 4.3.11 `hold`

Wait for the given duration, rounded up to whole 40 ms ticks, sampling any
open highlight after each tick. A value of 0 does nothing.

#### 4.3.12 `screenshot`

- The file name is built from the value:
  1. `str(value)`;
  2. every character outside `[A-Za-z0-9_.-]` (Unicode word characters are
     also kept) is replaced with `_`;
  3. one trailing `.png` (case-insensitive) is removed.
- The file is written to `clips/<scenario>/<scene>-<name>.png`.
- It captures the viewport, not the full page. It is taken at that moment
  and shows the clean page: blurred elements are blurred, and there is no
  cursor, caption or ring (they are drawn only by the build).
- Screenshots are not part of the cache, are not fingerprinted, and are never
  deleted by annai.

#### 4.3.13 `wait_for`

Wait until the element is visible, up to 10 s. The cursor does not move.

#### 4.3.14 `run`

Load the hook file fresh (§8.2) and call `step(page, ctx)`. The return value
is ignored. Anything the hook does is filmed, but only what goes through
`ctx` reaches the overlay (§8.3). The step's `hold` still follows the hook
(§4.2).

---

## 5. Locators

### 5.1 Forms

A locator is one of:

| Form | Example | Meaning |
| --- | --- | --- |
| bare string | `".card"` | `{css: ".card"}`. MUST NOT be empty or only whitespace, else `empty locator`. |
| `{css: S}` | `{css: "#title"}` | Playwright `page.locator(S)`. |
| `{text: S}` | `{text: "Save"}` | Playwright `get_by_text(S)`: a case-insensitive substring match that ignores extra whitespace. |
| `{role: R}` | `{role: button}` | Playwright `get_by_role(R)`. |
| `{role: R, name: N}` | `{role: button, name: "Add task"}` | `get_by_role(R, name=N)`: N is a case-insensitive substring of the accessible name. An empty N is treated as no name. |

Each mapping form MAY also have `nth` (§5.2).

### 5.2 Rules

- Exactly one of `text`, `role`, `css` MUST be present, else `locator needs
  exactly one of text, role, css`.
- `name` is only allowed together with `role`, else `'name' is only valid
  with 'role'`.
- No other keys are allowed. The error is pydantic's `Extra inputs are not
  permitted`, which does not name the key (§13).
- In mapping form, empty strings (`css: ""`) are accepted at load.
- `role` values are not checked at load.
- `nth` MUST be an integer or a string matching `^\d+%$`. Otherwise:
  `nth must be an index or 'NN%', got '<v>'`. A quoted number such as `"3"`
  is rejected. Pydantic quietly turns `true` into 1 and `2.0` into 2.
- Error details are joined with `; ` and prefixed `key '<verb>': ` (for
  example `key 'drag.to': ...`).

### 5.3 Resolution and waiting

Locators always pick a single element. If several elements match and no
`nth` is given, the first in document order is used. Several matches are
never an error.

| `nth` | Resolution | Waiting |
| --- | --- | --- |
| absent | first match | Lazy: the action waits for the element as usual (10 s). |
| int ≥ 0 | the match at that index | Lazy. If the index is out of range, the action times out after 10 s. |
| int < 0 | counts from the end (-1 is the last) | Lazy, as above. |
| `"NN%"` | index = floor(NN × count / 100), capped at count − 1 (so `"0%"` is the first and `"100%"` or more is the last) | Waits until at least one match is attached (10 s). count is taken at that moment, and later matches are not counted. |

---

## 6. Value grammars

### 6.1 Durations

Used by the scene `hold`, the step `hold` modifier and the `hold` verb.
Values are in seconds.

```ebnf
duration      = yaml-number | duration-text ;
yaml-number   = (* YAML int or float, finite, >= 0; not a boolean *) ;
duration-text = ws* magnitude ws* [ unit ] ws* ;
magnitude     = digit+ [ "." digit+ ] | "." digit+ ;
unit          = "s" | "ms" ;            (* lowercase only *)
ws            = " " | "\t" | "\n" | "\r" | "\f" | "\v" ;
```

As a regex, the text form is `^\s*(\d+(?:\.\d+)?|\.\d+)\s*(ms|s)?\s*$`.

- No unit means seconds. `ms` divides by 1000.
- These are rejected: negative numbers, `inf` or `nan`, booleans, `null`,
  `5.`, `3S`, `1m`, and `1e3` (which PyYAML reads as a string).

### 6.2 Sizes (`build --max-size`)

```ebnf
size      = ws* magnitude ws* [ unit ] ws* ;     (* unit case-insensitive *)
magnitude = digit+ [ "." digit+ ] ;              (* ASCII digits only *)
unit      = "K" | "M" | "G" ;                    (* 1024, 1024², 1024³ bytes *)
```

As a regex: `\s*([0-9]+(?:\.[0-9]+)?)\s*([KMG])?\s*` (full match, ASCII,
case-insensitive).

- No unit means bytes.
- The result is `int(magnitude × unit)`, rounded towards zero. It MUST be
  ≥ 1, so `0.0001K` and `0.5` are rejected. A value too large for a float
  is rejected too.
- `B`, `KB` and `MB`, signs, exponents (`1e3K`), underscores (`1_000`) and
  `inf` are not accepted.
- Error, exit 2, checked before the scenario is loaded:
  `invalid size '<v>': use e.g. 10M, 500K, 1G or bytes`.

The size is a target for a single-pass bitrate (§11.6), not a guaranteed
limit.

---

## 7. Site file

The site file is at `<scenario dir>/sites/<site>.yaml` and MUST contain a
YAML mapping. Paths in it are resolved against its own directory (§1.4).
Errors are prefixed `site file <path>: `. If the file cannot be read, the
error is `cannot read site file <path>: <reason>`.

### 7.1 Keys

The only allowed top-level keys are `base_url`, `blur`, `auth`, `browser`
and `style`. The sections `auth`, `browser` and `style` MUST be mappings (or
null), else `'<section>' must be a mapping`. Unknown keys at any level are
errors: `unknown key '<k>'` or `unknown key '<section>.<k>'`.

| Key | Type | Req. | Default | Meaning |
| --- | --- | --- | --- | --- |
| `base_url` | string | REQUIRED | – | Base for relative `start` and `go` values (§4.3.1). It is not checked as a URL. If it is missing: `base_url: Input should be a valid string`. |
| `blur` | list of strings | optional | `[]` | Selectors to blur in every scene (§7.4). |
| `auth.hook` | path | optional | none | Hook defining `cookies(ctx)` (§7.3). |
| `browser.executable` | path | optional | none | Chromium binary (§7.2). |
| `style.caption_font` | string | optional | default stack | Caption and card font (§7.4). |
| `style.accent` | string | optional | `#2563eb` | Ring, click ripple, card accent bar and default card background (§7.4). |
| `style.logo` | path \| `false` | optional | none | Image shown on cards (§9). MUST exist. `false` hides a logo (§7.5). |
| `style.card_template` | path | optional | none | HTML file that replaces the built-in card page (§9.3). MUST exist. |

### 7.2 Browser executable

The browser is chosen in this order, and the first one set wins:

1. the site's `browser.executable`;
2. the `ANNAI_CHROMIUM` environment variable (if it is non-empty);
3. Playwright's bundled Chromium.

The browser always runs headless. A launch failure is reported in phase
`browser`.

### 7.3 Auth hook

- If `auth.hook` is set, the hook's `cookies(ctx)` runs at the start of every
  recorded (steps) scene. It runs before `setup` and before any navigation,
  while `ctx.page` is annai's blank lead-in page.
- It runs like setup (§3.4): it is not filmed, a `ctx.go` inside it does not
  mark the scene start, and captions and highlights it makes are dropped.
- If the result is truthy, it is converted with `list()` and passed to
  Playwright's `context.add_cookies`. Each item MUST be a Playwright cookie
  dict: `name`, `value`, and either `url` or both `domain` and `path`.
- A falsy result adds no cookies.
- Failures are reported in phase `auth`.
- No hook means no cookies.

### 7.4 Style, blur, and validation

The same `style` keys are allowed in the site file and in the scenario
(§2.1); paths resolve against the file that holds them. Values are checked
at load, and an invalid one is an error at load naming the key, for example
`site file <path>: style: key 'accent': invalid colour '<v>'` or
`style: key 'caption_font': invalid font '<v>'`. (Before the compositing
rework, a bad font or colour silently fell back to the default.)

**Fonts** (`caption_font`, and a card's `font`):

- MUST be a non-empty string matching `^[\w\s"',.-]+$`. It is trimmed.
- The font used is `<value>, "Inter", "Helvetica Neue", Arial, sans-serif`.
  Without one, the stack after the comma is used.

**Colours** (`accent`, and a card's `accent`, `text_color` and colour
`background`):

- MUST be a string that, trimmed, is one of:
  - a hex colour, `#` and 3 to 8 hex digits;
  - a bare name made of letters (`navy`, `transparent`);
  - `rgb()`, `rgba()`, `hsl()`, `hsla()`, `hwb()`, `lab()`, `lch()`,
    `oklab()`, `oklch()` or `color()` whose arguments use only letters,
    digits, `_`, spaces, `.`, `,`, `%`, `/`, `+` and `-`.
- `url()`, `var()` and nested functions are rejected.
- The default accent is `#2563eb`.
- In YAML, a hex colour MUST be quoted. An unquoted `#…` is read as a
  comment, so the value becomes null and the default is used.

**`logo`:** a path that MUST exist (`key 'logo': file not found: <path>`), or
`false`. `true` or another type gives `key 'logo': must be a path or false`.

**`card_template`:** a path that MUST exist and be readable as UTF-8 text.
Every `{{name}}` placeholder in it (spaces inside the braces are allowed)
MUST be one of those in §9.3, else
`key 'card_template': unknown placeholder '{{name}}'`.

Values are sanitised again when the build uses them; a value that does not
pass there falls back to the default.

**`blur`:**

- The site's `blur` list and the scenario's `blur` list are combined.
- During recording, an init script adds one `<style id="annai-blur">` to
  every document, with one `<selector>{filter:blur(9px) !important}` rule
  per selector. It is re-inserted if the page removes it or replaces its
  `<html>` element. It applies inside top-layer elements (modal dialogs,
  popovers) too. This style is the only thing annai adds to a recorded page.
- At build, the same rules are added to HTML and SVG stills before they are
  rendered. Raster stills and cards are not blurred.
- Blur is in the pixels before they reach the clip: the raw `.webm` never
  holds the unblurred element.
- An invalid selector only disables its own rule.
- Selectors are not checked at load.

### 7.5 Style precedence

Each style key is resolved on its own:

1. the scenario `style` value, if set (not null);
2. otherwise the site `style` value;
3. otherwise the default.

For cards, a card's own key comes first (§9.2): card, then scenario
`style`, then site `style`, then the default. `logo: false` at any level
hides the logo inherited from the levels below it. Captions use the
effective `caption_font`; the ring and ripple use the effective `accent`.

---

## 8. Hooks

### 8.1 Hook functions

| Hook | Declared by | Function | Called | Return value |
| --- | --- | --- | --- | --- |
| setup | scene `setup:` | `setup(ctx)` | once per steps scene, before filming (§3.4) | ignored |
| step | step `run:` | `step(page, ctx)` (where `page` is `ctx.page`) | when the step runs (§4.3.14) | ignored |
| auth | site `auth.hook` | `cookies(ctx) -> list[dict]` | once per steps scene, first, not filmed (§7.3) | cookies to add |

### 8.2 Loading rules

Every time a hook is called, its file is loaded again:

- **Must exist.** The path MUST be an existing file, else `hook file <path>
  not found`.
- **Compiled from source each time.** Bytecode is never read from or written
  to `__pycache__` for the hook file. An edit always takes effect, even
  within the same second.
- **Fresh module.** The file runs as a new module named
  `annai_hook_<n>`. The module is not registered in `sys.modules`.
  Module-level state does not survive between calls. Each `run` step and
  each scene's setup or auth reloads the file.
- **Sibling imports.** While the module's top level runs, the hook's
  directory is first on `sys.path`. Sibling modules MUST be imported at
  module top level. An `import` inside `setup`, `step` or `cookies` will not
  find them. Siblings are imported in the normal way: they are cached in
  `sys.modules` for the rest of the process (an `annai record` run), they
  may write `__pycache__`, and siblings with the same name in different
  hook directories clash.
- **Import errors.** Any exception while the module runs gives `hook file
  <path>: import failed: <exc>`.
- **Missing function.** If the named function is missing or not callable:
  `hook file <path>: no function '<name>'`.

All these errors, and any exception raised by the hook itself, fail the
scene in the calling phase: `setup: …`, `auth: …`, or `step <i>: …`.

### 8.3 `ctx` API

`ctx` is the object the step verbs use internally. Any parameter called
`locator`, `src`, `dst` or `within` accepts:

- a CSS string;
- an `annai.models.Locator`;
- a Playwright `Locator`, used as is.

Plain dicts are not accepted.

| Member | Signature | What it does |
| --- | --- | --- |
| `page` | attribute | The Playwright `Page` being recorded. |
| `scenario` | attribute | The loaded `Scenario` model. |
| `scene` | attribute | Scene name (`str`). |
| `base_url` | attribute | The site's `base_url`. |
| `mouse` | attribute | A stand-in for `page.mouse` whose moves and presses are logged: `move(x, y)` glides (§4.3.2); `down()` logs a click at the pointer and presses; `up()` releases; `click(x, y)` glides, logs a click and clicks. Extra keyword arguments are passed to Playwright (except to `move`, which ignores them). |
| `resolve` | `resolve(locator) -> playwright Locator` | Resolves the locator as in §5.3. Does not wait (except for `"NN%"`). |
| `url` | `url(path) -> str` | The URL rule from §4.3.1. |
| `hold` | `hold(seconds: float) -> None` | Waits if `seconds > 0`, in 40 ms ticks, sampling any open highlight. |
| `caption` | `caption(text: str \| None) -> None` | Logs a caption change at the current time; `None` or `""` clears. Nothing is shown in the page; the build draws it. Ignored during setup and auth. |
| `go` | `go(path) -> None` | Same as the `go` verb, including marking the scene start. During setup and auth it only navigates (after ending any ring). |
| `glide` | `glide(x, y) -> None` | Ease the pointer to viewport point (x, y) (§4.3.2). |
| `move` | `move(locator) -> playwright Locator` | Scroll into view if needed and glide to the element's centre (§4.3.2). Returns the resolved element. |
| `click` | `click(locator) -> None` | Same as the `click` verb. |
| `drag` | `drag(src, dst, within) -> None` | Same as the `drag` verb. `within` is positional and REQUIRED; pass `None` for none. |
| `highlight` | `highlight(locator \| None) -> None` | Same as the `highlight` verb. `None` clears the ring. |
| `clear_highlight` | `clear_highlight() -> None` | Ends the open ring, if any. |
| `scroll` | `scroll(px: int \| float) -> None` | Same as the `scroll` verb. Raises `ValueError` if `px` is not a number. |

These members are public but internal, and hooks SHOULD NOT use them:

- `log`: the scene's `TimelineLog`.
- `run_step(step, index)`: runs one scenario step (`index` is 1-based).

The overlay is built only from what `ctx` logs. Hooks SHOULD move the
pointer with `ctx.move`, `ctx.click`, `ctx.glide` or `ctx.mouse`, and wait
with `ctx.hold`. Raw `page.mouse`, `page.click` and `page.wait_for_timeout`
still act on the page, but the overlay does not see them: the cursor does not
move, no ripple shows, and during a raw wait the highlight ring is not
sampled and stays at its last box.

---

## 9. Intro and outro cards

**Scene names.** Cards are the reserved scenes `_intro` and `_outro`. They
are not recorded: `annai record` skips them (§10.4), and the build renders
each to a PNG with headless Chromium (cached, §11.6) and shows it as an
image clip. No auth hook, no setup, no steps, no blur.

### 9.1 Schema

`intro` and `outro` take a mapping (else `intro: must be a mapping`) with
only these keys (else `intro: unknown key '<k>'`):

| Key | Type | Meaning |
| --- | --- | --- |
| `card` | string (numbers are converted) | The title. |
| `subtitle` | string (numbers are converted) | Optional line under the title. |
| `accent` | colour (§7.4) | Accent bar, and the default background. |
| `background` | colour or image path | See below. Default: the accent with a light-to-dark sheen. |
| `text_color` | colour (§7.4) | Title and subtitle colour. Default `#fff`. |
| `font` | font (§7.4) | Card font. Default: the effective `caption_font`. |
| `logo` | path \| `false` | Shown above the title. MUST exist. `false` hides the style's logo. |
| `hold` | duration (§6.1) | How long the card is shown, fades included. MUST be greater than 0. Default `CARD_HOLD` = 3.0 s. |
| `html` | path | An HTML page rendered as is, instead of the built-in or template card. MUST exist. |

Rules, checked at load:

- Exactly one of `card` and `html`. `html` with `card` or `subtitle`:
  `intro: 'html' cannot be combined with 'card' or 'subtitle'`. Neither:
  `intro: needs either 'card' or 'html'`.
- An `html` card accepts only `html` and `hold`. Any styling key with it
  (`accent`, `background`, `text_color`, `font`, `logo`, even `logo: false`)
  gives `intro: key '<k>' cannot be combined with 'html' (an html card is
  rendered as is)`.
- **`background` is colour first.** If the value passes the colour check
  (§7.4), it is a colour. Otherwise it is an image path, resolved against the
  scenario dir, and MUST exist: `intro: key 'background': not a colour, and
  file not found: <path>`. So `rgb(0 0 0 / 50%)` is a colour, and `img/bg`
  is an image. A bare word such as `bg` passes the colour check (a colour
  name), so a suffix-less image file in the scenario dir MUST be written
  `./bg`.
- Other errors name the key: `intro: key 'accent': invalid colour '<v>'`,
  `intro: key 'hold': must be greater than 0, got <v>`, and so on.

Errors are prefixed `intro: ` or `outro: `, without the scenario file name.

### 9.2 Look of the built-in card

Each value is resolved card first, then the effective style (§7.5), then the
default:

| Value | Source |
| --- | --- |
| accent | card `accent`, style `accent`, `#2563eb` |
| background | card `background`; else the sheen `linear-gradient(160deg, rgba(255,255,255,.12), rgba(0,0,0,.28))` over the accent |
| text colour | card `text_color`, `#fff` |
| font | card `font`, style `caption_font`, the default stack |
| logo | card `logo` (`false` hides), style `logo` (`false` hides), none |
| template | style `card_template`, the built-in `annai/assets/card.html` |

An image background is embedded as a data URI and used as
`url("<data uri>") center/cover no-repeat`. On the built-in card, a dark
scrim (`linear-gradient(rgba(0,0,0,.25), rgba(0,0,0,.55))`) is layered over
an image so the text stays readable; a custom template gets the image alone.

**Visible effect (built-in card):**

- **Layout.** A full-viewport page in a vertical, centred column, with
  6% vertical and 8% horizontal padding and a 3% gap between items.
- **Logo**, if any, at the top: at most 18% of the height and 40% of the
  width.
- **Title**: 7% of the viewport height, weight 800, with a soft shadow.
- **Accent bar** under the title: a short rounded bar (9% × 0.9% of the
  height) in the accent colour, with a faint white outline.
- **Subtitle**, if any: 3.4%, weight 500, at 90% opacity.
- **Escaping.** Title and subtitle are HTML-escaped. The logo is embedded as
  a data URI (`.svg` as `image/svg+xml`).

### 9.3 Card templates

`style.card_template` (site or scenario) replaces the built-in page. It is
an HTML file whose placeholders are filled in one pass (so text that looks
like a placeholder inside a value is never filled again). Spaces inside the
braces are allowed: `{{ title }}`.

| Placeholder | Value |
| --- | --- |
| `{{title}}` | the title, HTML-escaped |
| `{{subtitle}}` | `<p class="subtitle">…</p>` (escaped), or empty |
| `{{logo}}` | `<img class="logo" src="<data uri>" alt="">`, or empty |
| `{{accent}}`, `{{text_color}}` | a colour |
| `{{background}}` | a CSS `background` value; for an image it contains `url("…")` with double quotes, so it belongs in a `<style>` block or a single-quoted attribute |
| `{{font}}` | a font stack |
| `{{width}}`, `{{height}}` | the viewport size, as `1920px` |

Unknown placeholders are an error at load (§7.4). A template edited after
load so that it gains an unknown placeholder or cannot be read is an error
at build. Assets a template, or an `html` card, loads by URL are not
fingerprinted (§11.3).

### 9.4 Timing

The card clip lasts the card's `hold` (default 3.0 s). It fades in from
black over the first 0.4 s and out over the last 0.4 s. A card has no
caption.

---

## 10. Errors and exit codes

### 10.1 Load-time errors (`ScenarioError`)

**What happens.** The scenario and its site file are fully loaded before
anything else happens. The first problem found is reported on stderr as one
message, and the process exits 2.

**Message forms:**

| Source | Form |
| --- | --- |
| file I/O | `cannot read scenario <path>: <reason>` / `cannot read site file <path>: <reason>` |
| YAML | `scenario <path>: invalid YAML: <detail>` / `site file <path>: invalid YAML: <detail>` |
| top level | `scenario <path>: expected a mapping at top level`, `scenario <path>: unknown key '<k>'`, `missing key 'site'`, `missing key 'scenes' (expected a mapping of scenes)` |
| viewport | `viewport: …` (§2.2) |
| style | `scenario <path>: 'style' must be a mapping`, `scenario <path>: unknown key 'style.<k>'`, `style: key '<k>': …` (§7.4) |
| cards | `intro: …` / `outro: …` (§9.1) |
| scene | `scene '<n>': <detail>` (§2.3, §3.1), including `scene '<n>': key '<k>': …` |
| step | `scene '<n>', step <i>: <detail>`, where detail is `key '<k>': …`, `unknown verb '<k>'`, `more than one verb: …`, `empty step` or `step must be a mapping` |
| other fields | `scenario <file name>: <dotted.loc>: <msg>[; …]` for `title`, `blur` |
| site | `site file <path>: <detail>` (§7), including `site file <path>: style: key '<k>': …` |

Missing files that are checked at load (§1.4) are reported as
`key '<k>': file not found: <path>` inside these forms.

### 10.2 Record-time errors (`RecordError`)

**Message.** `<label>: <cause>`.

- `<cause>` is the exception's message, trimmed. If it is empty, the
  exception's class name is used.
- `<label>` is `step <i>` (counting from 1) or one of these phases:

| Label | Covers |
| --- | --- |
| `browser` | browser launch, context creation, timeouts, the blur init script, opening the page, the blank lead-in (§3.6) |
| `auth` | loading and running the auth hook; adding cookies |
| `setup` | loading and running the setup hook |
| `start` | navigating to `start` and its `SETTLE` |
| `step <i>` | step *i*, including its hold |
| `hold` | the scene-level `hold` after the last step (§3.5) |
| `finish` | end-of-scene pause (§3.5) |
| `save` | closing the context, finding the video, installing the clip, writing the timeline and sidecar |

Cards and stills are never recorded, so they cannot fail here; their errors
come at load or at build.

**When a scene fails** in any phase except `save` or a `browser` failure
before the page exists:

- the page is saved as a screenshot to `clips/<scenario>/<scene>.fail.png`
  (the clean page, as with `screenshot`);
- the previous clip, timeline and sidecar are left untouched.

**When `save` fails,** there is no screenshot. The old sidecar may already
have been removed, which makes the scene `missing`.

**After a successful record,** any `<scene>.fail.png` is deleted.

**Unexpected errors.** Exceptions that are not `RecordError` or
`ScenarioError` are reported as `<ExceptionType>: <msg>`.

### 10.3 Build-time errors (`BuildError`)

A failed build exits 1 and prints one message. It leaves the previous mp4
and its manifest untouched, leaves no partial file, and deletes nothing from
the render cache (PNGs it rendered before failing stay). Messages, roughly in
the order they are checked:

- `missing scenes (run \`annai record\`): …`
- `stale scenes: …` (only with `--strict`; otherwise a warning, §10.4)
- `scene <n>: timeline unreadable (run \`annai record\`)` (the timeline
  changed after `status` was computed)
- `scenes recorded at another size than the scenario viewport WxH: <n>
  (WxH), …. Re-record them: annai record <file> <n> …`: some recorded
  timeline's viewport differs from the scenario's. This fails even without
  `--strict`, before Chromium starts: clips of another size cannot be joined,
  and scaling them would misplace the overlay.
- Render errors, passed through as they are: `bad blur selector in
  [...]: …`, `element '#wrap' not found or not visible` (5 s timeout),
  `card template <path>: unknown placeholder {{x}}`, `card template <path>:
  <reason>`, `Chromium render failed: <reason>`.
- `scene <n>: clip frames are WxH, scenario viewport is WxH. Re-record it:
  annai record <file> <n>` (a clip whose frames do not match, even though its
  timeline does).
- `cannot apply --max-size: total clip duration is not positive`
- Anything else, including a file checked at load that has since gone, or a
  MoviePy or ffmpeg failure: `cannot build <scenario>.mp4: <ExceptionType>:
  <msg>`.

### 10.4 CLI

| Command | Output | Exit codes |
| --- | --- | --- |
| `annai` (no args) | help | 2 |
| `annai --version` | `annai <version>` | 0 |
| `annai record SCENARIO [SCENE…]` | per recorded scene: `✓ <scene> <secs>s` (stdout, 1 decimal place) or `✗ <scene> <message>` (stderr); per card or still: `- <scene> (rendered at build)` (stdout) | 0 if every recorded scene succeeded; 1 if any failed; 2 on a load error or an unknown scene name |
| `annai status SCENARIO` | one line per scene in build order: `<name padded>  <state padded>  <hint>` (§11.5), trailing spaces removed | 0; 2 on a load error |
| `annai build SCENARIO [--strict] [--max-size SIZE]` | the output path on stdout; `warning: <msg>` on stderr | 0 on success; 1 on a `BuildError`; 2 on a bad `--max-size` (checked before the scenario is loaded) or a load error |

More detail:

- **Usage errors.** Typer or Click usage errors (missing argument, unknown
  option) exit 2.
- **`record` name check.** All names are checked before anything is
  recorded. An unknown name gives `unknown scene(s): a, b. Valid scenes:
  …`. Valid names include `_intro` and `_outro` when they are defined.
- **`record` order.** Named scenes are recorded in the order given, and a
  name given twice is recorded twice. With no names, every scene is recorded
  in build order. Cards and stills are skipped (no browser is started for
  them) and do not affect the exit code.
- **`record` keeps going.** A failed scene does not stop the run.
- **`build` warnings.** During the build, only warnings of category
  `UserWarning` (or a subclass) are shown, each as `warning: <msg>` on
  stderr: annai's stale-scenes notice and MoviePy's user warnings. Other
  categories (library `DeprecationWarning`s, `ResourceWarning`s from
  MoviePy's ffmpeg reader pipes) are ignored. annai's own warnings MUST
  therefore be `UserWarning`s to be seen.

---

## 11. Clips, cache and build

### 11.1 File layout

All files are under `<scenario dir>`:

| Path | Written by | Meaning |
| --- | --- | --- |
| `clips/<scenario>/<scene>.webm` | record | The clip: Playwright's video of the clean page at the viewport size, including the lead-in before the scene start and the time after the scene end. Steps scenes only. |
| `clips/<scenario>/<scene>.timeline.json` | record | The timeline (§11.2). |
| `clips/<scenario>/<scene>.json` | record | Sidecar (§11.3). |
| `clips/<scenario>/<scene>.fail.png` | record (on failure) | Failure screenshot. Removed after the next successful record of that scene. |
| `clips/<scenario>/<scene>-<name>.png` | `screenshot` step | Never removed by annai. |
| `clips/<scenario>/render/<key>.png` | build | Render cache: captions, cards, HTML and SVG stills (§11.6). |
| `out/<scenario>.mp4` | build | Output video. Replaced by each successful build. |
| `out/<scenario>.json` | build | Build manifest (§11.4). |

Temporary files, removed on success and on failure:
`clips/<scenario>/.<scene>.webm.part`, `.<scene>.timeline.json.part`,
`.<scene>.json.part`, `render/<key>.png.part`, `out/.<scenario>.part.mp4`
and `out/.<scenario>.json.part`. Every JSON file is written to its `.part`
file and moved into place, so a reader sees the old file or the new one,
never a torn write.

Cards and stills have no clip, timeline or sidecar. Clips left over from
scenes that are now cards or stills, or from removed scenes, are ignored.

**How a recording is installed:**

1. The video is first recorded to a temporary directory under the system
   temp dir.
2. On success it is moved to `.<scene>.webm.part`.
3. The old sidecar is deleted.
4. `.part` is renamed over the clip in one atomic step.
5. The timeline is written, shifted to the video's first frame (§3.6).
6. The new sidecar is written.

A crash between steps 3 and 6 leaves the scene `missing`, never paired with
the wrong fingerprint.

### 11.2 Timeline

A JSON object (written compactly), `version` 1:

```json
{
  "version": 1,
  "viewport": [1280, 720],
  "start": 0.842,
  "end": 15.917,
  "steps":    [[1, 0.842], [2, 3.911]],
  "captions": [[12.004, "3 of 8 tasks done."]],
  "cursor":   [[1.920, 640, 360], [1.960, 655, 352]],
  "clicks":   [[2.731, 812, 344]],
  "highlights": [{"boxes": [[4.120, 300, 250, 500, 120]], "until": 7.500}]
}
```

| Field | Meaning |
| --- | --- |
| `viewport` | `[w, h]` the scene was recorded at. |
| `start`, `end` | The scene start (§3.3) and end (§3.5). The build keeps only `[start, end]`. |
| `steps` | `[index, t]`: when step *index* (1-based) began (§4.2). |
| `captions` | `[t, text]`: captions set by hooks with `ctx.caption`; `""` clears. Scenario captions are not logged. |
| `cursor` | `[t, x, y]`: pointer samples (§4.3.2). |
| `clicks` | `[t, x, y]`: presses, drawn as ripples (§4.3.3). |
| `highlights` | One entry per ring: `boxes` are `[t, x, y, w, h]` samples, `until` is when it ended (§4.3.9). |

**Clock.** Times are seconds, rounded to 3 decimals, on a monotonic clock.
t = 0 is the video's first frame (§3.6), so a time in the timeline is a time
in the clip. Positions and boxes are viewport CSS pixels. A constant
`VIDEO_OFFSET` (in `annai/timeline.py`, now 0.0) would absorb any measured
constant bias; a browser test checks that a page change caused by a logged
click shows in the video within 80 ms of the logged time (measured: 0 to
+0.025 s).

**What is logged.** Nothing is logged after the scene end. Captions and
highlights made during setup or auth are not logged. Pointer samples and
clicks made during setup are logged: the build uses the last pointer sample
before `start` as the cursor's position at the start, and ignores clicks
before `start`.

**Validity.** A timeline that is missing, unreadable, not valid against
this schema, or of another `version` counts as absent, which makes the scene
`missing`.

### 11.3 Sidecar and fingerprints

**Sidecar.** A JSON object, written with 2-space indentation:

| Field | Type | Meaning |
| --- | --- | --- |
| `format` | 2 | The sidecar format (`RECORD_FORMAT`). Any other value makes the sidecar count as absent. |
| `record_fingerprint` | string, 64 hex chars | The record fingerprint taken **when recording started**. If you edit the scenario during a recording, the result is `stale`. |
| `take` | string, 32 hex chars | A fresh random id (uuid4) for this recording. |
| `recorded_at` | string | When recording finished, as ISO 8601 UTC with `+00:00` (Python `datetime.isoformat()`). |

If the sidecar cannot be read, is not valid JSON, is not an object, or has
no `"format": 2`, it is treated as absent. Sidecars from before the
compositing rework (`fingerprint`, `trim_start`, `duration`) are therefore
absent, and their scenes are `missing` until re-recorded.

**Algorithm.** Both fingerprints are a SHA-256 over a series of hashes, in
order:

- `H = sha256()`.
- For each JSON part *p*: `H.update(sha256(p).digest())`.
- Then for each file *f*: `H.update(sha256(bytes(f)).digest())`.
- The result is `H.hexdigest()`.

Each JSON part is `json.dumps(value, sort_keys=True, default=str)`. Path
values are written relative to the scenario dir (with POSIX separators) if
they are inside it, otherwise as absolute paths, so moving the project does
not change a fingerprint. A file that is not set hashes as empty bytes; a
file that is set but cannot be read hashes as the marker
`<annai:missing-file>`.

**Record fingerprint** (steps scenes only; `None` for cards and stills):
what changes the recording. A mismatch makes the scene `stale`.

- Parts, in order:
  1. `RECORD_FORMAT` (2);
  2. the parsed scene with every caption removed: the scene `caption`, each
     step's `caption` modifier and the text of each `caption` verb are set to
     null. Everything else stays: `start`, `setup`, the scene `hold`, and
     each step's `verb`, `arg` and `hold` (so a `caption` step's `hold`
     counts). Durations are floats, locators are expanded;
  3. `viewport` as `[w, h]`;
  4. `base_url`;
  5. the site's `blur`;
  6. the scenario's `blur`;
  7. the `auth.hook` path.
- Files, in order: `setup`, each `run` file in step order, `auth.hook`.
- Style is not included.

**Compose fingerprint** (every scene): what changes only the overlay or an
image clip. A mismatch with the manifest makes the scene `rebuild`.

- Parts for every scene: `COMPOSE_FORMAT` (1); `viewport`; the effective
  caption font and accent after sanitising (§7.4, §7.5).
- Steps scene: the scene `caption` and, for each step, `[index, caption]`
  (the `caption` verb's text or the step's `caption` modifier).
- Still: its path, `hold` and `caption`; for `.html`, `.htm` and `.svg`
  stills also the site and scenario `blur` lists. File: the still.
- Card: the card's fields (an image `background` as a portable path), the
  effective style. Files: the effective logo (card, else style; none if
  `false`), the background image, the `html` file, the effective
  `card_template`.
- Last, for every scene: the names and bytes of the built-in page templates
  (`annai/assets/*.html`: `caption.html`, `card.html`).

**Consequences.** Equivalent ways of writing the same thing give the same
fingerprints: `".x"` and `{css: ".x"}`, or `3s` and `3`. Editing a caption
(scene, step or verb), the caption font, the accent, a logo, card text or
styling, a template, or a still changes only the compose fingerprint. Editing
steps, holds on a steps scene, `start`, `setup`, hook files, `base_url`,
`blur` or the auth hook changes the record fingerprint. `viewport` is in
both. Changing the order of scenes changes no fingerprint, but makes every
scene `rebuild` (§11.5).

**Not included**, so changing these leaves a scene as it was:

- the app being recorded;
- `title`;
- `browser.executable` and `ANNAI_CHROMIUM`;
- the Chromium and Playwright versions;
- annai's version and its timing constants, except through the
  `RECORD_FORMAT` and `COMPOSE_FORMAT` constants and the built-in templates;
- files loaded by an HTML still, an `html` card or a card template (images,
  stylesheets, scripts);
- sibling modules imported by hooks;
- `--max-size` (recorded in the manifest, ignored by `status`);
- the scenario file name. A renamed scenario gets a new clip directory,
  which makes all its scenes `missing`.

### 11.4 Build manifest

`out/<scenario>.json`, written by a successful build right after the mp4:

```json
{
  "built_at": "2026-12-12T15:04:05.123456+00:00",
  "max_size": 10485760,
  "scenes": {
    "_intro":   {"record": null, "take": null, "compose": "…"},
    "overview": {"record": "…", "take": "…", "compose": "…"}
  }
}
```

- `scenes` lists every scene in build order.
- `record` and `take` come from the sidecar of the clip the build used (not
  the current record fingerprint), so a stale scene that is built stays
  `stale`. They are null for cards and stills.
- `compose` is the compose fingerprint when the build started.
- `max_size` is the `--max-size` byte cap, or null.

A manifest that cannot be read, is not an object, or has no `scenes` object
counts as absent. Manifests written before takes existed have no `take`, so
every scene shows `rebuild` once.

### 11.5 Status

For each scene in build order, the first matching row wins:

| Status | Condition | Hint |
| --- | --- | --- |
| `missing` | A steps scene with no clip, no valid timeline (§11.2) or no format-2 sidecar (§11.3). | `run annai record` |
| `stale` | A steps scene whose sidecar `record_fingerprint` differs from the current record fingerprint. | `re-record` |
| `rebuild` | The mp4 does not exist; or the manifest is absent; or its scene names, in order, differ from the current ones (a scene added, removed, renamed or moved); or this scene's entry differs from `{record, take}` of the current sidecar plus the current compose fingerprint (a new take, or a compose change). | `run annai build (no re-record needed)` |
| `ok` | Otherwise: the mp4 was built from this clip with the current captions, style and files. | none |

Cards and stills are never `missing` or `stale`; before the first build they
are `rebuild`. A re-record with unchanged inputs gives a new take, so the
scene is `rebuild` (not `ok`) until the next build. A build leaves a stale
scene `stale`.

### 11.6 Build

1. **Check.** Compute the status of every scene. If any is `missing`, the
   build fails. If any is `stale`, it warns, or fails with `--strict`; stale
   clips are otherwise used as they are, with today's captions placed at
   their logged step times. Snapshot the manifest entries (§11.4).
2. **Plan**, in build order:
   - steps scene: load its timeline; fail if its viewport differs from the
     scenario's (§10.3); compute caption spans from the scenario captions
     and the hook captions, relative to `start` and clipped to
     `[0, end - start]`;
   - card: a render job for the built-in or template card HTML, or the
     `html` file; duration = the card's `hold` or 3.0 s;
   - still: a render job for an HTML or SVG still (with blur), or nothing
     for a raster image; duration = `hold` or 3.0 s; its caption spans the
     whole still.
   Each distinct caption text is one render job.
3. **Render.** Each job is rendered to `clips/<scenario>/render/<key>.png`
   unless that file exists. `<key>` is a SHA-256 over the job's HTML (or the
   HTML file's resolved path and bytes), viewport, target element,
   transparency, blur radius and selectors, and the built-in templates.
   Headless Chromium (§7.2) starts only if a PNG is missing, so a rebuild
   with unchanged captions needs no browser. Captions are screenshots of the
   caption page's `#wrap` element with a transparent background; cards and
   stills are viewport screenshots.
4. **Compose**, per scene, with MoviePy 2.x:
   - steps scene: cut the clip to `[start, min(end, clip length)]`; fail if
     its frame size is not the viewport; draw, bottom to top, the highlight
     rings, the captions (bottom centre), the click ripples and the cursor
     (§4.3.2–§4.3.10); fade in and out over 0.4 s;
   - card or still: an image clip of the PNG (or the Pillow-fitted raster
     image) for its duration, with its caption, faded in and out over 0.4 s.
5. **Encode.** Concatenate the scenes end to end, with no transitions, and
   encode once: libx264, preset medium, `yuv420p`, `+faststart`, 25 fps, no
   audio, through MoviePy's bundled imageio-ffmpeg binary. All frames MUST be
   the same size; mixed sizes are rejected.
   - **Default:** CRF 23.
   - **With `--max-size S`:** total = the sum of the composed scene
     durations. If total is ≤ 0, the build fails. Otherwise the video
     bitrate is `floor(S × 8 × 0.95 / total)` bit/s, single pass. The result
     is close to S but not guaranteed to be under it.
6. **Install.** The mp4 is written to `out/.<scenario>.part.mp4` and moved
   over `out/<scenario>.mp4`. Then the manifest is written. Then cached PNGs
   in `render/` that this build did not use are deleted.

The build always re-renders the overlay and re-encodes the whole video; it
has no incremental path. On a failure, nothing in `out/` changes and nothing
is pruned (§10.3).

### 11.7 Requirements

- Playwright 1.61 or newer: the recorder reads the video origin from
  `page.screencast` frame timestamps (§3.6), which 1.61 added. The package
  requires `playwright>=1.61`.
- Recording needs Playwright's Chromium and its ffmpeg (`playwright install
  chromium`, or `playwright install ffmpeg` with a custom executable). The
  build needs no system `ffmpeg` or `ffprobe`: MoviePy uses the bundled
  imageio-ffmpeg binary.

---

## 12. Overlay limitations

Until the compositing rework, the cursor, captions, ring and fades were drawn
inside the page. That gave a list of side effects: extra `padding-bottom:
130px` on every `<body>`; an overlay hidden under modal `<dialog>`s and
popovers; a black flash and re-fade on every cross-origin navigation; per
origin caption and cursor state (with a setup-caption leak); a
`data-annai-hl` attribute on highlighted elements; overlay nodes that
`{text: …}` locators could match; a black fade cover; and screenshots that
included the overlay. **All of these are gone.** The page is now recorded
clean and the overlay is composited at build, so none of them apply.

What remains:

- **Blur is in the page.** It is the one thing annai adds to a recorded page
  (§7.4). It stays there on purpose: it must hide data before it reaches a
  frame.
- **The caption bar can cover the page.** Captions are drawn over the bottom
  of the video. `highlight` scrolls its target clear of the bottom
  `CAPTION_CLEARANCE` (140 px), whether or not a caption is showing; other
  verbs do not.
- **Raw waits freeze the ring.** The ring is sampled only during `ctx` waits
  (§4.3.9). Time spent in a raw Playwright wait in a hook leaves the ring at
  its last box, even if the element moved.
- **Raw pointer moves are invisible.** Pointer moves, clicks and presses not
  made through `ctx` are not drawn (§8.3).
- **Ring lag on fast scrolls.** The ring is sampled every 40 ms and moved in
  a straight line between samples. During a fast smooth scroll it can trail
  the page content by up to about one sample (measured: about 15 px, under
  half a frame).
- **The ring ignores stacking.** It is drawn over everything in the page,
  so it shows over a sticky header when its element scrolls underneath one.
- **Page hover state may lag the cursor.** The drawn cursor eases from its
  last position, but Playwright's real pointer may have been elsewhere (for
  example after an internal move inside `click()`); the page's own hover
  styles follow the real pointer and can trail the drawn cursor slightly at
  the start of a glide.
- **The ripple may lead the click.** The click is logged just before
  Playwright's `click()`, which may still wait for the element (§4.3.3).

---

## 13. Open questions / discrepancies

!!! note
    This section is the project's log of gaps between the code, the README
    and the internal design notes, kept with the specification. "README"
    and "design doc" below refer to those files in the repository.

Items marked **[code]** are possible defects or gaps in the code. Items
marked **[doc]** are places where the README or design doc disagree with the
code. Items marked **[decide]** need a design decision.

Each item is marked **Resolved** (with how, and where) or **Open**. Items
1–20 were raised against the in-page overlay (branch `build`, 60c3f7c) and
re-checked against `overlay` at ffaeab2; items 21 and later are new.

1. **[code] Scene-level `caption` and `hold` on step scenes are accepted but
   ignored.** They are also included in the fingerprint, so editing them
   marks the scene stale for no visible change.
   **Resolved:** defined. A steps scene's `caption` is the opening caption
   (shown from the scene start, §4.2; a compose input, so editing it gives
   `rebuild`) and its `hold` is a pause after the last step (§3.5; a record
   input, so editing it gives `stale`).
2. **[decide] A highlight can never be cleared from a scenario.**
   **Resolved:** `highlight: ""` or `highlight: null` (and
   `ctx.highlight(None)`, `ctx.clear_highlight()`) end the ring (§4.3.9). A
   ring also ends on `go`, and when its element is removed or hidden.
3. **[code] `scroll`, `go` and `screenshot` values are not checked at load.**
   **Resolved:** all three are checked at load (§4.3): `go` and
   `screenshot` MUST be non-empty strings, `scroll` a finite number.
4. **[code] `--max-size` parsing is looser than documented.**
   **Resolved:** the parser now takes ASCII digits with an optional
   fraction and unit only (§6.2). `infM`, `1e3K`, `1_000` and `+5` exit 2
   with the usual message. `--max-size` stays a single-pass bitrate target
   (95% of the budget), not a guaranteed limit; this is documented, not a
   defect.
5. **[doc] Not every load error names the key,** although the README says
   they name the scene, step and key.
   **Open (partly resolved).** Now named: scene `caption`, `hold` and
   `still` (`scene '<n>': key '<k>': …`), and every style, card, `go`,
   `scroll` and `screenshot` error. Still not:
   - a non-string scene `start` gives pydantic's raw multi-line message;
   - an extra locator key gives `Extra inputs are not permitted` without
     naming the key;
   - an unknown step key is reported as `unknown verb`;
   - `missing key 'site'` and `missing key 'scenes'` have no file prefix, and
     card errors (`intro: …`) have none either;
   - only the first unknown key (in sorted order) is reported.
6. **[doc] The design doc says timing defaults are tunable in site
   settings.**
   **Resolved:** the design doc now says timing is module constants, not
   settings (§3.7).
7. **[doc] The design doc says a failed scene "leaves no clip".**
   **Resolved:** the design doc now says a failed scene keeps its previous
   good clip, timeline and sidecar (§10.2).
8. **[doc] The design doc's list of fingerprint inputs is incomplete.**
   **Resolved:** the design doc now describes the record and compose
   fingerprints (§11.3).
   - **[decide]** Should the fingerprint also cover the annai version and
     overlay or timing constants, the browser executable, files loaded by
     HTML stills, and sibling modules imported by hooks?
     **Open (partly resolved).** Recorder timing changes are meant to bump
     `RECORD_FORMAT`, compose changes `COMPOSE_FORMAT`, and the built-in
     templates are hashed. The browser executable, files loaded by HTML
     stills, `html` cards and card templates, and hook sibling modules are
     still not covered (the README says so and tells users to re-record or
     edit the HTML file).
9. **[decide] Should screenshots include the overlay?**
   **Resolved:** the page is clean, so `screenshot` and `.fail.png` show the
   raw page (blurred, no cursor, caption or ring) (§4.3.12).
10. **[decide] Where should blur happen?**
    **Resolved:** it stays in the page, as one `<style id="annai-blur">`
    added by an init script, and is applied to HTML and SVG stills at build
    (§7.4). It is the only thing annai adds to a recorded page.
11. **[doc] `caption: null` means different things in different places.**
    As a verb it clears the caption; as a modifier it changes nothing.
    **Open:** the behaviour is unchanged and the README still documents only
    `caption: ""`.
12. **[code] `start` is silently ignored on still scenes, while `setup` runs
    on them.**
    **Resolved:** `start` and `setup` on a still scene are errors at load
    (§3.1). Stills are rendered at build and never open a page.
13. **[code] `title` is validated but never used.** It is not on cards, not
    in video metadata, and not in any fingerprint.
    **Open.**
14. **[code] `site` is not validated.** Any value is converted with `str()`
    and joined into `sites/<value>.yaml`, so `../x` or `a/b` reach outside
    `sites/` or into subfolders, and numbers are accepted.
    **Open.**
15. **[code] `browser.executable` does not search `PATH`.** A bare name is
    resolved against the site directory. The design doc's `~/.cache/...`
    example works because of `~` expansion.
    **Open.**
16. **[code] Locator edge cases.**
    - An out-of-range integer `nth` waits the full 10 s timeout, while
      `"NN%"` fails at once.
    - `nth: true` is turned into 1.
    - `css: ""` and `text: ""` in mapping form pass load.
    - `fill` and `select` convert `value` with `str()`, so `null` becomes
      `"None"`.
    **Open:** unchanged.
17. **[doc] The README's limitation on cross-origin captions is stricter
    than the code.**
    **Resolved:** obsolete. Overlay state is no longer per origin, so
    cross-origin navigation needs no special handling (§12), and the README
    limitation is gone.
18. **[doc] The README says the build trims "to its first visible frame".**
    **Resolved:** the README now says the build trims off setup and the page
    load before each scene starts, which matches §3.3.
19. **[code] Duplicate YAML keys are silently accepted, with the last one
    winning.** For example, two scenes with the same name. This goes against
    the "unknown keys are errors" strictness.
    **Open.**
20. **[doc] Small README gaps.**
    - The `viewport` separator must be a lowercase `x`.
    - Hex `accent` values must be quoted (the README's examples quote them
      but do not say why).
    - `nth` accepts negative integers (the demo uses `nth: -1`, but the
      README only says "an integer index").
    **Open.**
21. **[code] The scene-level `hold` runs outside any phase.** The pause
    after the last step (§3.5) is not wrapped like the steps and `finish`, so
    an exception during it (for example a hook closed the page) is reported
    as `<ExceptionType>: <msg>` rather than a `RecordError`, and no
    `.fail.png` is saved.
    **Resolved:** the hold now runs via `_phase` as phase `hold` (`hold: <msg>`, step index 0), so it is wrapped and screenshotted like `finish`.
22. **[doc] The README describes the timeline as holding "caption changes".**
    Only captions set by hooks (`ctx.caption`) are in the timeline; scenario
    captions are read from the scenario at build (§11.2).
    **Resolved:** README now says the timeline holds hook captions from `ctx.caption` only.
23. **[doc] "Blurred in every scene".** The README's site and scenario
    `blur:` comments say selectors are blurred in every scene. Cards and
    raster stills are never blurred; only recorded pages and HTML/SVG stills
    are (§7.4).
    **Resolved:** README now says `blur:` covers recorded pages and HTML/SVG stills, not cards or raster stills.

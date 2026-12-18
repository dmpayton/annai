# Scenario format reference

This is the normative reference for annai's scenario and base files, hooks,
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
- base files (`extends:`) and the settings blocks they share (§7, §15, §16);
- device, email and SMS scenes (§14), audio and voice (§16) and languages (§17);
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
| base file | A YAML file named by `extends:` that holds settings several scenarios share (base URL, auth hook, browser, style, blur and every other scenario key). It is merged under the scenario (§7). |
| scene | One named unit of the video. Each steps scene is recorded to its own clip, in a fresh browser and context. Cards and stills are not recorded; the build renders them. |
| step | One action inside a scene. |
| verb | The key that says what a step does (`click`, `go`, …). |
| modifier | `caption:` or `hold:` added to a step that has a verb. |
| locator | A description of which element on the page to act on (§5). |
| recorded scene | A scene with steps. Only these are filmed. |
| clip | The recorded video of one steps scene: `.build/<scenario>/clips/<scene>.webm`. It holds the clean page only, no overlay. |
| timeline | The JSON log written with a clip: step start times, pointer samples, clicks, highlight boxes, hook captions, and the scene's `start` and `end` (§11.2). |
| sidecar | The JSON file next to a clip that records its fingerprint and take (§11.3). |
| take | One recording of a scene. Each take gets a fresh id in its sidecar, so a re-record with unchanged inputs is still a different take. |
| manifest | `.build/<scenario>/manifest.json`, written by a successful build: what the mp4 was made of (§11.4). |
| card | A full-screen title page, the reserved scene `_intro` or `_outro`, rendered at build (§9). |
| still | A scene that shows one image or local HTML or `.eml` file instead of running steps, rendered at build. |
| SMS scene | A scene with an `sms:` key: a text-message screen drawn from the YAML, rendered at build (§14.5). |
| device | `desktop`, `phone` or `tablet`: how a scene is filmed and framed (§14.1). |
| hook | A Python file loaded by path that defines `setup`, `step` or `cookies` (§8). |
| scene start | The first filmed moment of a recorded scene (timeline `start`): when the `start:` page has loaded, or just before the first step (§3.3). The build cuts everything before it. |
| scene end | The timeline `end`: after the last step, the scene `hold`, a settle pause and the fade-out time (§3.5). The build cuts everything after it. |

### 1.3 File discovery

- The scenario path is given on the command line. It is resolved to an
  absolute path, with symlinks resolved. The scenario dir is its parent.
- Base files are the paths in the scenario's `extends:` (one path or a list),
  each relative to the file that names it. A base MUST stay inside the scenario
  dir (§7.6). A scenario without `extends:` has no base file.
- Everything a build keeps (clips, timelines, sidecars, the render cache, the
  voice cache and the manifest) goes in
  `<scenario dir>/.build/<scenario name>/`. The video goes to
  `<scenario dir>/out/<scenario name>.mp4`; `out/` holds only the final
  videos. Both directories are created when needed (§11.1). The name `.build`
  is fixed.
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
| `auth.hook` | the file that holds it (a base file or the scenario) | that file's dir | no |
| `browser.executable` | the file that holds it | that file's dir; a bare name with no `/` (like `chromium`) is instead searched on `PATH` at launch (§7.2) | no |
| `style.logo`, `style.card_template` | a base file | the base file's dir | yes |
| `extends` | the file that names it | that file's dir | yes |

A file checked at load can still disappear before the build reads it; that
is an error at build (§10.3).

`start` and `go` take URLs, not file paths (§4.3.1). `screenshot` takes a
name, not a path (§4.3.12).

---

## 2. Scenario file

The file MUST be YAML (it is parsed with a safe loader) with a mapping at
the top level. A key that appears twice in the same mapping is an error:
`scenario <path>: line <n>: duplicate key '<k>'` (or `base file <path>: ...`).

### 2.1 Top-level keys

The only allowed top-level keys are those below. Any other key is an error
at load: `scenario <path>: unknown key '<k>'`. When there are several unknown
keys, only the first in sorted order is reported.

| Key | Type | Req. | Default | Validation | Meaning |
| --- | --- | --- | --- | --- | --- |
| `base_url` | string | REQUIRED (here or in a base file) | – | MUST be present once the files are merged, else `missing key 'base_url'`. Not checked as a URL. | Base for relative `start` and `go` values (§4.3.1). |
| `extends` | path \| list of paths | optional | none | Each file MUST exist, be YAML, stay inside the scenario dir and not form a cycle (§7.6). | Base files merged under this scenario (§7). |
| `scenes` | mapping | REQUIRED | – | Non-empty mapping, else `missing key 'scenes' (expected a mapping of scenes)`. | Scenes in build order (§2.3, §3). |
| `title` | string \| null | optional | null | Must be a string. | Written to the output mp4 as its `title` metadata tag (`-metadata title=…`). No title, no tag. It is not shown on cards and is not in the fingerprint (§11.3); the build always re-encodes the video, so a changed title still reaches the next build. |
| `viewport` | string | optional | `1920x1080` | §2.2 | The desktop browser viewport. With no `output` block it is also the clip and video size (§15.5). |
| `intro` | mapping \| null | optional | null | Card schema (§9) | Adds the reserved scene `_intro`. |
| `outro` | mapping \| null | optional | null | Card schema (§9) | Adds the reserved scene `_outro`. |
| `blur` | list of strings \| null | optional | `[]` | Must be a list of strings. The selectors themselves are not checked. | CSS selectors to blur, added to the base files' `blur` (§7.4). |
| `style` | mapping \| null | optional | none | Same keys and rules in a base file and in the scenario (§7.4, §15); paths resolve against the file that holds them. Not a mapping: `scenario <path>: 'style' must be a mapping`. Unknown key: `scenario <path>: unknown key 'style.<k>'`. Other errors are prefixed `style: `. | Merges over the base's style key by key (§7.5). |
| `auth`, `browser` | mapping \| null | optional | none | §7.1 | An auth hook and a browser executable (§7.2, §7.3). |
| `timing`, `output`, `audio` | mapping \| null | optional | defaults | §15, §16 | Pauses and fades, the video's size and formats, music and voice. |
| `languages` | list of strings | optional | none | §17 | Film the scenario once per language. |
| `device`, `devices` | string, mapping | optional | `desktop` | §14.1 | The default device of every scene, and the presets' sizes. |

Keys are checked in this order, and the first failure is reported:

1. unknown top-level keys, then `blur`, in the scenario and in each base file
   (a `site:` key gets a migration message, §7.7);
2. the base files, merged under the scenario (all of §7), and `languages` (§17);
3. `scenes` (missing or empty);
4. `base_url` is present (its value is validated later, with `viewport`);
5. `auth` and `browser`, then the settings blocks (`timing`, `output`,
   `audio`, `style`, §15 and §16);
6. `device`, then `devices` (§14.1);
7. the flat `style` keys;
8. `intro`, then `outro`;
9. each scene in file order;
10. the `Site` model (`base_url` and `blur`), then `viewport`, then `title`;
11. SMS scenes against their device (§14.5), then the cross-checks of the
    settings: `voice: captions` against `audio.tts` (and on cards), then zoom
    factors against `max_scale`.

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
other key gives `scene '<n>': unknown key '<k>'` (the first in sorted order).

| Key | Type | Default | Applies to | Meaning |
| --- | --- | --- | --- | --- |
| `steps` | list of step mappings | – | steps scenes | The steps (§4). |
| `still` | path | – | still scenes | Image, `.svg`, or `.html`/`.htm` file shown full screen (§3.2); an email scene's still may also be an `.eml` file (§14.4). Resolved against the scenario dir; MUST exist at load. |
| `start` | string | null | steps scenes | First page to load (§3.3). An empty string means no start page. An error at load on a still scene. |
| `setup` | path | null | steps scenes | Hook file defining `setup(ctx)` (§3.4, §8). An error at load on a still scene. |
| `caption` | string \| null | null | both | Steps scene: the opening caption, shown from the scene start until a step replaces or clears it. Still scene: the caption shown for the whole still. |
| `hold` | duration | none (steps), `timing.still_hold`, 3.0 s (still, SMS) | all kinds | Steps scene: a pause after the last step, before the scene ends (§3.5). Still or SMS scene: how long it is shown; MUST be greater than 0. |
| `style` | mapping \| null | null | all kinds | Per-scene overrides of the `caption`, `cursor`, `highlight` and `zoom` blocks only (§15). Not a mapping: `scene '<n>': 'style' must be a mapping`. A flat style key (`accent`, `logo`, ...) or any other block: `scene '<n>': style: key '<k>' is not allowed in a scene`. |
| `voice` | path \| `captions` \| `false` \| null | null | all kinds | The scene's narration: an audio file, the captions read aloud, or silence (§16.1). A file MUST exist, else `scene '<n>': key 'voice': file not found: <path>`; any other value: `scene '<n>': key 'voice': must be a file path, 'captions' or false`. |
| `device` | `desktop` \| `phone` \| `tablet` \| null | null | all kinds | The device the scene is filmed on, or shown on (§14.1). Else `scene '<n>': key 'device': must be one of desktop, phone, tablet, got <v>`. |
| `email` | mapping \| null | null | still scenes | The header of an email scene: `from`, `to`, `subject`, `date` (§14.4). Needs an `.html`, `.htm` or `.eml` still. |
| `sms` | mapping \| null | null | SMS scenes | A phone messaging screen drawn from YAML (§14.5). Needs `device: phone` or `tablet`. |

### 3.1 Still or steps, never both

These checks use truthiness, so `still: ""` and `steps: []` count as absent.
A scene is a steps scene, a still scene or an SMS scene. The checks run in
this order:

- `sms` (when non-null) with `still`, `steps`, `start`, `setup` or `email`:
  `scene '<n>': 'sms' cannot be combined with '<k>'`.
- If both `still` and `steps` are present: `scene '<n>': cannot have both
  'still' and 'steps'`.
- If neither is present and the scene has no `sms`: `scene '<n>': needs either
  'still' or 'steps'`.
- If `steps` is present but is not a list: `scene '<n>': 'steps' must be a list`.
- `start` or `setup` on a still scene: `scene '<n>': 'start' is not allowed
  on a still scene` (or `'setup'`).
- A non-string `caption`: `scene '<n>': key 'caption': must be a string`.
- An invalid `hold`: `scene '<n>': key 'hold': invalid duration: <v>`.
- A still `hold` of 0: `scene '<n>': key 'hold': must be greater than 0 on a
  still, got <v>`; on an SMS scene `... on an SMS scene, got <v>`. On a steps
  scene `hold: 0` is allowed (no pause).
- A missing still file: `scene '<n>': key 'still': file not found: <path>`;
  a non-string `still`: `scene '<n>': key 'still': must be a file path`.
- A bad `style`, `voice`, `device`, `email` or `sms` value is an error with
  the messages of the keys' own sections (§14, §15, §16).
- A non-string `start` is an error at load: `scene '<n>': key 'start': must be
  a path or URL`.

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

The pauses and fades quoted in §3 and §4 (0.4 s fades, the 0.9 s settle, glide
and click pauses, a 3 s hold for stills and cards) are the defaults of the
`timing` block (§15.2); a scenario may change them.

### 3.6 Recording environment (per scene)

Every steps scene runs in its own environment:

- A fresh headless Chromium browser and context. The executable is chosen as
  in §7.2.
- Viewport set to the scenario's `viewport`, with `device_scale_factor` set
  by `output.scale` (default 1). The video is recorded at the viewport size
  times that scale. A phone or tablet scene gets a touch context at the
  device's size instead (§14.1). A scenario with `languages:` starts the
  browser with that language as its locale (§17).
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
  the shift is 0. This needs Playwright 1.66 or newer (§11.7).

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
| `DEFAULT_HOLD` | 3.0 s | default still hold (`timing.still_hold`, §15.2) |
| `CARD_HOLD` | 3.0 s | default card hold (`timing.card_hold`, §15.2) |
| `CAPTION_CLEARANCE` | 140 px | bottom band treated as hidden behind the caption bar (§4.3.9) |
| `FPS` | 25 | output frame rate |
| drag release pause | 0.2 s | between reaching the drop point and releasing |
| lead-in limit | 2 s | longest wait for the video's first frame (§3.6) |

---

## 4. Steps

### 4.1 Grammar: how the verb is chosen

A step MUST be a mapping, else `step must be a mapping`. Let K be the step's
keys other than `caption`, `hold` and `zoom`.

1. Every key in K MUST be a verb from this list: `go`, `click`, `hover`,
   `fill`, `select`, `drag`, `scroll`, `highlight`, `caption`, `hold`,
   `wait_for`, `screenshot`, `run`, `zoom`. Otherwise: `unknown verb '<k>'`.
2. K MUST NOT have more than one key, else `more than one verb: 'a', 'b'`.
3. The verb is chosen as follows:
   - If K has one key, that key is the verb, and `caption`, `hold` and `zoom`
     (if present) are modifiers.
   - If K is empty and `caption` is present, the verb is `caption`, and
     `hold` and `zoom` (if present) are modifiers.
   - If K is empty and `hold` is present (no `caption`), the verb is `hold`,
     and `zoom` (if present) is a modifier.
   - If K is empty and only `zoom` is present, the verb is `zoom`: a step of
     its own that does nothing in the browser (§15.7).
   - If the step is empty: `empty step`.
4. `hold`, when present, MUST be a valid duration (§6.1), else
   `key 'hold': invalid duration: <v>`. An explicit `hold: null` is invalid.
5. `caption`, when present, MUST be a string or null, else
   `key 'caption': must be a string`.
6. `zoom`, as the verb or as a modifier, MUST be a number from 1 to 4 or the
   string `out` (1 means out), else `key 'zoom': must be a number from 1 to 4
   or 'out', got <v>`. `zoom: null` is an error. The scene's own `max_scale`
   (§15.7) is checked once the scenario is built: `scene '<n>', step <i>: key
   'zoom': must be a number from ...`.

So `caption` and `hold` can never be modifiers of each other. A step with
only `caption` and `hold` is a `caption` step with a `hold` modifier. `zoom`
is a modifier of any verb, and a verb on its own; on a `caption` or `hold`
step it is a modifier.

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

`value: null` (or an empty `value:`) is rejected at load: `key 'fill': 'value'
must not be null`. Otherwise the value goes through `str()`: `true` becomes
`"True"`, and an unquoted date `2026-12-19` becomes `"2026-12-19"`. The
same holds for `select`.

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
- a 4 px border whose corner radius follows the element's own `border-radius`
  (its largest corner, as measured when the ring began) plus the padding, so the ring
  hugs a rounded element like a focus outline; the spotlight's corners (§15.4) match
  the ring's. A recording made before the radius was logged keeps a fixed 10 px;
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
- The file is written to `.build/<scenario>/clips/<scene>-<name>.png`.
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
- No other keys are allowed. The error names the key: `key 'click': unknown
  key 'foo'`.
- In mapping form, an empty or blank `css`, `text` or `role` is rejected at
  load: `'css' must not be empty`.
- `role` values are not checked at load.
- `nth` MUST be an integer or a string matching `^\d+%$`. Otherwise:
  `nth must be an index or 'NN%', got '<v>'`. A quoted number such as `"3"`
  is rejected, and so are `true`, `false` and decimals such as `2.0`.
- Error details are joined with `; ` and prefixed `key '<verb>': ` (for
  example `key 'drag.to': ...`).

### 5.3 Resolution and waiting

Locators always pick a single element. If several elements match and no
`nth` is given, the first in document order is used. Several matches are
never an error.

| `nth` | Resolution | Waiting |
| --- | --- | --- |
| absent | first match | Lazy: the action waits for the element as usual (10 s). |
| int ≥ 0 | the match at that index | Lazy: the action waits for that match to appear (10 s), so a list that fills in late works. If it never does, the step fails with `nth: 5 but only 3 elements match css 'li'`. |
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
  `"5."` (quoted; unquoted `5.` is the YAML float 5.0 and is accepted), `3S`, `1m`, and `1e3` (which PyYAML reads as a string).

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

## 7. Base files and `extends`

A base file holds settings that several scenarios share. A scenario names it
with `extends:` (one path, or a list). A base takes the same keys as a
scenario (§2.1) and MUST be a YAML mapping; unknown keys are errors there too.
Only the merged result has to be a complete scenario: a base needs no
`scenes`, `title` or `base_url`, but `base_url` and `scenes` are required once
everything is merged. Paths in a base are resolved against that base file's
own directory (§1.4). Errors in a base are prefixed `base file <path>: `;
an unreadable one is `cannot read base file <path>: <reason>`. A mistake that
shows only after the merge is reported as `scenario <path> (with bases): ...`.

### 7.1 Keys

The keys of a base file are those of the scenario (§2.1): `title`, `extends`,
`base_url`, `auth`, `browser`, `viewport`, `intro`, `outro`, `scenes`, `blur`,
`style`, `timing`, `output`, `audio`, `languages`, `device` and `devices`.
The sections `auth`, `browser` and `style` MUST be mappings (or null), else
`'<section>' must be a mapping`. Unknown keys at any level are errors:
`unknown key '<k>'` or `unknown key '<section>.<k>'`.

| Key | Type | Req. | Default | Meaning |
| --- | --- | --- | --- | --- |
| `base_url` | string | REQUIRED (after merging) | – | Base for relative `start` and `go` values (§4.3.1). It is not checked as a URL. |
| `blur` | list of strings | optional | `[]` | Selectors to blur in every scene (§7.4). |
| `auth.hook` | path | optional | none | Hook defining `cookies(ctx)` (§7.3). |
| `browser.executable` | path | optional | none | Chromium binary (§7.2). |
| `style.caption_font` | string | optional | default stack | Caption and card font (§7.4). |
| `style.accent` | string | optional | `#2563eb` | Ring, click ripple, card accent bar and default card background (§7.4). |
| `style.logo` | path \| `false` | optional | none | Image shown on cards (§9). MUST exist. `false` hides a logo (§7.5). |
| `style.card_template` | path | optional | none | HTML file that replaces the built-in card page (§9.3). MUST exist. |

The other `style` keys (`caption`, `caption_template`, `cursor`, `highlight`,
`zoom`, `frame`) are in §15.

### 7.2 Browser executable

The browser is chosen in this order, and the first one set wins:

1. the `browser.executable` setting (a base file's or the scenario's). A bare
   name with no `/` (`chromium`, `google-chrome`) is looked up on `PATH` when
   the browser is launched (record, or a build that renders); loading, `status`
   and builds with nothing to render do not need it. If it is not found the
   launch fails with `key 'browser.executable': 'x' was not found on PATH`. An
   empty value (or `.` or `..`) is rejected at load. A value written as a bare
   name that meant a file next to the scenario (`executable: chrome`) must now be
   written `./chrome`. Any value with a `/` or a leading `~` is a path, resolved as in
   §1;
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

The same `style` keys are allowed in a base file and in the scenario
(§2.1); paths resolve against the file that holds them. Values are checked
at load, and an invalid one is an error at load naming the key, for example
`base file <path>: style: key 'accent': invalid colour '<v>'` or
`style: key 'caption_font': invalid font '<v>'`.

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

- The base files' `blur` lists and the scenario's `blur` list are added together: the bases' selectors first, then the scenario's, duplicates dropped. A scenario cannot remove a selector a base blurs, and `blur: []` does not clear it.
- During recording, an init script adds one `<style id="annai-blur">` to
  every document, with one `<selector>{filter:blur(9px) !important}` rule
  per selector. It is re-inserted if the page removes it or replaces its
  `<html>` element. It applies inside top-layer elements (modal dialogs,
  popovers) too. This style is the only thing annai adds to a recorded page.
- At build, the same rules are added to HTML and SVG stills and to email bodies
  before they are rendered. Raster stills, cards and SMS screens are not blurred.
- Blur is in the pixels before they reach the clip: the raw `.webm` never
  holds the unblurred element.
- An invalid selector only disables its own rule.
- Selectors are not checked at load.

### 7.5 Style precedence

Each style key is resolved on its own:

1. the scenario `style` value, if set (not null);
2. otherwise the base file's `style` value (a later base over an earlier one);
3. otherwise the default.

For cards, a card's own key comes first (§9.2): card, then scenario
`style`, then base `style`, then the default. `logo: false` at any level
hides the logo inherited from the levels below it. Captions use the
effective `caption_font`; the ring and ripple use the effective `accent`.

### 7.6 Merge rules

`extends:` takes one path or a list. Later entries win over earlier ones, and
the file that names them wins over all of them. A base may extend another
base. A cycle is an error naming the files in the loop
(`extends: cycle: tour.yaml -> base.yaml -> tour.yaml`). The path MUST stay
inside the scenario dir (the folder of the file `annai` runs on, and below it):
`..` escapes and symlinks that point out are errors.

- Mappings merge key by key (`style`, `timing`, `output`, `audio`, `auth`,
  `browser`, `devices` and every nested block).
- Lists and scalars replace the base's value; `steps` and `formats` are never
  appended to.
- `blur` is the exception: it adds up (§7.4).
- `null` keeps the base's value; it does not unset it. To switch something off
  give an explicit value (`logo: false`, `music_volume: 0`).
- `scenes` merge by name: the base's scenes first, in order, then the
  scenario's new ones. A scene with the same name replaces the base's scene
  whole. A `null` scene is an error.
- `intro` and `outro` cards merge key by key, so a scenario cannot swap a
  base's text card for an `html:` card or drop its `background`.
- `languages:` and per-language sets are merged first and resolved once, on the
  result (§17).

Fingerprints follow the merged result, so editing a base re-records or
rebuilds exactly what the same edit in the scenario would (§11.3).

### 7.7 The old `site:` key

`site: <name>` is an error: `key 'site': site files are gone: move
sites/<name>.yaml into a base file and add "extends: <base>.yaml"`. To migrate,
move `sites/<name>.yaml` next to the scenario as a base file, fix its relative
paths and replace `site: <name>` with `extends: <base>.yaml`. Nothing is
re-recorded or rebuilt.

---

## 8. Hooks

### 8.1 Hook functions

| Hook | Declared by | Function | Called | Return value |
| --- | --- | --- | --- | --- |
| setup | scene `setup:` | `setup(ctx)` | once per steps scene, before filming (§3.4) | ignored |
| step | step `run:` | `step(page, ctx)` (where `page` is `ctx.page`) | when the step runs (§4.3.14) | ignored |
| auth | `auth.hook` | `cookies(ctx) -> list[dict]` | once per steps scene, first, not filmed (§7.3) | cookies to add |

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
| `base_url` | attribute | The scenario's merged `base_url`. |
| `lang` | attribute | The language being recorded as a canonical tag (`"es-US"`), or `None` without `languages:`. `ANNAI_LANG` holds the same tag in the environment while a hook runs (§17). |
| `device` | attribute | `"desktop"`, `"phone"` or `"tablet"` (§14.1). |
| `touch` | attribute | True on a phone or tablet, where `ctx.click` taps. |
| `timing` | attribute | The scene's resolved `timing` block (§15.2). |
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
| `hold` | duration (§6.1) | How long the card is shown, fades included. MUST be greater than 0. Default `timing.card_hold` = 3.0 s (§15.2). |
| `voice` | path \| `false` \| null | The card's narration: an audio file played over the card, or `false` for silence (§16.1). A file MUST exist. `captions` is an error: `intro: key 'voice': cards have no captions to speak`. |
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

Errors read `intro: …` or `outro: …`, after the `scenario <path>: ` prefix every load error gets (§10.1).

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

**What happens.** The scenario and its base files are fully loaded before
anything else happens. The first problem found is reported on stderr as one
message, and the process exits 2.

**Message forms.** Every load error starts with the file it came from: `scenario <path>: ` (or `base file <path>: `), then the form below. The table leaves that prefix out except where it matters.

| Source | Form |
| --- | --- |
| file I/O | `cannot read scenario <path>: <reason>` / `cannot read base file <path>: <reason>` |
| YAML | `scenario <path>: invalid YAML: <detail>` / `base file <path>: invalid YAML: <detail>` |
| top level | `scenario <path>: expected a mapping at top level`, `scenario <path>: unknown key '<k>'` (several: `unknown keys 'a', 'b'`), `scenario <path>: missing key 'base_url'`, `key 'site': site files are gone: …` (§7.7), `extends: cycle: …`, `scenario <path>: missing key 'scenes' (expected a mapping of scenes)` |
| viewport | `viewport: …` (§2.2) |
| style | `scenario <path>: 'style' must be a mapping`, `scenario <path>: unknown key 'style.<k>'`, `style: key '<k>': …` (§7.4) |
| cards | `intro: …` / `outro: …` (§9.1) |
| scene | `scene '<n>': <detail>` (§2.3, §3.1), including `scene '<n>': key '<k>': …` |
| step | `scene '<n>', step <i>: <detail>`, where detail is `key '<k>': …`, `unknown verb '<k>'`, `more than one verb: …`, `empty step` or `step must be a mapping` |
| other fields | `scenario <file name>: <dotted.loc>: <msg>[; …]` for `title`, `blur` |
| base file | `base file <path>: <detail>` (§7), including `base file <path>: style: key '<k>': …`; after merging, `scenario <path> (with bases): <detail>`; with languages, a message that names the language (§17) |
| settings blocks | `style: key 'caption.size': must be a whole number from 12 to 96, got 3000` and the like, naming the dotted key (§15, §16) |
| device, email, SMS | `scene '<n>': key 'sms.name' is required` and the like (§14) |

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

Cards, stills, email scenes and SMS scenes are never recorded, so they cannot fail here; their errors
come at load or at build.

**When a scene fails** in any phase except `save` or a `browser` failure
before the page exists:

- the page is saved as a screenshot to `.build/<scenario>/clips/<scene>.fail.png`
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
| `annai record SCENARIO [SCENE…] [--lang TAG]` | per recorded scene: `✓ <scene> <secs>s` (stdout, 1 decimal place) or `✗ <scene> <message>` (stderr); per card, still, email or SMS scene: `- <scene> (rendered at build)` (stdout); with languages, one block per language headed by its tag | 0 if every recorded scene succeeded; 1 if any failed; 2 on a load error or an unknown scene name |
| `annai status SCENARIO [--lang TAG]` | one line per scene in build order: `<name padded>  <state padded>  <hint>` (§11.5), trailing spaces removed | 0; 2 on a load error |
| `annai build SCENARIO [--strict] [--max-size SIZE] [--lang TAG]` | the output path on stdout (then the webm and gif paths, if `output.formats` lists them); `warning: <msg>` on stderr | 0 on success; 1 on a `BuildError` or a failed voice download; 2 on a bad `--max-size` (checked before the scenario is loaded), a bad `--lang` or a load error |
| `annai voices [NAME…] [--get]` | the engines and voices annai finds, or the named voices, or download progress (§16.2) | 0; 1 on a failed download, an unknown name or a voice that is not installed; 2 on `--get` with no name, or a name that is not `NAME`, `piper:NAME` or `hub:SLUG` (without `--get`) |

More detail:

- **Usage errors.** Typer or Click usage errors (missing argument, unknown
  option) exit 2.
- **`record` name check.** All names are checked before anything is
  recorded. An unknown name gives `unknown scene(s): a, b. Valid scenes:
  …`. Valid names include `_intro` and `_outro` when they are defined.
- **`record` order.** Named scenes are recorded in the order given, and a
  name given twice is recorded twice. With no names, every scene is recorded
  in build order. Cards, stills, email and SMS scenes are skipped (no browser is started for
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
| `.build/<scenario>/clips/<scene>.webm` | record | The clip: Playwright's video of the clean page at the viewport size, including the lead-in before the scene start and the time after the scene end. Steps scenes only. |
| `.build/<scenario>/clips/<scene>.timeline.json` | record | The timeline (§11.2). |
| `.build/<scenario>/clips/<scene>.json` | record | Sidecar (§11.3). |
| `.build/<scenario>/clips/<scene>.fail.png` | record (on failure) | Failure screenshot. Removed after the next successful record of that scene. |
| `.build/<scenario>/clips/<scene>-<name>.png` | `screenshot` step | Never removed by annai. |
| `.build/<scenario>/clips/render/<key>.png` | build | Render cache: captions, cards, stills, email and SMS screens, frames (§11.6). |
| `.build/<scenario>/voice/<key>.wav` | build | Spoken captions made by `audio.tts`, keyed by the engine setting and the text (§16.2). |
| `out/<scenario>.mp4` | build | Output video. Replaced by each successful build. |
| `out/<scenario>.webm`, `out/<scenario>.gif` | build | The other `output.formats`, transcoded from the mp4 (§15.5). |
| `.build/<scenario>/manifest.json` | build | Build manifest (§11.4). |

Temporary files, removed on success and on failure:
`.build/<scenario>/clips/.<scene>.webm.part`, `.<scene>.timeline.json.part`,
`.<scene>.json.part`, `render/<key>.png.part`, `out/.<scenario>.part.mp4`
and `.build/<scenario>/.manifest.json.part`. Every JSON file is written to its `.part`
file and moved into place, so a reader sees the old file or the new one,
never a torn write.

With `languages:` every path under `.build/<scenario>/` and `out/` gains the language: `.build/<scenario>/<lang>/…` and `out/<scenario>.<lang>.<ext>` (§17).

Projects built before `.build/` existed keep their `clips/<scenario>/[<lang>/]` folders and `out/<scenario>[.<lang>].json`. The first command that reads or writes a scenario's files (`status`, `record`, `build`) moves them into the layout above, once. Nothing is copied or deleted, nothing becomes stale, and the old folders are removed when they end up empty. The move prints one line on stderr; `screenshot` PNGs move too (to `.build/<scenario>/clips/`). A move that fails makes the command exit 1 with `cannot move <old> to <new>: <reason>; move it by hand`, and the next run resumes. Add `.build/` and `out/` to `.gitignore`.

Cards, stills, email scenes and SMS scenes have no clip, timeline or sidecar. Clips left over from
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
  "highlights": [{"boxes": [[4.120, 300, 250, 500, 120]], "until": 7.500, "radius": 8.0}]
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
| `highlights` | One entry per ring: `boxes` are `[t, x, y, w, h]` samples, `until` is when it ended (§4.3.9). `radius` (optional) is the element's corner radius in CSS px: the largest of its four corners, a percentage resolved against the short side, clamped to half the short side. Absent or `null` in files recorded before it was logged (the ring then keeps a fixed 10 px); a negative or non-finite value makes the timeline unreadable. |

**Clock.** Times are seconds, rounded to 3 decimals, on a monotonic clock.
t = 0 is the video's first frame (§3.6), so a time in the timeline is a time
in the clip. Positions, boxes and the highlight radius are viewport CSS pixels. A constant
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
no `"format": 2`, it is treated as absent. Sidecars written by older
versions of annai therefore count as absent, and their scenes are `missing`
until re-recorded.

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

**Record fingerprint** (steps scenes only; `None` for cards, stills, email and SMS scenes):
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
  5. the base files' `blur`;
  6. the scenario's `blur`;
  7. the `auth.hook` path;
  8. with `languages:`, the language; on a phone or tablet scene, the device;
  9. the record-side settings: `timing.glide_speed`, `glide_min`, `glide_max`,
     `click_pause`, `scroll_pause`, `settle`, `drag_pause` and `step_hold`,
     `output.scale`, and `style.caption.position` for a scene with a
     `highlight` or `run` step or a `setup`.
- Parts 2 and 3 also leave out the step `zoom:` key and the value of a `zoom`
  step (a `zoom` step itself counts, like a `caption` step). On a phone or
  tablet scene `viewport` is the page viewport: the device screen less its
  status and address bars (`style.frame.url: false` makes it taller).
- Files, in order: `setup`, each `run` file in step order, `auth.hook`.
- Style is not included, except as listed in part 9.

**Compose fingerprint** (every scene): what changes only the overlay or an
image clip. A mismatch with the manifest makes the scene `rebuild`.

- Parts for every scene: `COMPOSE_FORMAT` (1); `viewport`; the effective
  caption font and accent after sanitising (§7.4, §7.5); the compose-side
  settings (the rest of `timing`, `output`, `audio`, `style.caption`, `cursor`,
  `highlight`, `zoom` and `frame`, §15, §16); the language; and whether a
  framed scene is laid out around its caption (a hook caption counts).
- Steps scene: the scene `caption` and, for each step, `[index, caption]`
  (the `caption` verb's text or the step's `caption` modifier).
- Still: its path, `hold` and `caption`; for `.html`, `.htm` and `.svg`
  stills also the base files' and the scenario's `blur` lists. File: the still.
- Email scene: the still's file (an `.eml`'s bytes), the `email:` header fields
  and the device. SMS scene: every key under `sms:`, and the device. Touch
  scene: the device, its screen size and bars.
- Card: the card's fields (an image `background` as a portable path), the
  effective style. Files: the effective logo (card, else style; none if
  `false`), the background image, the `html` file, the effective
  `card_template`.
- Last, for every scene: the names and bytes of the built-in page templates
  (`annai/assets/*.html`: `caption.html`, `card.html`, `mail.html`,
  `device.html`, `frame.html`, `sms.html`). Spoken captions add the preset
  string (or argv), the bytes of a piper voice's `.onnx.json` and the size of
  its `.onnx`, never where it is installed (§16.2).

**Consequences.** Equivalent ways of writing the same thing give the same
fingerprints: `".x"` and `{css: ".x"}`, or `3s` and `3`. Editing a caption
(scene, step or verb), the caption font, the accent, a logo, card text or
styling, a template, or a still changes only the compose fingerprint. Editing
steps, holds on a steps scene, `start`, `setup`, hook files, `base_url`,
`blur`, the auth hook or a record-side setting changes the record fingerprint. `viewport` is in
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

`.build/<scenario>/manifest.json` (`.build/<scenario>/<lang>/manifest.json` for a language), written by a successful build right after the mp4:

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
  `stale`. They are null for cards, stills, email and SMS scenes.
- `compose` is the compose fingerprint when the build started.
- `max_size` is the `--max-size` byte cap, or null.

A manifest that cannot be read, is not an object, or has no `scenes` object
counts as absent. A manifest entry with no `take` (written by an older
annai) does not match, so that scene shows `rebuild` until the next build.

### 11.5 Status

For each scene in build order, the first matching row wins:

| Status | Condition | Hint |
| --- | --- | --- |
| `missing` | A steps scene with no clip, no valid timeline (§11.2) or no format-2 sidecar (§11.3). | `run annai record` |
| `stale` | A steps scene whose sidecar `record_fingerprint` differs from the current record fingerprint. | `re-record` |
| `rebuild` | The mp4 does not exist; or the manifest is absent; or its scene names, in order, differ from the current ones (a scene added, removed, renamed or moved); or this scene's entry differs from `{record, take}` of the current sidecar plus the current compose fingerprint (a new take, or a compose change). | `run annai build (no re-record needed)` |
| `ok` | Otherwise: the mp4 was built from this clip with the current captions, style and files. | none |

Cards, stills, email scenes and SMS scenes are never `missing` or `stale`;
before the first build they are `rebuild`. A re-record with unchanged inputs gives a new take, so the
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
     `html` file; duration = the card's `hold` or `timing.card_hold`;
   - still: a render job for an HTML or SVG still (with blur), or nothing
     for a raster image; duration = `hold` or `timing.still_hold`; its
     caption spans the whole still;
   - email scene: a render job for the mail window (desktop) or the header
     strip and body (touch), §14.4;
   - SMS scene: a render job for the messaging screen, §14.5;
   - framed scenes (a browser or plain window, a mail window, a phone or
     tablet) also get a frame render, and the frame and caption are laid out
     together, §14.6.
   Each distinct caption text is one render job.
3. **Render.** Each job is rendered to `.build/<scenario>/clips/render/<key>.png`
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
     (§4.3.2–§4.3.10); fade in and out over `timing.fade`;
   - card or still: an image clip of the PNG (or the Pillow-fitted raster
     image) for its duration, with its caption, faded in and out over `timing.fade`.
   The page, spotlight, ring, ripple and cursor move with the camera when
   `zoom` is active; captions, frames and fades stay put (§15.7).
5. **Encode.** Concatenate the scenes end to end, with no transitions, and
   encode once: libx264, preset medium, `yuv420p`, `+faststart`, 25 fps,
   with AAC audio when `audio` is configured (§16), through MoviePy's bundled imageio-ffmpeg binary. All frames MUST be
   the same size; mixed sizes are rejected.
   - **Default:** CRF 23.
   - **With `--max-size S`:** total = the sum of the composed scene
     durations. If total is ≤ 0, the build fails. Otherwise the video
     bitrate is `floor(S × 8 × 0.95 / total)` bit/s, single pass. The result
     is close to S but not guaranteed to be under it. `--max-size` applies to
     the mp4 only.
   - **Other formats.** `output.formats` may add `webm` (VP9, Opus when there
     is audio) and `gif`, both transcoded from the finished mp4 (§15.5).
6. **Install.** The mp4 is written to `out/.<scenario>.part.mp4` and moved
   over `out/<scenario>.mp4`. Then the manifest is written. Then cached PNGs
   in `render/` that this build did not use are deleted.

The build always re-renders the overlay and re-encodes the whole video; it
has no incremental path. On a failure, nothing in `out/` changes and nothing
is pruned (§10.3).

### 11.7 Requirements

- Playwright 1.66 or newer: the recorder reads the video origin from
  `page.screencast` frame timestamps (§3.6). The package requires
  `playwright>=1.66`.
- Recording needs Playwright's Chromium and its ffmpeg (`playwright install
  chromium`, or `playwright install ffmpeg` with a custom executable). The
  build needs no system `ffmpeg` or `ffprobe`: MoviePy uses the bundled
  imageio-ffmpeg binary.

---

## 12. Overlay limitations

The page is recorded clean and the overlay is composited at build. These
limits remain:

- **Blur is in the page.** It is the one thing annai adds to a recorded page
  (§7.4). It stays there on purpose: it must hide data before it reaches a
  frame.
- **The caption bar can cover the page.** In an unframed scene captions are
  drawn over the bottom of the video (a framed scene is laid out around its
  caption, §14.6). `highlight` scrolls its target clear of the bottom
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

## 13. Known limitations

Behaviour that may surprise you. These are how annai works today; some may
change.

1. **With `extends`, an error may not say which file wrote the key.** Every load
   error starts with `scenario <path>:` (a base file's own errors with `base file
   <path>:`). When the scenario extends base files, errors found after the merge
   read `scenario <path> (with bases): …`, and the key may be in any of them.
2. **`caption: null` depends on where it is.** As a verb it clears the
   caption; as a modifier on another verb it leaves the caption unchanged
   (§4.1). Use `""` to clear.
3. **`extends:` paths are checked, but not their contents beyond the keys.** A
   base that loads can still hold values that only fail after merging; those
   errors say `(with bases)` and may not name the file that wrote the key
   (§7).
4. **Some inputs are not fingerprinted.** The browser executable, files
   loaded by HTML stills, `html` cards and card templates, and modules that
   hooks import do not affect status (§11.3). Re-record, or edit the HTML
   file, after changing them.
5. **Devices.** There are no landscape phones and no device variants (iPhone,
   Pixel, notch styles); the tablet may be landscape. The status bar always
   shows `9:41` and full signal. A very long caption beside a phone wraps into
   a tall box that can run off the canvas. `drag` on a touch device uses mouse
   events. The address bar follows `start` and `go` steps only.
6. **Email and SMS scenes.** Email scenes show no attachments, threads or
    reply UI, and have no Gmail or Outlook look. SMS scenes are a still screen:
    no animation, images, reactions, receipts or group chats.
7. **Output.** The build re-encodes the whole video every time. `webm` and
    `gif` are transcoded from the finished mp4, and `--max-size` applies to the
    mp4 only. 4k output is slow. `output.scale: 2` roughly quadruples the pixels
    to decode, and recording at 2x on a slow or busy machine may drop frames.
8. **Captions and layers.** In staged scenes (a frame, a resized canvas or a
    moving camera) captions stack above the cursor; in pass-through scenes
    they are drawn below it. Remote URLs in a `caption_template`,
    `card_template` or HTML still are neither offline nor fingerprinted.
9. **Audio.** A voice that outruns its scene freezes the picture (§16.1); add
    a `hold:` and re-record for a live one. Clips recorded by an older annai
    have no focus boxes, so zoom falls back to a fixed scale at a point.
10. **Languages.** Right-to-left layout is not mirrored in boxes, cards and
    captions (§17).

---

## 14. Devices, frames, email and SMS scenes

Load errors are prefixed as in §10.1: a scene's with `scene '<n>': `, a scenario's with
`scenario <path>: `, a style block's with `style: `.

### 14.1 `device` and `devices`

| Key | Where | Type | Default | Validation | Meaning |
| --- | --- | --- | --- | --- | --- |
| `device` | top level, base file, scene | string \| null | null | One of `desktop`, `phone`, `tablet`, else `key 'device': must be one of desktop, phone, tablet, got <v>`. | The device a scene is filmed on. |
| `devices` | top level, base file | mapping \| null | none | A mapping, else `key 'devices': must be a mapping`. Only `phone` and `tablet`: `unknown key 'devices.<k>'`. Each a mapping (`key 'devices.<k>': must be a mapping`) with only `viewport` (`unknown key 'devices.<k>.<j>'`). | Tunes the presets. |
| `devices.phone.viewport` | as `devices` | `WxH` | `390x844` | As §2.2, named `key 'devices.phone.viewport'`; MUST be portrait (`must be portrait (width < height), got WxH`) and at least 94 px tall (`must be taller than its bars (at least 94 px), got WxH`). | The phone's whole screen, bars included (§14.3). |
| `devices.tablet.viewport` | as `devices` | `WxH` | `820x1180` | As §2.2; portrait or landscape; at least 90 px tall. | The tablet's whole screen, bars included. |

- **Precedence.** A scene's device is its own `device`, else the scenario's (bases merged in,
  the scenario winning), else `desktop`. Cards are always desktop. `devices` merges per key.
  A null value counts as not set.
- **Desktop by default.** With no `device` anywhere, an explicit `device: desktop`, or a
  `devices` block and no touch scene, every scene is a desktop scene.
- **Desktop** is the scenario's `viewport` and `style.frame`. The canvas, the UI scale `u`
  (§14.6), captions and cards stay tied to the scenario's `viewport` and `output.size` on
  every device.
- **Recording a touch scene** (`phone`, `tablet`). The scene gets its own browser context:
  `viewport` the page viewport (the screen less its bars, §14.3), `screen` the device
  viewport, `is_mobile` and `has_touch` true, `device_scale_factor` and the video size from
  `output.scale`, and a generic Chrome 131 Android user agent, with the `Mobile` token on the
  phone only. The auth hook's cookies are added to it as to any scene.
- **Touch model.** `click` scrolls the target into view and taps it (`locator.tap()`); no
  pointer glides. `click`, `fill` and `select` log a tap at the element's centre, drawn as
  the tap marker: a 16 px disc (times `cursor.size` and the scale) that presses to 85% on its
  second frame and fades from 85% to 25% opacity over four frames, with the click ripple
  when `cursor.ripple` is on. `hover` hovers, with no marker; `drag` uses mouse events.
  `cursor.style` is ignored. Hooks can read `ctx.device` and `ctx.touch`.
- **Record side.** A touch scene's device and its page viewport are in its record
  fingerprint: switching a scene's device, changing a device viewport, or anything that
  changes its bars (`frame.url: false`, §14.3) makes that scene `stale`.

### 14.2 `style.frame`

The block lives under `style:` in a base file or the scenario, never in a scene's `style`
(it is video-wide). Each key is compose-side (a change gives `rebuild`), except as noted in
§14.3. Errors read `style: key 'frame.<k>': <message>`.

| Key | Type | Default | Validation | Meaning |
| --- | --- | --- | --- | --- |
| `window` | string | `none` | `none`, `browser` or `plain`, else `must be one of none, browser, plain, got <v>` (so `phone`, `tablet` and `mail` cannot be written) | The desktop frame: a browser window with a title bar, a plain rounded window, or none. |
| `title` | string | none | `must be a string` | The browser title bar's text. |
| `url` | bool \| string | `true` | `must be true, false or a string` | `true`: the scene's URL; `false`: no address field (and no device address bar); a string: shown as written. |
| `host` | string | none | a host name with an optional `:port` (1-65535), no scheme, path or spaces: `must be a host name with an optional :port, got <v>` | Replaces `base_url`'s host and port in a shown URL (a missing port is the scheme's default); other hosts are shown unchanged. |
| `theme` | string | `light` | `light` or `dark` | Title bar, mail window, device body, status and address bars. |
| `padding` | integer | 48 with a window, else 0 | 0-400: `must be a whole number from 0 to 400, got <v>` | CSS px around the window or device, times `u`. |
| `radius` | integer | 12 | 0-40 | Corner radius of a `browser`, `plain` or mail window. Not of a device (§14.3). |
| `shadow` | bool | `true` | `must be true or false` | The drop shadow. |
| `background` | string | `#64748b` with a window, else `#000` | a colour, or an image path that exists (`not a colour, and file not found: <path>`) | Behind the window or device. |

- **Per-scene windows.** A phone or tablet scene is drawn in its device and a desktop email
  scene (§14.4) in a mail window, whatever `window` is, `none` included. These internal
  windows count as a window for the defaults: `padding` 48 and `background` `#64748b` when
  not set.
- A frame or a resized canvas puts every scene on the staged path (drawn frame by frame
  rather than passed through).

### 14.3 Device frames and bars

- **Geometry.** The device (screen plus bezel) is contained in the canvas less `padding * u`
  on each side (on the caption's edge, the caption band when it is larger, §14.6) and
  centred; nothing is cropped. The bezel is 2.5% of the screen's short side on a phone and
  3.5% on a tablet, scaled with the fitted size (at least 1 px). The body's corner radius
  is 10% of its short side on a phone and 7% on a tablet; the screen's is the body's less
  the bezel. None of this follows `u` or `frame.radius`.
- **Look.** The body is `#e4e5ea` (light theme) or `#1b1b1f` (dark), with a camera dot 0.4
  of the bezel wide centred on the top bezel, a 1 CSS px rim just outside the body
  (`rgba(0,0,0,.12)` around a light body, `rgba(255,255,255,.18)` around a dark one) and,
  with `shadow`, a drop shadow.
- **Bars.** From the top of the screen: a status bar on every touch scene except a raster
  still (28 CSS px on a phone, 24 on a tablet), then a 44 px address bar on a web (steps)
  scene unless `frame.url` is `false`, or a 64 px header strip on an email scene. An HTML or
  SVG still and an SMS scene have the status bar only; a raster still (`.png`, `.jpg`, ...)
  has none, since it is taken to be a full-screen screenshot.
- **Status bar.** `9:41` at the left; signal, Wi-Fi and battery glyphs at the right.
  Colours by theme: `#1c1c22` on `#e9e9ee` (light), white on `#0b0b0e` (dark); an SMS
  scene sets its own (§14.5). Its side padding is `max(screen corner radius, 5% of the
  screen width)`, so the clock and glyphs clear the rounded corners.
- **Address bar.** A pill with a lock glyph and the host only (no path or query), from the
  same rules as the desktop address field: `frame.host` replaces `base_url`'s host, a `go`
  to another site shows that site's host, a string `url` is shown as written. Like the
  desktop field it follows `start` and `go` only.
- **Page size.** The page a touch scene records or renders is the screen less its bars:
  390x772 for a default phone web scene (390x816 with `url: false`), 390x752 for an email
  body, 390x816 for an HTML still; 820x1112 for a default tablet web scene. HTML and SVG
  stills render at that size without mobile emulation. A raster still sets the screen's
  shape instead: the device is built around the image's aspect ratio and the image fills the
  screen.
- **Status.** The bars' sizes are record-side for web scenes (`frame.url: false` makes
  phone and tablet web scenes `stale`); their look is compose-side.

### 14.4 Email scenes

A still scene is an email scene when it has an `email` key or its `still` ends in `.eml`
(case-insensitive).

| Key | Type | Default | Validation |
| --- | --- | --- | --- |
| `email` | mapping \| null | null | Only on a still scene (`'email' is only allowed on a still scene`) whose file is `.html`, `.htm` or `.eml` (`key 'email': needs an .html, .htm or .eml still`); a mapping (`key 'email': must be a mapping`); only the keys below (`unknown key 'email.<k>'`). |
| `email.from`, `email.to`, `email.subject`, `email.date` | text \| null | not shown | A string, number or date (taken as its text); anything else `key 'email.<k>': must be a string`. A null key is dropped. |

- An `.eml` still is parsed with Python's `email` package: its From, To, Subject and Date
  fill the header and the scene's `email` keys override them. The body is the `text/html`
  part, else the `text/plain` part escaped with its line breaks kept; `cid:` images resolve
  from the message's parts; attachments are not shown.
- **Desktop:** a mail window (§14.2) with the subject in its 40 px title bar, then a header
  block of From (display name bold, address muted), To and Date over a divider, each line
  only when set, the block as tall as its lines. It uses `background`, `padding`, `theme`,
  `radius` and `shadow`.
- **Touch:** a 64 px strip under the status bar: the subject in bold, then sender and date
  on one line. The body does not scroll.
- **Rendering:** offline, JavaScript off, within 15 s. The top frame loads the still once;
  other navigations are ignored. `data:` loads; for an `.html` still only images,
  stylesheets and fonts inside its folder load; frames, `<object>`/`<embed>`, directory
  listings and remote loads are blocked. Blur selectors apply. A failure or timeout is an
  error at build naming the scene, and nothing is cached.
- Compose-side: the header keys and the `.eml` bytes are in the compose fingerprint.

### 14.5 SMS scenes (`sms`)

A scene with a non-null `sms` mapping shows a phone messaging screen built from YAML. It is
not recorded (`annai record` prints `- <n> (rendered at build)`), is never `missing` or
`stale`, and edits to it give `rebuild`.

| Key | Type | Req. | Default | Validation | Meaning |
| --- | --- | --- | --- | --- | --- |
| `sms` | mapping | – | – | A mapping, else `key 'sms': must be a mapping`; only the keys below, else `unknown key 'sms.<k>'`. Null keys are dropped first. | The screen. |
| `sms.look` | string | optional | `android` | `android` or `ios`, else `key 'sms.look': must be android or ios, got <v>` | The look. |
| `sms.name` | text | REQUIRED | – | `key 'sms.name' is required`; not text: `key 'sms.name': must be a string`; blank: `key 'sms.name': must not be empty` | The contact, in the app bar (iOS: under the avatar). |
| `sms.time` | text | optional | none | not text: `key 'sms.time': must be a string` | The separator above the first message. |
| `sms.accent` | string | optional | Android: the project's `style.accent` if it is `#rgb`/`#rrggbb`, else `#0f9d76`; iOS: `#0a84ff` | `#rgb` or `#rrggbb`, else `key 'sms.accent': must be a hex colour (#rgb or #rrggbb), got <v>` | Android: app bar and outgoing bubbles; iOS: avatar, chevron, send button and outgoing bubbles. |
| `sms.placeholder` | text | optional | Android `Text message`, iOS `Text Message` (English in every language) | not text: `key 'sms.placeholder': must be a string` | The composer's hint. |
| `sms.messages` | list | REQUIRED | – | absent or `[]`: `key 'sms.messages': needs at least one message`; not a list: `key 'sms.messages': must be a list of messages`; an item that is not a one-key mapping `them:` or `me:` with a text: `sms message <i>: must be one key, them or me, with a text` (1-based); a blank text: `sms message <i>: the text is empty` | The conversation, oldest first; `them` left and grey, `me` right on the accent. |

- "Text" is a string, or a YAML number or date taken as its text with `str()` (so an
  unquoted `8:02` becomes `482`: quote times). Booleans, lists and mappings are not text.
  Every value MAY be a per-language set.
- **Scene rules.** `sms` cannot be combined with `still`, `steps`, `start`, `setup` or
  `email` (`'sms' cannot be combined with '<k>'`). The scene MAY have `caption`, `hold`,
  `voice`, `style` and `device`. `hold` defaults to `timing.still_hold` (3 s) and MUST be
  greater than 0 (`key 'hold': must be greater than 0 on an SMS scene, got <v>`). The
  scene's device (scene, scenario or base) MUST be `phone` or `tablet`, else
  `scene '<n>': key 'sms': needs device: phone or tablet`, checked after the merge.
- **Screen.** `annai/assets/sms.html`, filled in by `annai/sms.py` and rendered at build
  offline with JavaScript off at the screen less the status bar; it loads nothing and is not
  blurred. Every text is HTML-escaped. Android: the status bar is the accent with each
  channel times 0.85, with white glyphs; an app bar on the accent (back arrow, name, call,
  menu); a composer pill and a round outlined send button. iOS: the status bar stays
  `#e9e9ee` with `#1c1c22` glyphs whatever `frame.theme` is; a pale header (back chevron,
  a 44 px avatar with the name's initial on the accent, the name under it); a tail on the
  last bubble of each group; a rounded field with a round accent send arrow inside it.
- **Layout.** Same-side runs group with tighter spacing. Bubbles are at most 74% of the
  screen's width on a phone, 60% on a tablet; text keeps line breaks, collapses runs of
  spaces and breaks long words; a wrapped bubble is as wide as its longest line (CSS anchor
  positioning, Chromium 131 or newer). A conversation that fits starts at the top; a taller
  one is bottom-anchored, the oldest messages cut off under the header. The name, time,
  bubbles and composer hint have `dir="auto"`; bubbles keep their sender's side in any
  direction.
- **Fingerprint.** The parsed `sms` mapping and the bytes of `sms.html` are in the compose
  fingerprint.

### 14.6 Caption placement in framed scenes

`u`, the UI scale, is the canvas's short side over the scenario viewport's; caption
lengths are CSS px times `u`. A scene is *captioned* when it draws a frame (a `browser`,
`plain` or mail window, a phone or a tablet) and has non-blank caption text: its
`caption`, a step's `caption:`, a `caption` step, or, for a recorded scene, a
`ctx.caption` in its timeline. Cards, unframed scenes and uncaptioned framed scenes keep
the centred caption (§4.3.10) and the frame's usual layout.

- **Phone.** The phone keeps the size and place it has without a caption. The caption box
  is placed with its left edge `margin * u` from the canvas's left and its bottom edge
  `margin * u` from the bottom (top edge from the top with `position: top`). Its maximum
  width is `phone_left - round(margin * u) - round(32 * u)` canvas px, or the configured
  `max_width` when narrower. Its text has `dir="auto"`, `text-align: start` and
  `overflow-wrap: anywhere`. A `caption_template` receives that width as `{{max_width}}`
  and nothing else changes for it. When the width would be under `round(160 * u)` (for
  example on a portrait canvas), the phone is laid out like a tablet instead.
- **Tablet, desktop window, mail window (and the phone fallback).** The frame is contained
  in the canvas less a caption band at the caption's edge, `ceil((margin + 24 + 1.25 * size
  + 16) * u)` px, which replaces `padding * u` on that edge when it is larger, and centred
  between the two insets. A `size` outside 12-96 counts as 31. With the defaults the band is
  100.75 CSS px for a one-line caption. When a caption of the scene wraps to two or more
  lines (the rendered box is taller than the one-line box by more than 1 CSS px, whatever
  the `caption_template`), the box in the band is the measured height of the scene's tallest caption (hook captions included), so the caption
  never overlaps the frame.
- When the padding and the band leave no room, the error at build reads
  `style.frame.padding <p> and the caption band leave no room for the page on the WxH canvas`.
- **Compose-side.** The page and the recording are unchanged. A captioned scene's compose
  fingerprint adds `["caption_band", 2]`, so gaining or losing its caption gives `rebuild`.
  `highlight`'s record-side clearance band (§4.3.9) is unchanged, phones included.

### 14.7 Status summary

| Change | Status |
| --- | --- |
| a scene's `device`, a device viewport, `frame.url: false` on a touch web scene | `stale` (that scene) |
| any other `style.frame` key, the device of a still, `email`, `sms`, a framed scene's first or last caption, `device.html`, `mail.html`, `sms.html` | `rebuild` |
| adding a touch scene to a video | its desktop scenes MAY `rebuild`; nothing is re-recorded |

---

## 15. Customization blocks

Settings live in blocks: `timing`, `output` and `audio` are top-level keys of the scenario or a base file; `caption`, `cursor`, `highlight`, `zoom` and `frame` live under `style:`. A scene's own `style:` may set `caption`, `cursor`, `highlight` and `zoom` for that scene only. Per key, the scene wins over the scenario, the scenario over the base file, and the base file over the default. A `null` value means "not set". Unknown keys and out-of-range values are load errors naming the dotted key (`style: key 'caption.size': must be a whole number from 12 to 96, got 3000`), exit 2. A file named by a key (music, a frame background) MUST exist. Each key is either record-side (a change needs a re-record) or compose-side (a change needs a rebuild); see §11.5 and §15.8.

### 15.1 Captions


<!-- fragment -->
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

With the defaults the caption is the plain dark bar. A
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
  clear of the caption box. The band is `margin` + the caption box + a 16 px gap; it
  replaces `frame.padding` on that edge when it is larger. The box is one line at `size`
  (12 px padding above and below, line height 1.25), which with the defaults gives
  22 + 24 + 38.75 + 16 = 100.75 px, times the UI scale. A caption that wraps to two or
  more lines makes the band taller: the build renders the scene's captions first and
  sizes the band from the tallest box (hook captions included), so the frame never runs
  under it. A caption box no taller than the one-line box is laid out exactly as before.
  The box is measured, so a `caption_template` with more padding or a bigger line height
  is allowed for too: any box taller than one built-in line (by more than 1 px) moves the
  band, a one-line caption in a padded template included. The render costs one extra
  Chromium launch per build on a cold cache (none when the captions are cached). Because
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


### 15.2 Timing


<!-- fragment -->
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


### 15.3 Cursor


<!-- fragment -->
```yaml
style:
  cursor:
    style: hand             # arrow | hand | dot | none (default arrow)
    size: 1.4               # multiplier, 0.5-3 (default 1)
    ripple: true            # the click ripple (default true)
    ripple_color: "#f59e0b" # default: the accent
scenes:
  email:
    still: emails/reminder.html
    style: { cursor: { style: none, ripple: false } }   # hidden in this scene
```

`hand` points with a fingertip hotspot; `dot` is a translucent dark disc with a
white outline (good for touch-style demos); `none` draws no cursor, and the
ripple has its own switch. Phone and tablet scenes draw a tap marker instead and ignore
`style` (`size` scales the marker); see [Devices](#14-devices-frames-email-and-sms-scenes).


### 15.4 Highlight and spotlight


<!-- fragment -->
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


### 15.5 Output: scale, size, aspect and formats


<!-- fragment -->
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


### 15.6 Frame


<!-- fragment -->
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
drawn in its device (see [Devices](#14-devices-frames-email-and-sms-scenes)) and a desktop email
scene in a mail window (see [Email scenes](#144-email-scenes)), whatever `window` is, even
`none`. Those frames take the window defaults for `padding` (48) and `background`
(`#64748b`) when the keys are not set; `theme` and `shadow` apply to both, `url` and
`host` to a device's address bar, `radius` to the mail window only (a device's corners are
its own) and `title` to neither. A
captioned framed scene also makes room for its caption (see [Captions](#151-captions)). The page is fitted inside the padding, cards fill the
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
tablet web scenes, which shows the host only (no path or query): see §14.3. There `url: false` hides the address bar and gives its
height to the page, so it re-records those scenes.


### 15.7 Zoom and pan


<!-- fragment -->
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
goes to (a focus box), and zoom fits those boxes. Clips recorded without focus boxes
have none: they stay `ok`, and zoom falls back to a point (a click's
position, or where the cursor stopped) at the fixed `scale`. Re-record to get
boxes. Zoom is compose-side, so the pass-through fast path is lost only in
scenes where the camera actually moves: `auto: true` on a scene with no
matching targets, and no explicit zoom, still builds on the fast path. A frame
or a resized canvas puts every scene on the staged path.

When the camera moves, the page, spotlight, ring, ripple and cursor zoom
together, while captions, the frame and the fades stay put.


### 15.8 Which side a key is on

Record-side (a change makes recorded scenes `stale`): `timing.glide_speed`, `glide_min`, `glide_max`, `click_pause`, `scroll_pause`, `settle`, `drag_pause`, `step_hold`; `output.scale`; and `style.caption.position` (only for a scene with a `highlight` or `run` step or a `setup`). `style.frame.url: false` also makes phone and tablet web scenes `stale`. Everything else is compose-side and gives `rebuild`: the rest of `timing`, `output.size`, `aspect`, `formats`, `gif_width`, `gif_fps`, all of `audio`, `style.caption`, `cursor`, `highlight`, `zoom` and `frame`, a step's `zoom:` key and a scene or card `voice:`. A standalone `- zoom:` step is a new step, so adding one is `stale`. Writing a key at its default changes nothing.

---

## 16. Audio, voice and text to speech

### 16.1 Audio and voice


<!-- unchecked -->
```yaml
audio:                        # base or scenario
  music: brand/bed.ogg        # any file ffmpeg reads
  music_volume: 0.25          # 0-1 (default 0.25)
  music_fade: 1.5s            # in at the start, out at the end (default 1s)
  music_loop: true            # repeat to the video length (default true)
  duck: 0.35                  # music level while a voice plays, 0-1; 1 = no ducking
  voice_volume: 1.0           # 0-2 (default 1)
  voice: captions             # default for scenes and cards: captions | false
  tts: piper:en_US-amy-medium # or espeak-ng:en-us, kokoro:af_heart, or an argv list (below)
  say: { SJVAir: S J V Air }  # how a word is spoken (below); captions on screen are unchanged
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


### 16.2 Text to speech


annai runs nothing unless you configure `audio.tts`, and it ships no engine.
`tts` is a preset or an argv list. A preset names an engine and a voice:

<!-- unchecked -->
```yaml
audio:
  voice: captions
  tts: piper:en_US-amy-medium        # a piper voice, found by name (below)
  # tts: piper:en_US-arctic-medium@slt   # one speaker of a multi-speaker voice
  # tts: hub:glados-english-us-high-quality   # a community voice from piperhub.org
  # tts: piper:voices/amy.onnx       # or a .onnx path, relative to this file
  # tts: espeak-ng:en-us             # an espeak-ng voice (espeak-ng alone: its default)
  # tts: kokoro:af_heart             # Kokoro, see below (also kokoro-torch:<voice>)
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
`.build/<name>/voice/` after such a swap.

**Kokoro voices: `kokoro:<voice>` and `kokoro-torch:<voice>`.** [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M)
is a small open (Apache-2.0) model that sounds more natural than piper. Two
presets run it with annai's own runner (`python -m annai.kokoro`, text on stdin,
a wav out), and both are optional installs, added as extras to the annai install.
annai is installed from a checkout, so from the checkout run
`uv tool install --reinstall '.[kokoro]' --with-executables-from playwright`
(or `'.[kokoro-torch]'`; `--python 3.12` if your installer refuses a newer Python:
both extras were tested on Python 3.12 and 3.13, and `kokoro`'s own metadata
says `<3.13`). The load error names these commands when the library is missing.
`kokoro-torch` caps `torch<2.16`: torch 2.16 removed `torch.jit.script`, which
spaCy's curated transformers (a dependency of misaki's English front end) need
at import, so every English caption would fail. Lift the cap only after that is
fixed upstream. The extra also pins spaCy's `en_core_web_sm` wheel (by sha256),
which misaki would otherwise try to download at run time:

<!-- unchecked -->
```yaml
audio:
  voice: captions
  tts: piper:en_US-amy-medium
  # tts: kokoro:af_heart        # ONNX runtime, installed with the kokoro extra
  # tts: kokoro-torch:af_heart  # official PyTorch library, kokoro-torch extra
```

`<voice>` is a Kokoro v1.0 voice name (`af_heart`, `am_adam`, `bf_emma`,
`ef_dora`, ...; there is no `@speaker`, and an unknown name lists close matches).
The first letter is the language: `a` American English, `b` British English,
`e` Spanish, `f` French, `h` Hindi, `i` Italian, `j` Japanese, `p` Brazilian
Portuguese, `z` Mandarin. `annai voices` lists every voice by language, whether
each engine is installed, and where its model files are. The engine counts as
installed when its library imports in annai's own environment; if not, the load
error gives the install command.

- `kokoro:` needs `kokoro-v1.0.onnx` (326 MB) and `voices-v1.0.bin` (28 MB) from
  the `thewh1teagle/kokoro-onnx` GitHub release, in `kokoro/` of the voices
  directory (the first search directory, as for piper). Spanish voices use Latin
  American pronunciation.
- `kokoro-torch:` needs `config.json`, `kokoro-v1_0.pth` and the voices of
  `hexgrad/Kokoro-82M` (pinned commit) from Hugging Face, in `kokoro-torch/`
  (about 0.4 GB with all 54 voices). Its install is large (PyTorch) and slow on a
  CPU. Its Spanish front end is misaki's `es` (Castilian sounds); use `kokoro:`
  for Spanish. Japanese (`j`) and Mandarin (`z`) voices need `misaki[ja]` or
  `misaki[zh]`, which the extra does not install; install them yourself
  into the tool environment, or use `kokoro:` for those languages. The extra includes spaCy's `en_core_web_sm`, which misaki would
  otherwise try to install at run time.

The files download the first time a build speaks captions with the preset, the
same way as piper voices: `annai voices --get kokoro` (or `kokoro-torch`)
fetches them up front, each file's size and sha256 are checked where annai
pins one, `annai status` says `missing voice kokoro:af_heart (downloads on
build)` and never downloads, and `ANNAI_OFFLINE=1` turns the download off (a
missing model is then a load error naming `annai voices --get kokoro`). A
Kokoro preset is hashed by its string and the sizes of its model files, never
by where they are installed. Each caption runs one process that loads the model
again (about a second for `kokoro:`, a few for `kokoro-torch:`); spoken captions
are cached, so that cost is paid once per caption text.

**Spoken spellings: `audio.say`.** Maps a word as written in captions to how it
is spoken, for any engine; the caption on screen never changes:

<!-- fragment -->
```yaml
audio:
  tts: piper:en_US-amy-medium
  say:
    SJVAir: S J V Air                 # a respelling: any engine
    PM2.5: P M two point five
    # Visalia: /vaɪˈsɛɪljə/           # exact IPA phonemes: kokoro: and kokoro-torch: only
```

Keys match case-sensitively, as whole words (`SJVAir's` and `(SJVAir)` match,
`SJVAirport` does not), longest key first, in one pass, so a replacement is never
replaced again. A value may be a per-language set like other text (section 17).
`say` is video-wide: set it in the scenario or in an `extends:` base, and bases
merge per word; scenes cannot set it. A value between slashes is IPA, passed to
the runner as `[Visalia](/vaɪˈsɛɪljə/)` and converted for each library, so one
entry works in both Kokoro presets (stress and length marks are kept; `eɪ aɪ oʊ
aʊ ɔɪ dʒ tʃ` become misaki's single symbols for `kokoro-torch:`). A phoneme entry
with any other engine (piper, hub, espeak-ng or an argv list) is a load error
naming the word. So is a phoneme entry with a `kokoro-torch:` voice that is not
English (its first letter is not `a` or `b`): misaki reads the inline phonemes
only in its English front end, so use an English `kokoro-torch:` voice or
`kokoro:`. With `kokoro:` a phoneme word may carry attached punctuation and a
possessive `'s` (spoken `z`, `s` after a voiceless sound, `ɪz` after a sibilant).
Only the `tts` of the language being built counts, so with a per-language `tts`
that mixes Kokoro and another engine (English Kokoro, Spanish piper), write the
entry per language and name every language:
`Visalia: { en-us: /vaɪˈsɛɪljə/, es-us: Visalia }`. Quote a key YAML reads as a
boolean (`"NO"`, `"ON"`, `"Y"`). A caption that already contains `[text](/x/)`
is read as phonemes; avoid that form in captions. The spoken (respelled) text is what is cached, so editing an
entry speaks again only the captions that contain it; the whole map is a
compose input, so any edit marks every scene `rebuild` (the voice cache makes it
cheap). Durations in `status` and the overrun warnings use the spoken text.

**The escape hatch: an argv list.** Any other engine, or other flags, go in a
raw argv list, run directly without a shell, once per distinct caption text:

<!-- fragment -->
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
command's stderr. Results are cached in `.build/<scenario>/voice/` by the argv (or
the preset) and the text, and pruned after a successful build, so a rebuild with
unchanged captions runs no TTS. For an argv list only the argv is hashed, not
the engine or its model: after upgrading the engine or changing the voice model,
delete `.build/<name>/voice/` (`.build/<name>/<lang>/voice/` with languages) to re-speak everything.


---

## 17. Languages


One scenario file can film the same tour in several languages: captions, cards
and the spoken voice in each language, and the app itself in that language
wherever it translates itself. The translations sit inline, next to the text
they translate.

<!-- fragment -->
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
  same paths, outputs and fingerprints as a scenario without the key.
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
- Outputs are `out/<name>.<lang>.<ext>` (for
  example `out/tour.es-us.mp4`), with the tag in lower case. Clips live under
  `.build/<name>/<lang>/`.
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
- Hooks see the language as `ctx.lang` and `ANNAI_LANG` (see [Hooks](#8-hooks)).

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
[SMS scenes](#145-sms-scenes-sms)).

Prefer finding elements by css or a test id (`css: "[data-testid=add-task]"`)
over their visible text (`role` with `name`, or `text`). Text lookups break when
the site is translated, and every one then needs a per-language set. Keep text
lookups for sites that are only filmed in one language.



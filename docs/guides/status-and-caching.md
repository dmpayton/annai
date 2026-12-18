# Status and caching

annai keeps each recorded scene as its own clip and remembers what went into
it. `annai status` compares that with your files and tells you, per scene,
whether you need to do nothing, rebuild, or re-record.

```sh
annai status tour.yaml
```

```
_intro    ok
overview  rebuild  run annai build (no re-record needed)
add_task  stale    re-record
email     ok
_outro    ok
```

## The four states

| State | Meaning | What to do |
| --- | --- | --- |
| `ok` | The clip matches the scenario, and the mp4 was built from it with the current captions and style. | Nothing. |
| `rebuild` | Only the video needs building again: a caption, card, still or style changed, or there is no mp4 yet. | `annai build` (no re-record). |
| `stale` | What is filmed changed. | `annai record tour.yaml <scene>`. |
| `missing` | There is no clip yet (or it was recorded by an older annai). | `annai record tour.yaml`. |

The first that applies wins, in the order `missing`, `stale`, `rebuild`, `ok`.
Cards, stills, email scenes and SMS scenes are never `missing` or `stale`:
they are not recorded.

### What makes a scene `stale`

Anything that changes what the browser does or shows while filming:

- the scene's steps: verbs, locators, values, step `hold`s, and the scene
  `hold`; adding or removing a step, including a `caption:` step;
- `start` and `setup`;
- the contents of the `setup`, `run` and auth hook files;
- `blur` (base file or scenario);
- `base_url`;
- `viewport`;
- a phone or tablet scene's `device:` and its page size (the device viewport less its
  status and address bars; `style.frame.url: false` removes the address bar);
- the record-side customization keys: `timing.glide_speed`, `glide_min`,
  `glide_max`, `click_pause`, `scroll_pause`, `settle`, `drag_pause` and
  `step_hold`, `output.scale`, and `style.caption.position` for a scene with a
  `highlight` or `run` step or a `setup`.

Writing the same thing differently does not count: `".x"` and `{css: ".x"}`,
or `3s` and `3`, fingerprint the same.

### What makes a scene `rebuild`

Anything that only changes what the build draws:

- caption *text*: of a scene `caption`, a `caption:` step or a `caption:`
  modifier;
- the style: `caption_font`, `accent`, `logo`, `card_template`, and the
  `caption`, `cursor`, `highlight`, `zoom` and `frame` blocks (except
  `frame.url: false` on a phone or tablet web scene, which is `stale`);
- the rest of `timing`, `output.size`, `aspect`, `formats`, `gif_width` and
  `gif_fps`, all of `audio`, a step's `zoom:` key and a scene or card `voice:`;
- a device on a still, an email scene's header and `.eml`, and everything under
  `sms:`;
- giving a framed scene its first caption, or removing its last (the frame
  moves or shrinks);
- a card's text, styling or files (logo, background image, `html:` file,
  template);
- a still's file, `hold` or `caption` (and `blur`, for HTML and SVG stills);
- `viewport` (it is in both lists);
- a new take: after you re-record a scene, even with the same inputs, it is
  `rebuild` until the next build;
- adding, removing, renaming or reordering scenes: every scene shows
  `rebuild`, because the video must change;
- no mp4 yet, or a listed output file (a webm or gif) is missing.

So editing only caption text, or a style colour, gives `rebuild`, never
`stale`.

### What annai does not notice

These are not fingerprinted, so changing them leaves every scene as it was:

- **your app**: its pages, scripts and styles. After changing the app,
  re-record the affected scenes by name; they then show `rebuild` until the
  next build;
- files loaded by an HTML still, an `html:` card or a card template (images,
  stylesheets);
- modules your hooks import;
- `title` (it only sets the mp4's title tag), `browser.executable` and `ANNAI_CHROMIUM`, and the Chromium and
  Playwright versions.

## Building with stale scenes

`annai build` refuses to run if any scene is `missing`. A `stale` scene is
built from its old clip, with a warning on stderr:

```
warning: stale scenes: add_task
/path/to/out/tour.mp4
```

The current captions are placed at the old clip's step times. Pass `--strict`
to fail instead. The exception is a `viewport` change: a clip recorded at
another size always fails the build, since it cannot be joined with the rest.

## Files on disk

Everything lives next to the scenario file:

```
tour.yaml
base.yaml
.build/tour/
  clips/
    overview.webm           the clean recording (no overlay)
    overview.timeline.json  what the overlay draws, and when
    overview.json           sidecar: record fingerprint and take id
    overview-list.png       from a `screenshot: list` step
    add_task.fail.png       page at the moment a scene failed
    render/<hash>.png       cached captions, cards, stills, email and SMS screens, frames
  voice/<hash>.wav          cached spoken captions (text to speech)
  manifest.json             manifest: what the video was built from
out/
  tour.mp4                  the video (and tour.webm, tour.gif if output.formats asks)
```

`out/` holds only the final videos; every build artifact is under `.build/`.
Projects from before `.build/` (with `clips/tour/` and `out/tour.json`) are
moved over automatically the first time `status`, `record` or `build` runs on
them, so nothing needs re-recording and nothing shows as stale. Each move prints
one line on stderr (`annai: moved clips/tour -> .build/tour/ (new layout)`).
`screenshot` step PNGs move with the clips, to `.build/tour/clips/`: update any
script or `still:` path that points at the old `clips/tour/` location. If the
move fails (a read-only tree, another filesystem), the command exits 1 with
`cannot move ...; move it by hand`; fix that and run it again, and it resumes.
If `out/tour.json` is left behind because `.build/tour/manifest.json` already
exists, the notice says so; delete the old file yourself.

Files you list in `base.yaml` and in `extends:` are read when the scenario
loads, and fingerprints follow the merged result: editing a base file
re-records or rebuilds exactly what the same edit in the scenario would.

With `languages:` everything above lives per language, under
`.build/tour/<lang>/`, and the outputs are `out/tour.<lang>.mp4`; editing one
language never touches another's.

- **Clip** (`<scene>.webm`): the whole recording of the page, including the
  setup and page load the build cuts off. Nothing of the overlay is in it.
- **Timeline** (`<scene>.timeline.json`): when each step started, cursor
  positions, clicks, highlight boxes and captions set by hooks. Captions from
  the scenario are not in it; the build reads them from the scenario.
- **Sidecar** (`<scene>.json`): the record fingerprint and a take id; each
  recording gets a new take.
- **Render cache** (`.build/<scenario>/clips/render/`): captions, cards, stills, email and SMS screens
  and frames rendered to PNG, named by a hash of their content. A build whose captions and cards
  have not changed does not start Chromium at all. A successful build deletes
  the PNGs it did not use.
- **Manifest** (`.build/<scenario>/manifest.json`): for each scene, the record fingerprint
  and take of the clip it used and the compose fingerprint. `status` compares
  against it.
- **Failure screenshot** (`<scene>.fail.png`): written when a scene fails;
  the previous good clip, timeline and sidecar are kept. Deleted after the
  scene next records successfully.

Screenshots from `screenshot` steps are never deleted by annai. Clips,
timelines, sidecars, rendered PNGs, the mp4 and the manifest are written to a
temporary `.part` file and moved into place, so an interrupted record or
build never leaves one half-written, and a failed build leaves the previous
mp4 untouched. (`screenshot` and `.fail.png` images are written directly.)

Add `.build/` and `out/` to your `.gitignore`.

## File size: `--max-size`

By default the build encodes at constant quality (x264 CRF 23). To aim at a
file size instead:

```sh
annai build tour.yaml --max-size 10M
```

The size is a number of bytes, or a number with `K`, `M` or `G` (powers of
1024, case-insensitive): `500K`, `1.5M`, `1G`. annai divides 95% of it by the
video's total duration to pick a bitrate and encodes in one pass, so the file
lands close to the target but is not guaranteed to be under it. An invalid size
exits 2 before anything else happens.

The build always re-encodes the whole video, at roughly twice real time.

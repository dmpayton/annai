# Customizing the video

Everything below is optional. The `examples/demo/showcase.yaml` scenario in the
repository switches most of it on.

Settings live in blocks. `timing`, `output` and `audio` are top-level keys of
the scenario or a base file; `caption`, `cursor`, `highlight`, `zoom` and
`frame` live under `style:` (next to `accent`, `caption_font`, `logo`
and the templates). A scene's own `style:` may set `caption`, `cursor`, `highlight`
and `zoom` for that scene only. Per key, the scene wins over the scenario, the
scenario over the base file, and the base file over the default. A `null` value means "not
set" (it keeps the base's value). Unknown keys and out-of-range values are load errors naming the dotted key
(`style: key 'caption.size': must be a whole number from 12 to 96, got 3000`),
exit 2. A file named by a key (music, a frame background) must exist.

Each key is either record-side (the browser waits or moves differently, so a
change needs a re-record) or compose-side (only the drawing changes, so a change
needs a rebuild); see [status](status-and-caching.md).

## Captions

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

A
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

## Timing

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

## Cursor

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
`style` (`size` scales the marker); see [Devices](devices.md).

## Highlight and spotlight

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

## Output: scale, size, aspect and formats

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

## Frame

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
drawn in its device (see [Devices](devices.md)) and a desktop email
scene in a mail window (see [Email scenes](devices.md#email-scenes)), whatever `window` is, even
`none`. Those frames take the window defaults for `padding` (48) and `background`
(`#64748b`) when the keys are not set; `theme` and `shadow` apply to both, `url` and
`host` to a device's address bar, `radius` to the mail window only (a device's corners are
its own) and `title` to neither. A
captioned framed scene also makes room for its caption (see [Captions](customizing.md#captions)). The page is fitted inside the padding, cards fill the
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
address bars" in [Devices](devices.md). There `url: false` hides the address bar and gives its
height to the page, so it re-records those scenes.

## Zoom and pan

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
goes to (a focus box), and zoom fits those boxes. A clip recorded by an older annai has none: it stays `ok`, and zoom falls back
to a point (a click's position, or where the cursor stopped) at the fixed
`scale`. Re-record to get boxes. Zoom is compose-side, so the pass-through fast path is lost only in
scenes where the camera actually moves: `auto: true` on a scene with no
matching targets, and no explicit zoom, still builds on the fast path. A frame
or a resized canvas puts every scene on the staged path.

When the camera moves, the page, spotlight, ring, ripple and cursor zoom
together, while captions, the frame and the fades stay put.


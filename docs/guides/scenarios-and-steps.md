# Scenarios and steps

A scenario is one YAML file that becomes one video. It gives the app's `base_url`
(often through a base file, see [Sharing settings](extends.md)) and lists scenes; each scene is a list of steps. This guide covers everything you
write inside a scenario except card styling ([Cards and style](cards-and-style.md))
and hooks ([Hooks](hooks.md)). The [scenario format reference](../reference/scenario-format.md)
has every rule and error message.

## The scenario file

```yaml
title: Getting started
base_url: http://localhost:8000   # required here or in a base file
extends: base.yaml            # optional: base files merged under this one
viewport: 1920x1080           # default; width and height must be even
blur: [".api-key"]            # CSS selectors to blur (optional, see Blur and privacy)
style: { accent: "#e8590c" }  # merges over the base's style (optional, see Cards and style)

intro: { card: "Getting started", subtitle: "A two-minute tour" }
outro: { card: "Questions?" }

scenes:                       # the order here is the build order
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
    setup: ./steps/reset_tasks.py         # a hook, run before filming
    steps:
      - click: { role: button, name: "Add task" }
      - fill: { css: "#title", value: "Water the plants" }
      - drag: { from: ".card", to: ".col-done" }
      - run: ./steps/open_first_task.py   # a hook, run as a step

  email:
    still: emails/reminder.html           # an image or local HTML file
    caption: "You also get an email."
    hold: 4s
```

Top-level keys:

| Key | Required | Meaning |
| --- | --- | --- |
| `base_url` | yes | The app's URL, written here or in a base file. `start` and `go` paths are relative to it. |
| `extends` | no | A path, or a list of paths, of base files merged under this scenario. See [Sharing settings](extends.md). |
| `scenes` | yes | The scenes, in build order. |
| `title` | no | Written into the output mp4 as its title metadata. It is not drawn in the video. |
| `viewport` | no | `WIDTHxHEIGHT` (lowercase `x`), default `1920x1080`. Both numbers must be even (H.264 needs it). It is the desktop browser size and, unless `output` says otherwise, the clip and video size. |
| `intro`, `outro` | no | Title cards before and after the scenes. See [Cards and style](cards-and-style.md). |
| `blur` | no | CSS selectors to blur, added to the base's. See [Blur and privacy](blur-and-privacy.md). |
| `style` | no | Caption font, accent colour, logo, card template, and the caption, cursor, highlight, zoom and frame blocks. See [Cards and style](cards-and-style.md) and [Customizing the video](customizing.md). |
| `timing`, `output`, `audio` | no | Pauses and fades, the video's size and formats, music and voice. See [Customizing the video](customizing.md) and [Audio and voice](audio-and-voice.md). |
| `languages` | no | Film the scenario in several languages. See [Languages](languages.md). |
| `device`, `devices` | no | Phone and tablet scenes. See [Devices](devices.md). |
| `auth`, `browser` | no | An auth hook and a browser executable. See [Hooks](hooks.md) and [Sharing settings](extends.md). |

Any other key is an error, so a typo like `blurr:` fails at load instead of
being ignored. Relative paths resolve against the scenario file's folder (a
base file's own paths resolve against that file). The old `site:` key is an
error that says how to migrate; see [Sharing settings](extends.md#migrating-from-site-files).

## Scenes

Each scene becomes one clip, recorded in a fresh browser context, so it must
stand on its own: it cannot rely on a page or login left behind by the scene
before it. Scene names use letters, digits, `_`, `.` and `-`, and must not
start with `.` or `-`. `_intro` and `_outro` are reserved for the cards.

A scene has exactly one of `steps`, `still` or `sms` (an SMS screen, see
[SMS scenes](sms.md)).

| Key | Applies to | Meaning |
| --- | --- | --- |
| `steps` | steps scenes | The list of steps. |
| `start` | steps scenes | The first page to load, relative to `base_url` (or a full URL). |
| `setup` | steps scenes | A Python hook that runs before filming. See [Hooks](hooks.md). |
| `still` | still scenes | An image, `.svg`, local `.html` or `.eml` file shown full screen. |
| `sms` | SMS scenes | A text-message screen drawn from YAML. See [SMS scenes](sms.md). |
| `caption` | all | Steps scene: shown from the scene's start until a step replaces or clears it. Still or SMS: shown for the whole scene. |
| `hold` | all | Steps scene: a pause after the last step. Still or SMS: how long it shows (default 3s). |
| `device` | all | `desktop`, `phone` or `tablet`. See [Devices](devices.md). |
| `email` | still scenes | Header fields that make a still an email scene. See [Email scenes](devices.md#email-scenes). |
| `style` | all | This scene's `caption`, `cursor`, `highlight` and `zoom` settings. See [Customizing the video](customizing.md). |
| `voice` | all | A voiceover file, `captions` or `false`. See [Audio and voice](audio-and-voice.md). |

### How a steps scene is filmed

1. annai opens a fresh headless browser at the scenario's viewport.
2. The auth hook and the scene's `setup` hook run, if any. This part is
   filmed but cut from the video.
3. If `start` is set, annai loads it. The video begins once it has loaded,
   with a short fade in from black.
4. The steps run in order.
5. After the last step and the scene `hold`, the page rests briefly and the
   scene fades out to black.

Without `start`, the video begins on whatever is showing when the first step
runs (or once the page of a first `go` step has loaded).

### Still scenes

A still shows one file for `hold` seconds (default 3s), with fades. It is not
recorded: `annai build` renders it.

- `.html` and `.htm` files are opened in headless Chromium and screenshotted
  at the viewport size. Relative CSS and images load from the file's folder.
- `.svg` files are scaled to fit, on black.
- `.eml` files, and any still with an `email:` key, are email scenes: see
  [Email scenes](devices.md#email-scenes).
- Anything else is treated as a raster image (PNG, JPEG, WebP, ...), scaled to
  fit and centred on black.

`start` and `setup` are errors on a still. A scene with `sms:` is also drawn at
build time, from the YAML alone.

## Steps

Each step is a mapping with one verb:

| Verb | Value | What it does |
| --- | --- | --- |
| `go` | path or URL | Navigate and wait for the page's `load` event. |
| `click` | locator | Glide the cursor to the element, pause, click (with a ripple). |
| `hover` | locator | Glide the cursor to the element and hover it. |
| `fill` | locator + `value:` | Glide to a field and fill it (the text appears at once, no typing). |
| `select` | locator + `value:` | Glide to a `<select>` and pick the option with that value or label. |
| `drag` | `{from: loc, to: loc, within: loc}` | Press on `from`, glide to `to`, release. `within` is optional and locks the drag to a vertical line through that element's centre. |
| `scroll` | number | Smooth-scroll the window to that many pixels from the top (an absolute position). |
| `highlight` | locator, or `""` | Draw a ring around the element; `""` (or null) ends it. |
| `wait_for` | locator | Wait until the element is visible. |
| `caption` | text | Show a caption; `""` clears it. |
| `hold` | duration | Pause. |
| `screenshot` | name | Save a PNG of the clean page (no overlay) next to the clips. |
| `run` | path | Run a Python hook defining `step(page, ctx)`. See [Hooks](hooks.md). |

<!-- fragment -->
```yaml
steps:
  - go: /settings
  - click: { role: button, name: "Edit profile" }
  - fill: { css: "#display-name", value: "Sam Rivera" }
  - select: { css: "#timezone", value: "Europe/Lisbon" }
  - drag: { from: { text: "Draft the newsletter" }, to: ".col-done .cards" }
  - scroll: 600
  - wait_for: ".toast"
  - screenshot: saved-profile
  - run: ./steps/check_inbox.py
```

A step can have only one verb. Every element wait (a click on something not
there yet, a `wait_for`) gives up after 10 seconds and fails the scene;
navigation gives up after 30 seconds.

A `screenshot` is written to `.build/<scenario>/clips/<scene>-<name>.png`. It shows
the page as filmed: blurred elements are blurred, and there is no cursor,
caption or ring.

### Captions and holds on any step

Any step may also carry `caption:` and `hold:`:

- `caption:` is shown when the step starts and stays until another caption
  replaces it, across steps and page loads. `caption: ""` clears it.
- `hold:` pauses after the step has finished.

A step can also carry `zoom:`, which moves the camera: see
[Zoom and pan](customizing.md#zoom-and-pan).

A step with only `caption:`, only `hold:`, or just those two is valid:

<!-- fragment -->
```yaml
steps:
  - caption: "This is the dashboard."       # a caption step
    hold: 3s                                # ... shown for at least 3s
  - click: { role: button, name: "Export" }
    caption: "Export to CSV in one click."  # shown as the click starts
    hold: 1.5s                              # pause after the click
  - hold: 1s                                # just a pause
  - caption: ""                             # clear the caption
```

!!! note "`caption: null`"
    As a step of its own, `- caption: null` clears the caption, like `""`.
    As a modifier on another verb, `caption: null` leaves the current caption
    alone. Use `""` when you mean "clear".

By default the caption bar is drawn over the bottom of the video, so it can
cover the bottom of the page; `highlight` scrolls its element clear of it. You
can move, size and colour captions: see [Captions](customizing.md#captions).
In a framed scene (a browser window, phone, tablet or mail window) the frame is
laid out around the caption.

Captions are drawn at build time from the scenario, so editing caption text
never needs a re-record, only `annai build`.

### Durations

`hold` takes seconds as a number (`2`, `1.5`) or a string with a unit: `3s`,
`500ms`, `.5s`. Only lowercase `s` and `ms` are accepted; `1m`, `3S` and
negative values are errors.

All the times you write are minimums. Page loads, Playwright's waits and the
cursor's glides add real time on top.

## Locators

A locator says which element a step acts on:

| Form | Example | Finds |
| --- | --- | --- |
| bare string | `".card"` | a CSS selector |
| `css` | `{css: "#title"}` | a CSS selector |
| `text` | `{text: "Save"}` | an element containing that text (case-insensitive, ignoring extra whitespace) |
| `role` | `{role: button}` | an element with that ARIA role |
| `role` + `name` | `{role: button, name: "Add task"}` | an element with that role whose accessible name contains `name` (case-insensitive) |

Use exactly one of `css`, `text` and `role`; `name` only goes with `role`.
Role-and-name locators are usually the sturdiest: they follow what a user sees
rather than how the page is built.

### Picking one of several matches: `nth`

A locator always acts on one element. When several match, annai takes the
first, unless you add `nth`:

<!-- fragment -->
```yaml
steps:
  - hover: { css: ".task-list li", nth: 2 }       # the third match (counts from 0)
  - hover: { css: ".task-list li", nth: -1 }      # the last match
  - hover: { css: ".task-list li", nth: "40%" }   # 40% of the way down the list
```

- An integer is an index from 0; a negative integer counts from the end.
- A percentage string `"NN%"` picks the match at floor(NN% x count), so
  `"0%"` is the first and `"100%"` the last. It must be quoted, and a quoted
  plain number such as `"3"` is rejected.

`nth` is not available on a bare string; use the mapping form.

## Highlight

`highlight` draws a ring in the accent colour around an element (the ring's
colour and padding, and an optional spotlight that dims the rest of the page,
are set in [Highlight and spotlight](customizing.md#highlight-and-spotlight)):

<!-- fragment -->
```yaml
steps:
  - highlight: { css: ".task-list li.is-overdue", nth: 1 }
    caption: "Overdue tasks are red."
    hold: 2s
  - scroll: 300             # the ring moves with the element
  - highlight: "#summary"   # replaces the first ring
    hold: 2s
  - highlight: ""           # ends the ring
```

- annai waits for the element to be visible. If it is not fully on screen
  above the caption bar, annai smooth-scrolls it to the middle first.
- There is one ring at a time. It ends at the next `highlight`, at
  `highlight: ""` (or null), when a `go` starts a navigation, when the element
  is removed or hidden, or at the end of the scene.
- The ring follows the element: its position is measured every 40 ms while
  annai waits (holds, cursor glides, scrolls), so it tracks scrolling and
  animation. See the [ring that follows](../examples/follow.md) example.
- The cursor does not move for a highlight.
- The ring follows the element's corners, like a CSS focus outline: its corner radius is the
  element's own `border-radius` (the largest of its four corners) plus the padding, so a
  square element gets a ring with the padding as its radius. The spotlight's box matches.
  Clips recorded before annai logged the radius keep the old fixed 10 px corners until they
  are re-recorded.

The ring is drawn over everything in the frame, including sticky headers the
element scrolls under.

## The cursor and clicks

annai draws an arrow cursor into the video. It starts each scene in the middle
of the viewport and glides in a straight, eased line to each element that
`click`, `hover`, `fill`, `select` or `drag` acts on (0.2 to 0.7 s, depending
on distance). Between glides it stays still. A `click` pauses 0.4 s on the
element, then shows a ripple in the accent colour as it clicks. The pauses are
the defaults of the [`timing` block](customizing.md#timing), and the cursor's
look (arrow, hand, dot or none) is set in
[Cursor](customizing.md#cursor). On a phone or tablet scene `click` is a tap
and the cursor is a dot where the tap lands; see [Devices](devices.md).

Only movement made through annai is drawn. A hook that moves Playwright's mouse
directly does not move the drawn cursor; see [Hooks](hooks.md).

## URLs

`start` and `go` take a path relative to the `base_url`, or a full URL:

- a value starting with a scheme and `://` (`https://example.com/x`) is used as
  is;
- anything else is joined to `base_url`: `base_url: http://localhost:8000/app/`
  and `go: /settings` give `http://localhost:8000/app/settings`.

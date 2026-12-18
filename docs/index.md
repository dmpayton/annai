# annai

**annai** turns a YAML scenario into a narrated screen-recording mp4.

You describe a walkthrough of a web app as scenes and steps: open this page,
click that button, fill in a field, point at the result, show a caption.
`annai record` drives a real Chromium through it with Playwright and films each
scene. `annai build` then adds the cursor, captions, highlight ring, click
ripple, title cards and fades, and encodes one H.264 mp4.

<video controls muted playsinline preload="metadata" width="100%" src="assets/video/task-board.mp4"></video>

*The [task board tour](examples/task-board.md), recorded and built with annai.*

## Why it works this way

- **Pages are filmed clean.** Nothing is drawn into the page while it records,
  so the app looks and behaves exactly as it does for a user. The overlay is
  composited onto the video afterwards.
- **Captions are cheap to change.** Because the overlay is added at build
  time, fixing a typo in a caption, changing the accent colour or restyling a
  card needs only `annai build`, not a new recording.
- **Scenes are cached.** Each scene is its own clip. `annai status` tells you
  which ones changed, and you re-record just those.
- **Site-agnostic.** Everything specific to your app lives in the scenario,
  optionally sharing settings through a base file, and, if you need them,
  Python hooks (log in, reset data, do something clever in the middle of a
  scene).
- **More than a desktop browser.** A video can mix desktop windows, phones and
  tablets in generic device frames, email and SMS screens drawn from your YAML,
  captions placed around the frame, music and a spoken voiceover, and one
  scenario can be filmed in several languages.

## A 30-second example

Two files, next to each other:

```yaml
# base.yaml
base_url: http://localhost:8000
```

```yaml
# tour.yaml
title: Tour
extends: base.yaml             # shared settings: base_url, style, blur
intro: { card: "A quick tour" }
scenes:
  home:
    start: /
    steps:
      - caption: "This is the home page."
        hold: 3s
      - click: { role: button, name: "Get started" }
        caption: "One click to get going."
        hold: 2s
```

```sh
annai record tour.yaml     # films the scenes -> .build/tour/clips/
annai build tour.yaml      # composites and encodes -> out/tour.mp4
```

## Install

annai needs Python 3.12 or newer and Playwright 1.66 or newer. From a checkout
of the repository:

```sh
uv tool install . --with-executables-from playwright   # puts annai and playwright on PATH
playwright install chromium
```

You do not need a system `ffmpeg`: the build uses the encoder bundled with
MoviePy. See [Getting started](getting-started.md) for other ways to install
and your first recording.

## Where next

- [Getting started](getting-started.md): install, write a scenario, record,
  check status, build.
- [Scenarios and steps](guides/scenarios-and-steps.md): every step verb,
  locators, captions and holds.
- [Cards and style](guides/cards-and-style.md): intro and outro cards,
  colours, fonts, logos, templates.
- [Sharing settings](guides/extends.md): base files and `extends:`.
- [Customizing the video](guides/customizing.md): captions, timing, cursor,
  highlight, output sizes and formats, frames, zoom.
- [Audio and voice](guides/audio-and-voice.md): music, voiceover files and
  text to speech.
- [Devices](guides/devices.md), [SMS scenes](guides/sms.md) and
  [Languages](guides/languages.md).
- [Examples](examples/index.md): short videos with the YAML that made them.
- [Scenario format](reference/scenario-format.md): the complete, normative
  reference.

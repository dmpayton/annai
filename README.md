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

**Documentation:** the full docs live in [`docs/`](docs/index.md) and are built
with MkDocs: `uv run --group docs mkdocs serve`, then open
http://127.0.0.1:8000.

## Install

Python 3.12 or newer. From a checkout:

```sh
uv tool install . --with-executables-from playwright   # puts both annai and playwright on PATH
playwright install chromium
```

annai requires Playwright 1.61 or newer (installed with it). You do not need a
system `ffmpeg`: MoviePy bundles the encoder. To use a Chromium you already
have, set `ANNAI_CHROMIUM` (or the site setting `browser.executable`) and run
`playwright install ffmpeg` instead. To run without installing, prefix commands
with `uv run`. See [Getting started](docs/getting-started.md) for details.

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
annai status tour.yaml     # ok / rebuild / stale / missing per scene
annai build tour.yaml      # out/tour.mp4
```

## Commands

```
annai record SCENARIO [SCENE ...]   record all scenes, or only those named
annai status SCENARIO               per scene: ok / rebuild / stale / missing
annai build  SCENARIO [--strict] [--max-size 10M]
annai --version
```

A bad scenario or site file exits 2 with a message naming the scene, step and
key; a failed scene or build exits 1. See the [CLI reference](docs/reference/cli.md).

## Learn more

- [Scenarios and steps](docs/guides/scenarios-and-steps.md): step verbs,
  locators, captions, holds, highlight.
- [Cards and style](docs/guides/cards-and-style.md): intro/outro cards,
  colours, fonts, logos, templates.
- [Hooks](docs/guides/hooks.md): `setup`, `run` and auth hooks, and the `ctx`
  API.
- [Status and caching](docs/guides/status-and-caching.md): what makes a scene
  `rebuild` or `stale`, and the files annai writes.
- [Blur and privacy](docs/guides/blur-and-privacy.md).
- [Scenario format reference](docs/reference/scenario-format.md): the
  complete specification.
- [Examples](docs/examples/index.md), including the runnable demo in
  [`examples/demo/`](examples/demo/README.md).

## Limitations

- The caption bar is drawn over the bottom of the video and can cover the
  bottom of the page. `highlight` scrolls its target clear of the bar.
- Hooks should move the pointer and wait through `ctx`; raw Playwright mouse
  moves are not drawn, and raw waits freeze the highlight ring.
- Blur is the one thing annai injects into recorded pages. Everything else is
  added at build.
- Changes to the app being recorded are not tracked; re-record by name.
- The build re-encodes the whole video every time (roughly 2x realtime).

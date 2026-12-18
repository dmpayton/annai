# annai

Record scripted browser scenes from a YAML scenario, then build them into one
H.264 mp4 (plus optional webm and gif). Playwright records each scene clean (no cursor, captions or other
overlay in the page) and logs a timeline of what happened; MoviePy then
composites the cursor, captions, highlight ring, click ripple and fades onto the
clips and encodes the video. Because the overlay is added at build time, editing
a caption only needs a rebuild, not a re-record. Scenes are cached, so you can
re-record just the one you changed. A video can mix desktop, phone and tablet
scenes, show email and SMS screens drawn from YAML, add music and a spoken
voiceover, and be filmed in several languages.

Annai is site-agnostic: everything specific to your app lives in the scenario
file (optionally sharing settings through base files with `extends:`) and
optional Python hooks.

**Documentation:** the full docs live in [`docs/`](docs/index.md) and are built
with [Zensical](https://zensical.org): `uv run --group docs zensical serve`, then open
http://127.0.0.1:8000.

## Install

Python 3.12 or newer. From a checkout:

```sh
uv tool install . --with-executables-from playwright   # puts both annai and playwright on PATH
playwright install chromium
```

annai requires Playwright 1.66 or newer (installed with it). You do not need a
system `ffmpeg`: MoviePy bundles the encoder. To use a Chromium you already
have, set `ANNAI_CHROMIUM` (or the `browser.executable` setting) and run
`playwright install ffmpeg` instead. To run without installing, prefix commands
with `uv run`. See [Getting started](docs/getting-started.md) for details.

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
annai record tour.yaml     # .build/tour/clips/home.webm
annai status tour.yaml     # ok / rebuild / stale / missing per scene
annai build tour.yaml      # out/tour.mp4
```

Build artifacts live in `.build/`; add `.build/` and `out/` to your `.gitignore`. Projects from before `.build/` (with `clips/` and `out/<name>.json`) are moved over automatically the first time a command runs, with nothing to re-record.

## Commands

```
annai record SCENARIO [SCENE ...] [--lang TAG]   record all scenes, or only those named
annai status SCENARIO [--lang TAG]               per scene: ok / rebuild / stale / missing
annai build  SCENARIO [--strict] [--max-size 10M] [--lang TAG]
annai voices [--get NAME ...]                    list TTS engines and voices, or download piper and Kokoro voices
annai --version
```

A bad scenario or base file exits 2 with a message saying where the problem
is; a failed scene or build exits 1. See the [CLI reference](docs/reference/cli.md).

## Learn more

- [Scenarios and steps](docs/guides/scenarios-and-steps.md): step verbs,
  locators, captions, holds, highlight.
- [Cards and style](docs/guides/cards-and-style.md): intro/outro cards,
  colours, fonts, logos, templates.
- [Hooks](docs/guides/hooks.md): `setup`, `run` and auth hooks, and the `ctx`
  API.
- [Status and caching](docs/guides/status-and-caching.md): what makes a scene
  `rebuild` or `stale`, and the files annai writes.
- [Sharing settings](docs/guides/extends.md): base files and `extends:`.
- [Customizing the video](docs/guides/customizing.md): captions, timing,
  cursor, highlight and spotlight, output sizes and formats, frames, zoom.
- [Audio and voice](docs/guides/audio-and-voice.md): music, voiceovers and
  text to speech.
- [Devices](docs/guides/devices.md): phone and tablet scenes, email scenes and
  mail windows; [SMS scenes](docs/guides/sms.md).
- [Languages](docs/guides/languages.md): one scenario, several languages.
- [Blur and privacy](docs/guides/blur-and-privacy.md).
- [Scenario format reference](docs/reference/scenario-format.md): the
  complete specification.
- [Examples](docs/examples/index.md), including the runnable demo in
  [`examples/demo/`](examples/demo/README.md).

## Limitations

- In an unframed scene the caption bar is drawn over the bottom of the video and
  can cover the bottom of the page. `highlight` scrolls its target clear of the
  bar. Framed scenes keep a caption, however many lines, clear of the frame.
- Hooks should move the pointer and wait through `ctx`; raw Playwright mouse
  moves are not drawn, and raw waits freeze the highlight ring.
- Blur is the one thing annai injects into recorded pages. Everything else is
  added at build.
- Changes to the app being recorded are not tracked; re-record by name.
- The build re-encodes the whole video every time (roughly 2x realtime).
- Phone and tablet scenes use generic frames (no device variants), SMS scenes are a
  still screen, and email scenes show no attachments or threads. See
  [Devices](docs/guides/devices.md).
- 4k output is slow; `webm` and `gif` are transcoded from the mp4.

## License

MIT; see [LICENSE](LICENSE). This covers the code. Example media keep their own
licences: the showcase voice is CC BY-NC-SA 4.0 and its music is CC0 (see
[examples/demo/README.md](examples/demo/README.md)).

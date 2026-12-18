# Getting started

This page takes you from nothing to a built mp4: install annai, write a base
file and a scenario, record, check status and build.

## Requirements

- Python 3.12 or newer.
- Playwright 1.66 or newer (installed with annai).
- A Chromium for Playwright to drive, plus Playwright's own ffmpeg, which it
  uses to record video. `playwright install chromium` fetches both.
- No system `ffmpeg` or `ffprobe`: the build encodes with the ffmpeg binary
  that MoviePy bundles (imageio-ffmpeg).

## Install

=== "uv tool (recommended)"

    From a checkout of the repository:

    ```sh
    uv tool install . --with-executables-from playwright   # puts both annai and playwright on PATH
    playwright install chromium
    ```

    Plain `uv tool install .` installs only `annai`; the `playwright` command
    then stays inside the tool's environment. If you installed that way, run
    it from there:

    ```sh
    "$(uv tool dir)/annai/bin/playwright" install chromium
    ```

=== "uv run (no install)"

    From a checkout, prefix every command with `uv run`:

    ```sh
    uv run playwright install chromium
    uv run annai record tour.yaml
    ```

### Using a Chromium you already have

Instead of `playwright install chromium` you can point annai at an existing
Chromium or Chrome executable, with the `ANNAI_CHROMIUM` environment variable
or the `browser.executable` setting (a bare name such as `chromium` is looked up on your `PATH`). If both are set, the setting wins. In that case also run `playwright install ffmpeg`: Playwright still needs
its own ffmpeg to record video.

```sh
export ANNAI_CHROMIUM=/usr/bin/chromium
playwright install ffmpeg
```

Check the install with:

```sh
annai --version
```

## Your first scenario

A project is a folder with a scenario file and, if you like, a base file next
to it:

```
project/
  tour.yaml
  base.yaml
```

The **base file** holds what several scenarios share, such as the app's URL.
It takes the same keys as a scenario. At minimum, the base URL:

```yaml
# base.yaml
base_url: http://localhost:8000
```

The **scenario** describes the video. `extends: base.yaml` merges the base
file under it (see [Sharing settings](guides/extends.md); you can also write
`base_url:` in the scenario itself and skip the base file).
`scenes` are filmed one by one, in the order you write them:

```yaml
# tour.yaml
title: Tour
extends: base.yaml
viewport: 1280x720             # default 1920x1080; both numbers must be even

intro:
  card: "Welcome to Demo"
  subtitle: "A two-minute tour"

scenes:
  home:
    start: /                   # first page, relative to base_url
    steps:
      - caption: "This is the home page."
        hold: 3s
      - click: { role: button, name: "Get started" }
        caption: "Get started takes you to the setup wizard."
        hold: 2s
```

Each step does one thing (`click`, `fill`, `scroll`, `highlight`, ...) and can
carry a `caption:` to show and a `hold:` to pause after it. See
[Scenarios and steps](guides/scenarios-and-steps.md) for the full list.

## Record

Start your app so that `base_url` answers, then:

```sh
annai record tour.yaml
```

```
- _intro (rendered at build)
✓ home 6.3s
```

Each scene with steps is filmed in a fresh browser. Cards and stills are not
filmed; they are rendered by `build`, so `record` lists them and moves on. The
clips go to `.build/tour/clips/`, next to the scenario (add `.build/` and `out/` to your `.gitignore`; a project from before `.build/` is moved over automatically the first time a command runs). Relative paths in a scenario
resolve against the scenario file's folder, so you can run annai from
anywhere.

If a scene fails, annai prints `✗ home step 2: <reason>` to stderr, saves a
screenshot of the page to `.build/tour/clips/home.fail.png`, keeps the previous good
clip, carries on with the other scenes and exits 1.

To re-record only some scenes, name them:

```sh
annai record tour.yaml home
```

With a `languages:` list (see [Languages](guides/languages.md)) every
command runs each language; `--lang es-us` limits it to one.

## Check status

```sh
annai status tour.yaml
```

```
_intro  rebuild  run annai build (no re-record needed)
home    rebuild  run annai build (no re-record needed)
```

Each scene is `ok`, `rebuild`, `stale` or `missing`. `rebuild` means only the
video needs building again; `stale` means what is filmed changed and the scene
needs re-recording. [Status and caching](guides/status-and-caching.md) explains
exactly what triggers each.

## Build

```sh
annai build tour.yaml
```

```
/path/to/project/out/tour.mp4
```

The build composites the cursor, captions, highlight ring, click ripples and
fades over each clip, renders the cards, and encodes one mp4 to
`out/tour.mp4`. To aim for a file size, pass `--max-size`:

```sh
annai build tour.yaml --max-size 10M
```

Now edit a caption in `tour.yaml` and run `annai status` again: the scene shows
`rebuild`, not `stale`. Run `annai build` and the new caption is in the video,
with no re-recording.

## Next steps

- Add more steps and scenes: [Scenarios and steps](guides/scenarios-and-steps.md).
- Brand the cards: [Cards and style](guides/cards-and-style.md).
- Share settings between scenarios: [Sharing settings](guides/extends.md).
- Change how captions, the cursor, the camera and the output look:
  [Customizing the video](guides/customizing.md).
- Add music or a voiceover: [Audio and voice](guides/audio-and-voice.md).
- Film phones and tablets, emails and text messages: [Devices](guides/devices.md)
  and [SMS scenes](guides/sms.md).
- Film in several languages: [Languages](guides/languages.md).
- Log in or reset data before a scene: [Hooks](guides/hooks.md).
- Hide secrets: [Blur and privacy](guides/blur-and-privacy.md).
- See it all in one place: the [task board tour](examples/task-board.md).

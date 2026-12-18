# annai demo

A self-contained tour of a tiny task app, "Taskboard". Everything it needs is
in this folder: a static site (no build step, no network), a shared base file, a
scenario, two hooks, an HTML email still and brand assets for the cards.

```
demo.yaml              the scenario (every step verb, a setup hook, a run hook, a still, styled intro/outro cards)
languages.yaml        a short two-language (en-us, es-us) tour with per-language captions, cards, voices and hold (see the Languages guide in docs/guides/languages.md)
devices.yaml          desktop, phone and tablet scenes in one video, plus two phone SMS scenes (Android and iOS looks) and two email scenes (see "Devices" below)
showcase.yaml         the same tour with the customization blocks on (see "The showcase" below)
base.yaml              shared settings, extended by the ten scenarios: base_url http://localhost:8765, accent colour, blur: [".api-key"]
site/                  the app: index.html (task list), tasks.html (board + Add task form), account.html (a fake "Sign in" wall, open with the demo_session cookie)
steps/login.py         auth hook: returns the demo_session cookie that account.html checks (login.yaml)
steps/reset_board.py   setup hook: clears the board's localStorage before a scene
steps/summarize_board.py  run hook: captions progress and highlights the Done column
emails/reminder.html   still shown as its own scene
emails/reminder-body.html  the reminder without its own header block, for the email scene that draws one
emails/overdue.eml     an email still for the phone: an HTML body with the logo inline through cid:
brand/logo.svg         logo shown on both cards (style: logo)
brand/intro-bg.svg     the intro card's background image
brand/bed.ogg          a 14.8 s CC0 loop, the showcase's music bed (see "Music provenance")
```

Seven shorter scenarios share the same app and base file; each is a page in
the docs' examples gallery (`docs/examples/`):

```
cards.yaml             a styled intro card, a still and an html: outro (nothing recorded)
blur.yaml              base and scenario blur: lists together
follow.yaml            a highlight ring that follows its element through a scroll
vertical.yaml          a 9:16 (1080x1920) cut: output.aspect, a portrait viewport, phone-sized captions
vertical-phone.yaml    the same 9:16 cut inside a phone frame: device: phone, devices.phone.viewport 504x896
login.yaml             the auth hook (steps/login.py) signs in, so site/account.html opens past its "Sign in" wall
zoom.yaml              a sticky zoom in, a pan with the cursor, a zoom out
brand/outro.html       the html: outro card used by cards.yaml
```

Record and build them the same way, e.g. `annai build examples/demo/cards.yaml`.

## Run it

Install first (see docs/getting-started.md):

```sh
uv tool install . --with-executables-from playwright
playwright install chromium
```

Then, from the repository root:

```sh
python -m http.server 8765 -d examples/demo/site &   # serve the app
annai record examples/demo/demo.yaml                 # all scenes -> examples/demo/.build/demo/clips/
annai status examples/demo/demo.yaml                 # ok / rebuild / stale / missing per scene
annai build  examples/demo/demo.yaml --max-size 10M  # composites the overlay -> examples/demo/out/demo.mp4
kill %1                                              # stop the server
```

`kill %1` stops the backgrounded server from the same shell; from another
shell, `kill <PID>` with the PID printed when you started it (or `echo $!`
right after starting it).

If `annai` isn't installed, prefix the commands with `uv run` (e.g.
`uv run annai record examples/demo/demo.yaml`, `uv run playwright install chromium`).
Re-record a single scene with `annai record examples/demo/demo.yaml board`.
Recording films clean pages; the cursor, captions and highlight ring are added
by `build`, so after editing only a caption in `demo.yaml`, `annai status`
shows `rebuild` and you just run `annai build` again (no re-record, and no
Chromium unless a caption or card changed). Cards (`_intro`, `_outro`) and the
email still are rendered at build, so `annai record` skips them.
Instead of `playwright install chromium` you can point `ANNAI_CHROMIUM` (or the
`browser.executable` setting) at an existing Chromium/Chrome executable;
then also run `playwright install ffmpeg`, which Playwright needs to record video.

After changing the app itself (anything under `site/`), re-record the scenes it
affects: app changes are not fingerprinted. `annai status` then shows `rebuild`
for them until you run `annai build`.

## Notes on the app

- The "Add task" form is a `<dialog>` opened with `showModal()`, so it sits in the
  browser's top layer. The cursor, captions and ring still draw over it, because
  the overlay is composited onto the video at build, not drawn in the page.
- The intro and outro demonstrate card styling: the scenario's `style: logo`
  (`brand/logo.svg`) on both cards, an image background (`brand/intro-bg.svg`)
  on the intro, and a colour background, text colour and longer `hold` on the
  outro. The accent comes from `base.yaml`.
- Cards are dragged with pointer events, so Playwright's mouse (and annai's
  `drag` verb) drive them.
- Board state lives in `localStorage`; the "Reset demo" button or the
  `reset_board.py` setup hook clears it.

## The showcase

`showcase.yaml` is the same Taskboard tour with the customization features switched
on, to try them side by side with `demo.yaml`:

- `output: {scale: 2, size: 1080p, formats: [mp4, webm, gif], gif_width: 640}`: filmed at 2x,
  built at 1920x1080, and a webm and a 640 px gif written next to the mp4;
- `timing` tweaks (slower glides, longer click pause, a `step_hold`, longer fades);
- top captions on a dark custom background, a hand cursor, and a spotlight highlight in its
  own colour;
- `zoom: {auto: true}`, plus one explicit sticky `zoom: 2` on the Add task click and a
  `zoom: out` step;
- a dark browser frame on the intro card's background image;
- music from `brand/bed.ogg` (a CC0 loop), ducked under any voice;
- a still scene with `style: {cursor: {style: none}}`;
- a spoken voiceover: `voice: captions` with the `piper:en_US-hfc_male-medium` preset, so
  every caption is spoken and the picture waits for the voice (annai runs nothing unless you
  configure it).

**Voiceover setup.** Install piper and fetch the voice once:

```sh
uv tool install piper-tts
uv run annai voices --get en_US-hfc_male-medium   # into ~/.local/share/piper-voices
```

`annai voices` lists what is installed and where it looks. The preset finds the voice by
name, so annai can run from any directory. No piper? Swap in the commented
`espeak-ng:en-us` line. The `hold:` values on the spoken steps are sized to the voice, so
the build prints no overrun warnings; if you change a caption or voice, follow the
`add 'hold: ...'` hints (that needs a re-record of the scene).

```sh
python -m http.server 8765 -d examples/demo/site &
annai record examples/demo/showcase.yaml      # about 40 s
annai build  examples/demo/showcase.yaml      # out/showcase.mp4, .webm and .gif
kill %1
```

Expect the build to take about as long as the video (roughly 45 s for the 50 s video on a desktop) and
the gif to be several MB. Edit a caption and `annai status` shows `rebuild` for that scene;
change `timing.click_pause` and the recorded scenes show `stale`.

## Devices

`devices.yaml` has seven scenes in one video, filmed at a 1280x720 desktop viewport, at 2x,
and built at 1080p:

- `overview`: the desktop site in a dark browser window, its sync key blurred;
- `phone_add`: the site on a phone (taps, the Add task form), scrolling to the new task
  and ringing it;
- `text_alert` and `text_alert_ios`: two SMS scenes drawn from the YAML (`sms:`), in the
  Android look (the accent from `base.yaml`) and the iOS look;
- `tablet_overview`: a landscape tablet (`devices.tablet.viewport: 1180x820`);
- `email_phone`: `emails/overdue.eml` on a phone, with its logo inline through `cid:`;
- `email_desktop`: `emails/reminder-body.html` in a desktop mail window.

`style.frame` sets `theme: dark` (the browser window, the device bodies and the mail window)
and `host: taskboard.app`, which the browser's address field and the phone and tablet
address bars show in place of `localhost:8765`. Every scene has a caption: beside the
phone on phone scenes, under the tablet, browser and mail windows, which are fitted clear
of it (see "Captions" in docs/guides/customizing.md). Both emails end with a "Coming up this week"
list and a footer. The site has a viewport meta tag and one `@media (max-width: 700px)`
block, so the phone shows the stacked board. Only `overview`, `phone_add` and
`tablet_overview` are recorded; the SMS and email scenes are rendered at build.

```sh
python -m http.server 8765 -d examples/demo/site &
annai record examples/demo/devices.yaml       # desktop, phone and tablet scenes
annai build  examples/demo/devices.yaml       # out/devices.mp4
kill %1
```

## Music provenance

`brand/bed.ogg` is "Plasma Grid (Protocol)" from [SFXMint](https://sfxmint.com/free-music/scifi-cyberpunk), released under
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) (public domain; no credit
required). It is a 14.8 s seamless loop, re-encoded from the site's loop WAV to Ogg Vorbis
(48 kHz stereo, `-q:a 5`) with no level change; annai loops it under the video.

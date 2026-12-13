# annai demo

A self-contained tour of a tiny task app, "Taskboard". Everything it needs is
in this folder: a static site (no build step, no network), a site file, a
scenario, two hooks, an HTML email still and brand assets for the cards.

```
demo.yaml              the scenario (every step verb, a setup hook, a run hook, a still, styled intro/outro cards)
sites/demo.yaml        base_url http://localhost:8765, accent colour, blur: [".api-key"]
site/                  the app: index.html (task list), tasks.html (board + Add task form)
steps/reset_board.py   setup hook: clears the board's localStorage before a scene
steps/summarize_board.py  run hook: captions progress and highlights the Done column
emails/reminder.html   still shown as its own scene
brand/logo.svg         logo shown on both cards (style: logo)
brand/intro-bg.svg     the intro card's background image
```

Three shorter scenarios share the same app and site file; each is a page in
the docs' examples gallery (`docs/examples/`):

```
cards.yaml             a styled intro card, a still and an html: outro (nothing recorded)
blur.yaml              site and scenario blur: lists together
follow.yaml            a highlight ring that follows its element through a scroll
brand/outro.html       the html: outro card used by cards.yaml
```

Record and build them the same way, e.g. `annai build examples/demo/cards.yaml`.

## Run it

Install first (see the main README):

```sh
uv tool install . --with-executables-from playwright
playwright install chromium
```

Then, from the repository root:

```sh
python -m http.server 8765 -d examples/demo/site &   # serve the app
annai record examples/demo/demo.yaml                 # all scenes -> examples/demo/clips/demo/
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
site setting `browser.executable`) at an existing Chromium/Chrome executable;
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
  outro. The accent comes from the site file.
- Cards are dragged with pointer events, so Playwright's mouse (and annai's
  `drag` verb) drive them.
- Board state lives in `localStorage`; the "Reset demo" button or the
  `reset_board.py` setup hook clears it.

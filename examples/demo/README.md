# annai demo

A self-contained tour of a tiny task app, "Taskboard". Everything it needs is
in this folder: a static site (no build step, no network), a site file, a
scenario, two hooks and an HTML email still.

```
demo.yaml              the scenario (every step verb, a setup hook, a run hook, a still, intro/outro cards)
sites/demo.yaml        base_url http://localhost:8765, accent colour, blur: [".api-key"]
site/                  the app: index.html (task list), tasks.html (board + Add task form)
steps/reset_board.py   setup hook: clears the board's localStorage before a scene
steps/summarize_board.py  run hook: captions progress and highlights the Done column
emails/reminder.html   still shown as its own scene
```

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
site setting `browser.executable`) at an existing Chromium/Chrome executable.

## Notes on the app

- The "Add task" form is a plain positioned `<div>`; a `<dialog>.showModal()` would
  work too, since the overlay is composited onto the video and not drawn in the page.
- Cards are dragged with pointer events, so Playwright's mouse (and annai's
  `drag` verb) drive them.
- Board state lives in `localStorage`; the "Reset demo" button or the
  `reset_board.py` setup hook clears it.

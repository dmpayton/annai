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

From the repository root:

```sh
python -m http.server 8765 -d examples/demo/site &   # serve the app
annai record examples/demo/demo.yaml                 # all scenes -> examples/demo/clips/demo/
annai status examples/demo/demo.yaml                 # ok / missing / stale per scene
annai build  examples/demo/demo.yaml --max-size 10M  # -> examples/demo/out/demo.mp4
```

Re-record a single scene with `annai record examples/demo/demo.yaml board`.
If Chromium was not installed with `playwright install chromium`, point
`ANNAI_CHROMIUM` at a Chromium/Chrome executable.

## Notes on the app

- The "Add task" form is a plain positioned `<div>`, not `<dialog>.showModal()`:
  the browser top layer would paint over annai's cursor and captions.
- Cards are dragged with pointer events, so Playwright's mouse (and annai's
  `drag` verb) drive them. The handler does not call `preventDefault()` on
  `pointerdown`; that would suppress the mouse events annai's cursor follows.
- Board state lives in `localStorage`; the "Reset demo" button or the
  `reset_board.py` setup hook clears it.

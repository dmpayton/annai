# Task board tour

The full demo: a 50-second tour of the Taskboard app. It uses every step
verb, a `setup` hook that resets the board before two scenes, a `run` hook that
reads the board and captions it, an HTML email as a still, and styled intro
and outro cards.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/task-board.mp4"></video>

The files are in `examples/demo/` in the repository:

```
demo.yaml                 the scenario below
base.yaml                 base_url, accent colour, blur: [".api-key"] (extended by every scenario)
site/                     the app: index.html (task list), tasks.html (board + Add task form)
steps/reset_board.py      setup hook: clears the board's localStorage
steps/summarize_board.py  run hook: captions progress, highlights the Done column
emails/reminder.html      the email still
brand/logo.svg            logo on both cards
brand/intro-bg.svg        the intro card's background image
```

## The scenario

```yaml
# examples/demo/demo.yaml
# annai demo: a tour of the bundled Taskboard app (examples/demo/site).
# Exercises every step verb, a setup hook, a run hook, a still, both cards and card styling.
title: Taskboard tour
extends: base.yaml               # base_url, accent, blur
viewport: 1280x720
output:
  scale: 2                       # film at 2x so the 1080p canvas stays sharp
  size: 1080p                    # build a 1920x1080 canvas

style:                          # merges over base.yaml's style, key by key
  logo: brand/logo.svg          # shown above the title on both cards

intro:
  card: "Taskboard"
  subtitle: "A one-minute tour"
  background: brand/intro-bg.svg  # an image (anything that isn't a colour)
outro:
  card: "That's Taskboard"
  subtitle: "Recorded with annai"
  background: "#0c2a21"
  text_color: "#d9f2e8"
  hold: 2.5s

scenes:
  overview:
    start: /index.html
    steps:
      - caption: "My tasks lists everything assigned to you."
        hold: 3s
      - highlight: ".api-key"
        caption: "Secrets like this sync key are blurred in every scene."
        hold: 3s
      - scroll: 300
        caption: "Overdue tasks stand out in red."
      - highlight: { css: ".task-list li.is-overdue", nth: 2 }
        hold: 2.5s
      - highlight: ""               # clear the ring
      - hover: { css: ".task-list li", nth: "50%" }
        caption: "Hover a task for quick actions."
        hold: 3s
      - screenshot: list

  add_task:
    start: /tasks.html
    setup: ./steps/reset_board.py
    steps:
      - caption: "Add a task from the board."
        hold: 2s
      - click: { role: button, name: "Add task" }
      - wait_for: "#task-form"
      - fill: { css: "#title", value: "Water the office plants" }
        caption: "Give it a title, a due date and a priority."
      - fill: { css: "#due", value: "2026-12-19" }
      - select: { css: "#priority", value: "high" }
        hold: 1.2s
      - click: { role: button, name: "Save task" }
      - highlight: { css: ".col-todo .card", nth: -1 }
        caption: "The new card lands at the bottom of To do."
        hold: 3.5s

  board:
    start: /index.html
    setup: ./steps/reset_board.py
    caption: "The board shows the same tasks by status."  # opening caption
    steps:
      - hold: 1.5s
      - go: /tasks.html
        hold: 1.5s
      - drag: { from: { text: "Draft the quarterly newsletter" }, to: ".col-done .cards" }
        caption: "Finished something? Drag it to Done."
        hold: 1.5s
      - run: ./steps/summarize_board.py

  reminder:
    still: emails/reminder.html
    caption: "Overdue tasks also arrive as a morning email."
    hold: 6s
```

## The hooks

```python
# examples/demo/steps/reset_board.py
"""Setup hook: clear the demo app's saved board so the scene starts fresh.

Runs before recording (the screen is still black), so a plain page.goto is fine.
localStorage is per origin, so we have to be on the site to clear it.
"""


def setup(ctx):
    ctx.page.goto(ctx.url("/tasks.html"), wait_until="load")
    ctx.page.evaluate("() => localStorage.clear()")
```

```python
# examples/demo/steps/summarize_board.py
"""Run hook: read the board, caption the progress, and point at the Done column."""


def step(page, ctx):
    done = page.locator(".col-done .card").count()
    total = done + page.locator(".col-todo .card").count()
    ctx.caption(f"{done} of {total} tasks done. The board remembers where you left it.")
    ctx.highlight(".col-done")
    ctx.move(".col-done h2")
    ctx.hold(4)
```

## Things to notice

- **Cards and stills are not recorded.** `annai record` lists `_intro`,
  `reminder` and `_outro` as "rendered at build" and films only `overview`,
  `add_task` and `board`.
- **The overlay draws over a modal.** The Add task form is a `<dialog>` opened
  with `showModal()`, in the browser's top layer. The cursor, caption and
  ring still show over it, because they are composited onto the video, not
  drawn in the page.
- **`nth`** picks one of several matches: `2` (the third overdue task), `-1`
  (the last card), `"50%"` (halfway down the list).
- **The board scene's opening caption** is a scene-level `caption:`, shown
  from the first frame.
- **Captions from hooks**: `summarize_board.py` counts the cards and calls
  `ctx.caption(...)`, so the caption reflects the page at recording time.
- **Blur**: the sync key on the task list is blurred by the base file's
  `blur: [".api-key"]`, in every recorded scene.

## Run it

```sh
python -m http.server 8765 -d examples/demo/site &
annai record examples/demo/demo.yaml
annai status examples/demo/demo.yaml
annai build  examples/demo/demo.yaml --max-size 10M
kill %1
```

Then try editing a caption in `demo.yaml`: `annai status` shows `rebuild` for
that scene, and `annai build` picks it up without re-recording.

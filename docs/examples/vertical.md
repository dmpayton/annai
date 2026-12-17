# Vertical social cut

A 15-second tour of the task board for a phone-shaped canvas. `output.aspect:
"9:16"` builds a 1080x1920 video; a 540x960 viewport, filmed at 2x, gives the
site's stacked mobile layout so the page fills the frame, and the captions are
set large enough to read on a phone.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/vertical.mp4"></video>

```yaml
# examples/demo/vertical.yaml
# A 9:16 cut for phones: aspect sets the canvas, a narrow viewport gives the stacked layout.
title: Vertical social cut
extends: base.yaml
viewport: 540x960                # a portrait page; the site's narrow layout stacks the board
output:
  scale: 2                       # 540x960 filmed at 2x is 1080x1920
  size: 1080p
  aspect: "9:16"                 # build a 1080x1920 canvas
style:
  caption:
    size: 44                     # large enough to read on a phone
    position: bottom

scenes:
  tour:
    start: /tasks.html
    setup: ./steps/reset_board.py
    steps:
      - caption: "Meet Taskboard."
        hold: 2s
      - click: { role: button, name: "Add task" }
        caption: "Add a task..."
      - wait_for: "#task-form"
      - fill: { css: "#title", value: "Ship the vertical cut" }
        hold: 0.5s
      - click: { role: button, name: "Save task" }
        caption: "...in seconds."
        hold: 1.5s
      - highlight: ".card.just-added"
        caption: "Right there on the board."
        hold: 2.5s
      - highlight: ""
        caption: ""
      - go: /index.html
        caption: "Your whole list, one scroll away."
        hold: 2s
      - scroll: 500
        hold: 1s
```

What it shows:

- **`aspect: "9:16"`** with `size: 1080p` makes a 1080x1920 canvas. See
  [Output](../guides/customizing.md#output-scale-size-aspect-and-formats).
- **`viewport: 540x960`** and `scale: 2` film the page at exactly the canvas
  size, so nothing is resampled. The site's narrow layout stacks the columns.
- **`style.caption.size`** makes the captions big and short, for a small screen.

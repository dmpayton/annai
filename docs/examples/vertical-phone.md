# Vertical phone cut

The vertical tour again, this time inside a phone. `device: phone` films every
scene in the phone frame (status bar, address bar and rounded body), and
`output.aspect: "9:16"` builds a 1080x1920 canvas around it. The phone is sized
to fill the tall canvas, and the caption sits in a band below it, clear of the
device.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/vertical-phone.mp4"></video>

```yaml
# examples/demo/vertical-phone.yaml
# A 9:16 cut inside a phone frame: aspect sets the canvas, device: phone draws the frame.
title: Vertical phone cut
extends: base.yaml
viewport: 540x960                # sizes the 9:16 canvas, captions and the UI scale
device: phone                    # every scene is filmed inside the phone frame
output:
  scale: 2                       # 540x960 filmed at 2x is 1080x1920
  size: 1080p
  aspect: "9:16"                 # build a 1080x1920 canvas
style:
  caption:
    size: 44                     # large enough to read on a phone; a longer caption wraps and the band grows to hold it
    position: bottom
  frame:
    host: taskboard.app          # shown in the phone's address bar in place of localhost:8765

devices:
  phone: { viewport: 504x896 }   # 9:16-ish, so the phone fills the tall canvas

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
        caption: "...in just a few seconds."
        hold: 1.5s
      - highlight: ".card.just-added"
        caption: "Right there on the board."
        hold: 2.5s
      - highlight: ""
        caption: ""
      - go: /index.html
        caption: "Your whole list."
        hold: 2s
      - scroll: 500
        hold: 1s
```

What is different from the [vertical cut](vertical.md):

- **`device: phone`** draws the phone frame around the page. See
  [Devices](../guides/devices.md).
- **`devices.phone.viewport: 504x896`** sets the page size inside the phone, a
  9:16-ish shape so the phone fills the canvas. `viewport: 540x960` still sizes
  the canvas, the captions and the UI scale.
- **`style.caption.size: 44`** keeps the captions large; a longer caption wraps
  and the band grows to hold it, and the phone is fitted above it.

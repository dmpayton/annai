# Zoom and pan

The camera moves in on a detail, follows the cursor from row to row, and eases
back out. `zoom:` on a step is sticky: later steps with a target pan to it
until a `zoom: out`.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/zoom.mp4"></video>

```yaml
# examples/demo/zoom.yaml
# The zoom step modifier: zoom in on a detail, pan along with the cursor, zoom out.
title: Zoom and pan
extends: base.yaml
viewport: 1280x720
output:
  scale: 2                       # film at 2x so the zoomed picture stays sharp
  size: 1080p                    # build a 1920x1080 canvas

scenes:
  zoom:
    start: /index.html
    steps:
      - hover: { css: ".task-list li.is-overdue .due", nth: 0 }
        zoom: 2.5                # ease in to 2.5x on the due date and stay there
        caption: "Zoom in on a detail."
        hold: 2.5s
      - hover: { css: ".task-list li.is-overdue .due", nth: 1 }
        caption: "Pan along with the cursor."
        hold: 1.5s
      - hover: { css: ".task-list li.is-overdue .due", nth: 2 }
        hold: 1.5s
      - zoom: out
        caption: "Then zoom back out."
        hold: 2s
```

What it shows:

- **`zoom: 2.5`** on the first `hover` eases in to 2.5x on the due date.
- The next two `hover` steps carry no `zoom:`, so the camera pans to follow the
  cursor at the same scale.
- **`zoom: out`** as a step of its own eases back to the whole page.

See [Zoom and pan](../guides/customizing.md#zoom-and-pan).

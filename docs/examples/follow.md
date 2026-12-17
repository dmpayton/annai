# A ring that follows

A highlight stays on its element while the page scrolls. annai re-measures
the element every 40 ms while it waits (holds, glides, scrolls), and the build
moves the ring between those samples.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/follow.mp4"></video>

```yaml
# examples/demo/follow.yaml
# The highlight ring is re-measured every 40 ms, so it stays on its element while the page scrolls.
title: A ring that follows
extends: base.yaml
viewport: 1280x720
output:
  scale: 2                       # film at 2x so the 1080p canvas stays sharp
  size: 1080p                    # build a 1920x1080 canvas

scenes:
  follow:
    start: /index.html
    steps:
      - highlight: { css: ".task-list li.is-overdue", nth: 1 }
        caption: "Ring an overdue task."
        hold: 1.5s
      - scroll: 220
        caption: "Scroll, and the ring stays on it."
      - scroll: 0
        hold: 1s
      - highlight: ""
        caption: ""
```

What it shows:

- **`nth: 1`** picks the second overdue task.
- **`scroll`** takes an absolute position: `220` scrolls down, `0` back to
  the top. The ring follows both ways.
- **`highlight: ""`** ends the ring, and `caption: ""` as a modifier clears
  the caption on the same step.

See [Highlight](../guides/scenarios-and-steps.md#highlight) for when a ring
ends on its own.

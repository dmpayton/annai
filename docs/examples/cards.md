# Styled cards

A video with nothing recorded: a styled built-in intro card, an HTML email as
a still, and an outro that is a hand-written HTML page. Because there are no
steps scenes, `annai build` alone makes it (`annai record` just lists the
scenes as "rendered at build").

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/cards.mp4"></video>

```yaml
# examples/demo/cards.yaml
# Cards only: nothing is recorded, so `annai build` alone makes the video.
# A styled built-in intro, a still, and an outro that is a hand-written HTML page.
title: Card styles
extends: base.yaml
viewport: 1280x720
output:
  scale: 2                       # film at 2x so the 1080p canvas stays sharp
  size: 1080p                    # build a 1920x1080 canvas

intro:
  card: "Release notes"
  subtitle: "Taskboard 2.4 · December"
  background: "#1b1f3b"         # a colour, so no image is needed
  accent: "#f59f00"             # the bar under the title
  text_color: "#fdf6e3"
  font: "Georgia, serif"
  logo: brand/logo.svg
  hold: 3s

outro:
  html: brand/outro.html        # rendered as is; only `hold` may go with it
  hold: 3s

scenes:
  email:
    still: emails/reminder.html
    caption: "New: a morning email for overdue tasks."
    hold: 3s
```

What it shows:

- **Card styling keys** on the intro: a colour `background`, a different
  `accent` for the bar, `text_color`, `font` and a `logo`. The base file's accent
  (`#0f9d76`) is overridden for this card only.
- **An `html:` card** for the outro (`brand/outro.html`), rendered as is at
  the viewport size. It can carry `hold`, but no styling keys.
- **A still with a caption**: `emails/reminder.html` is rendered by Chromium
  and shown for its `hold`, with the caption over it.

See [Cards and style](../guides/cards-and-style.md) for every key.

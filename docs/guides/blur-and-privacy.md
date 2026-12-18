# Blur and privacy

Demo data has a way of including real API keys, emails and names. `blur:`
lists CSS selectors whose elements annai blurs **in the page, before anything
is filmed**, so the unblurred pixels never reach a clip, a screenshot or the
video.

See the [blurred fields](../examples/blur.md) example for a video.

<figure markdown="span">
  ![A frame from the built video: the Taskboard task list with the calendar sync key and the assignee names blurred into soft grey smudges, a green highlight ring around the key, and the caption "The sync key is blurred in the page, before a frame is filmed."](../assets/img/blur/blurred-frame.webp){ loading=lazy }
  <figcaption>A frame from the built video. Blurred fields stay out of the clip, and the caption and ring are drawn over them later.</figcaption>
</figure>

## Setting it

`blur:` takes a list of CSS selectors. It can go in a base file, in the
scenario, or both; the two lists are added together (the base's selectors
first, duplicates dropped). A scenario cannot remove a selector its base file
blurs.

```yaml
# base.yaml
base_url: http://localhost:8765
blur: [".api-key"]                # every scenario that extends this file
```

```yaml
# privacy.yaml
extends: base.yaml
blur:                             # added to the base's list
  - ".task-list .who"
  - "input[type=email]"
  - "[data-private]"
scenes:
  account:
    start: /index.html
    steps:
      - highlight: ".api-key"
        caption: "Your key is shown here."
        hold: 3s
```

Put selectors that should always be hidden (keys, tokens, account emails) in
the base file, and scenario-specific ones in the scenario.

<figure markdown="span">
  ![Two crops of the same part of the task list stacked one above the other, separated by a grey band and labelled "Without blur" and "With blur". In the top one the sync key tbk_live_7f3a9c21e84d4b0a9e55c1d2 and the assignee name Sam are readable. In the bottom one both are blurred and unreadable.](../assets/img/blur/before-after.webp){ loading=lazy }
  <figcaption>The same frame without <code>blur:</code> (top) and with it (bottom).</figcaption>
</figure>

## How it works

While recording, annai adds one `<style id="annai-blur">` element to every
document the browser loads, with a rule per selector:

```css
.api-key{filter:blur(9px) !important}
```

- It is added by a Playwright init script, before the page's own scripts run,
  and is put back if the page removes it or replaces its `<html>` element.
- It applies across navigations and origins, and inside modal dialogs and
  popovers.
- Each selector gets its own rule, so one invalid selector disables only
  itself. Selectors are not checked when the scenario loads.
- This style is the only thing annai adds to a recorded page. The cursor,
  captions and ring are composited later, so they never interfere with what is
  blurred.

## What is blurred, and what is not

| | Blurred |
| --- | --- |
| Recorded pages (steps scenes) | yes |
| `screenshot` steps and `.fail.png` screenshots | yes (they show the page as filmed) |
| HTML (`.html`, `.htm`) and SVG stills | yes, at build |
| Email scene bodies (`.eml`, or HTML with `email:`) | yes, at build |
| Raster stills (PNG, JPEG, ...) | **no** |
| Cards, including `html:` cards | **no** |
| SMS screens | **no** (every text on them is your own) |
| Captions | **no** |

Blur only covers what is on the page. Text you write into a caption, a card or
an image still is shown as is.

## Checklist

- **Check the video, not just the page.** Blur is a 9 px Gaussian filter; it
  hides normal-sized text, but very large or high-contrast text can stay
  partly readable. Scrub through the built mp4 before you publish it.
- **Use stable selectors.** If the app's markup changes and a selector no
  longer matches, the value is filmed in the clear. Re-record after app
  changes (they are not tracked, see
  [Status and caching](status-and-caching.md)), and prefer attributes you
  control, such as `[data-private]`.
- **Inputs being filled.** `fill` puts the value into the field at once; blur
  the field itself (`#password`, `input[type=email]`) if what is typed is
  private.
- **Shadow DOM.** The style lives in the document, so like any stylesheet it
  does not reach inside a web component's shadow root. Blur the component's
  host element instead.
- **Clips are clean recordings.** The `.webm` files in `.build/` are already
  blurred, but they hold everything else the browser showed, including the
  setup and page load the build cuts. Treat `.build/` as private, and keep it
  out of version control.
- **Changing `blur` makes scenes stale.** The selector lists are part of the
  record fingerprint, so `annai status` asks you to re-record.

Prefer fake data where you can. Blur is a safety net, not a substitute for a
demo account.

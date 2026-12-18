# Cards and style

`intro:` and `outro:` add full-screen title cards before and after your scenes.
`style:` sets the look shared by cards and the overlay: caption font, accent
colour, logo and card template. Cards are rendered at build time, so changing
any of this needs only `annai build`, never a re-record.

See the [styled cards](../examples/cards.md) example for a video.

## A card

```yaml
base_url: http://localhost:8000
intro:
  card: "Getting started"      # the title
  subtitle: "A two-minute tour"
outro:
  card: "Questions?"
scenes:
  home: { start: /, steps: [{ hold: 2s }] }
```

The built-in card shows an optional logo, the title, a short accent-coloured
bar and the subtitle, centred on an accent-coloured background with a soft
light-to-dark sheen. It is shown for 3 seconds by default, fading in from and
out to black. Cards are the scenes `_intro` and `_outro`: they appear in
`annai status`, and the build order is `_intro`, your scenes, `_outro`.

## Card keys

Every card takes these keys:

<!-- fragment -->
```yaml
intro:
  card: "Getting started"      # title (required, unless html: is used)
  subtitle: "A two-minute tour"
  accent: "#e8590c"            # the bar under the title, and the default background
  background: "#101828"        # a colour, or an image path (default: the accent)
  text_color: "#ffffff"        # default white
  font: "Georgia, serif"       # default: the style's caption_font
  logo: ./brand/logo.svg       # a path; false hides the scenario or base logo
  hold: 4s                     # default 3s; must be more than 0
```

A card also takes `voice:`, an audio file played over it (or `false` for silence); see
[Audio and voice](audio-and-voice.md).

Unknown keys are errors.

### Colours

`accent`, `text_color` and a colour `background` accept:

- hex: `"#e8590c"`, `"#fff"`, `"#10182880"`;
- a colour name: `navy`, `white`, `transparent`;
- `rgb()`, `rgba()`, `hsl()`, `hsla()`, `hwb()`, `lab()`, `lch()`, `oklab()`,
  `oklch()` or `color()` with plain arguments: `"rgb(16 24 40 / 80%)"`.

`url()`, `var()` and nested functions are rejected, and an invalid colour is an
error at load.

!!! warning "Quote hex colours"
    In YAML, an unquoted `#` starts a comment. `accent: #e8590c` is read as
    `accent:` with no value, and the default is used. Write `accent: "#e8590c"`.

### Fonts

`font` (and the style's `caption_font`) is a CSS font family list such as
`Inter` or `"Georgia, serif"`. annai appends its own fallbacks
(`"Inter", "Helvetica Neue", Arial, sans-serif`). The font must be installed
where the build runs; Chromium renders the cards and captions.

### Backgrounds: colour first

`background` is read as a colour if it parses as one, and as an image path
otherwise:

<!-- fragment -->
```yaml
intro:
  card: "Taskboard"
  background: brand/intro-bg.svg     # not a colour: an image, relative to the scenario
outro:
  card: "Thanks"
  background: "#0c2a21"              # a colour
```

An image path must exist when the scenario loads. It is stretched to cover the
card (`center/cover`). The built-in card adds a dark scrim over an image so the
text stays readable.

Because colours are checked first, a bare word is always a colour name. To use
an image file with no extension called `bg`, write `./bg`.

### Logos

`logo` is an image path shown above the title (any format Chromium shows, SVG
included), or `false`. A card's `logo` overrides the style's; `logo: false` on
a card hides a logo the scenario or base style would otherwise add.

### HTML cards

Instead of `card:`, a card can be a whole page of your own:

<!-- fragment -->
```yaml
outro:
  html: brand/outro.html   # rendered as is, at the viewport size
  hold: 3s
```

An `html:` card is rendered as is. It cannot be combined with `card`,
`subtitle` or any styling key (`accent`, `background`, `text_color`, `font`,
`logo`, not even `logo: false`); only `hold` is allowed.

!!! note "Assets are not tracked"
    annai notices when the HTML file itself changes, but not the images or
    stylesheets it loads. After changing one of those, also edit the HTML
    file (the render cache keys on its bytes, so any change will do, such as
    a comment), or delete `.build/<scenario>/clips/render/`, so the build re-renders
    it. Touching the file is not enough. The same goes for HTML stills and
    card templates.

## Style

`style:` can appear in a base file and in the scenario. Its basic keys are:

<!-- fragment -->
```yaml
style:
  caption_font: Inter           # captions, and cards without their own font
  accent: "#3b5bdb"             # highlight ring, click ripple, card bar and default card background
  logo: ./brand/logo.svg        # on every card; false hides an inherited logo
  card_template: ./card.html    # replaces the built-in card page
```

The default accent is `#2563eb`. Paths in `style:` resolve against the file
that contains it: the base file's folder for the base's style, the scenario's
folder for the scenario's.

### Precedence

Each key is resolved on its own:

1. the card's own key (cards only: `accent`, `font`, `logo`);
2. the scenario's `style`;
3. the base file's `style`;
4. the default.

So a base file can set a house accent and logo, a scenario can change just the
accent, and one card can change just its font. `logo: false` at any level
hides a logo set at the levels below it.

```yaml
# base.yaml
base_url: http://localhost:8765
style:
  accent: "#0f9d76"
  logo: ./logo.svg
```

<!-- fragment -->
```yaml
# tour.yaml (extends base.yaml): the accent stays #0f9d76; the logo is hidden on the outro only
style:
  caption_font: "Georgia, serif"
outro:
  card: "Thanks for watching"
  logo: false
```

## Card templates

`style.card_template` replaces the built-in card page with an HTML file of
your own, used for every `card:` card (not `html:` cards). annai fills in these
placeholders, written `{{name}}` (spaces inside the braces are fine):

| Placeholder | Value |
| --- | --- |
| `{{title}}` | the title, HTML-escaped |
| `{{subtitle}}` | `<p class="subtitle">...</p>`, or empty |
| `{{logo}}` | `<img class="logo" src="data:..." alt="">`, or empty |
| `{{accent}}` | the accent colour |
| `{{text_color}}` | the text colour |
| `{{background}}` | a CSS `background` value: the colour, the sheen over the accent, or `url("data:...") center/cover no-repeat` for an image |
| `{{font}}` | the font stack |
| `{{width}}`, `{{height}}` | the canvas size, such as `1920px` |

```html
<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
  body { margin: 0; width: {{width}}; height: {{height}};
         display: grid; place-content: center; text-align: center;
         background: {{background}}; color: {{text_color}}; font-family: {{font}}; }
  h1 { font-size: 80px; border-bottom: 8px solid {{accent}}; }
</style>
</head>
<body>{{logo}}<h1>{{title}}</h1>{{subtitle}}</body>
</html>
```

An unknown placeholder is an error at load. Because `{{background}}` can hold
`url("...")` with double quotes, put it in a `<style>` block (or a
single-quoted attribute). The built-in card's dark scrim over image
backgrounds is not applied to templates.

## Caption style

By default captions are a dark, rounded bar centred at the bottom of the video,
with white semi-bold text; `caption_font` sets its font and the accent colour
is not used for them. The `style.caption` block changes the position, size,
colours, width and margin, and `caption_template` replaces the caption page:
see [Captions](customizing.md#captions). The same `style:` mapping also holds
the cursor, highlight, zoom and frame blocks
([Customizing the video](customizing.md)).

A scene can set `caption`, `cursor`, `highlight` and `zoom` in its own
`style:`, for that scene only. `caption_font` can be a per-language set (see
[Languages](languages.md)).

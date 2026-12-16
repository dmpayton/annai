# Languages

One scenario file can film the same tour in several languages: captions, cards
and the spoken voice in each language, and the app itself in that language
wherever it translates itself. The translations sit inline, next to the text
they translate.

<!-- fragment -->
```yaml
languages: [en-us, es-us]
audio:
  tts:
    en-us: hub:hfc-male-english-us-medium
    es-us: hub:claude-mexican-spanish-high-piper-voices
scenes:
  overview:
    steps:
      - caption:
          en-us: "My tasks lists everything assigned to you."
          es-us: "Mis tareas muestra todo lo que tienes asignado."
```

A complete two-language scenario is in `examples/demo/languages.yaml`.

- `languages:` is a list of BCP 47 tags, matched case-insensitively (`en-us` is
  `en-US`). There is no primary language: every command covers every listed
  language, and list order is only the order they are processed and reported
  in. Duplicates are an error. Quote tags YAML would read as something else
  (`'no'` for Norwegian). Without `languages:` there is one video, with the
  paths and outputs of a plain scenario.
- A per-language set is a mapping whose keys are every listed language. The keys
  must be the full tags exactly as listed in `languages:` (`en-us`, not `en`).
  A set with some of the languages, or with extra keys beside them, is an error
  naming its YAML path (for example `scenes.overview.steps[0].caption: no value
  for es-us`). A set cannot nest inside another set, and a set in a scenario
  without `languages:` is an error.
- A set can stand in for any value, at any depth, in the scenario and in base
  files: captions, card text, `title`, `audio` settings and `tts:` argv lists,
  `hold:` and other durations, locators and their fields, `fill` values, and
  `go` / `start` paths. Each language gets the same pass of validation as a
  plain value.
- The browser is started with that language as its locale, so a site that
  honours `Accept-Language` or `navigator.language` is filmed translated. A site
  that ignores them is filmed as it is.
- Outputs are `out/<name>.<lang>.<ext>` and `out/<name>.<lang>.json` (for
  example `out/tour.es-us.mp4`), with the tag in lower case. Clips live under
  `clips/<name>/<lang>/`.
- `record`, `build` and `status` run every language; `record` and `status` print
  one block per language. `--lang es-us` (repeatable) runs only the ones you name; a tag the
  scenario does not list is a usage error. A failure in one language stops the
  command with exit 1, and languages already finished keep their outputs. A
  scenario error in any language exits 2 before anything runs.
- Staleness is per language: editing the Spanish caption or Spanish voice
  rebuilds Spanish only, and editing a Spanish locator re-records Spanish only.
- Each language's captions are spoken by its own `tts:`. A voice that runs long
  in one language is fixed with a per-language `hold:`.
- Use full tags when a bare one is also a scenario key: Tongan `to` clashes with
  `drag: {to: ...}` and fails to load, so write `to-TO`.
- Hooks see the language as `ctx.lang` and `ANNAI_LANG` (see [Hooks](hooks.md)).

Non-Latin scripts: captions and cards are drawn by Chromium with the default
font stack (Inter, Helvetica Neue, Arial, sans-serif), and Chromium falls back
to whatever font the machine has for a character that stack lacks. CJK, Arabic
and Devanagari render when a font for the script is installed; without one,
expect empty boxes (not tested). Install a font for each script on the machine
that runs `annai build`, or name one for that language with a set under
`style:`, for example `style: {caption_font: {en-us: Inter, ja-jp: Noto Sans JP}}`.
The caption and card pages set no `lang` attribute, so characters shared by
Chinese, Japanese and Korean may be drawn with another language's regional
glyph forms. Right-to-left layout is not supported: Arabic text is shaped
correctly, but boxes, cards and captions are not mirrored. A caption beside a phone aligns
its lines to the start of its own direction, though its box stays at the left; SMS
bubbles, names and the composer hint follow their text's direction too (see
[SMS scenes](sms.md)).

Prefer finding elements by css or a test id (`css: "[data-testid=add-task]"`)
over their visible text (`role` with `name`, or `text`). Text lookups break when
the site is translated, and every one then needs a per-language set. Keep text
lookups for sites that are only filmed in one language.


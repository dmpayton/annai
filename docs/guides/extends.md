# Sharing settings with extends

Settings that every scenario of a project shares (the app's URL, the accent
colour, selectors to blur, a browser, an auth hook) live in a base file. A
scenario names it with `extends:`.

<!-- fragment -->
```yaml
# base.yaml
base_url: http://localhost:8000
auth:
  hook: ./auth.py            # optional
browser:
  executable: /path/to/chrome   # optional (takes precedence over ANNAI_CHROMIUM)
style:
  caption_font: Inter
  accent: "#3b5bdb"
  logo: ./logo.svg
  card_template: ./card.html
blur: [".api-key"]           # selectors blurred on recorded pages and HTML/SVG stills
```

<!-- fragment -->
```yaml
# tour.yaml
extends: base.yaml           # or a list: [base.yaml, team.yaml]
title: Tour
style: { accent: "#e8590c" } # merges over the base's style, key by key
scenes:
  home: { start: /, steps: [{ caption: "Hello." }] }
```

A base file takes the same keys as a scenario (`title`, `extends`, `base_url`,
`auth`, `browser`, `viewport`, `intro`, `outro`, `scenes`, `blur`, `style`,
`timing`, `output`, `audio`, `languages`, `device`, `devices`), and unknown keys are errors there too.
Only the merged result has to be a complete scenario: a base needs no `scenes`,
`title` or `base_url`, but `base_url` is required once everything is merged (and
`scenes` too: `annai record base.yaml` fails with `missing key 'scenes'`).

**Order.** `extends:` takes one path or a list. Later entries win over earlier
ones, and the file that names them wins over all of them. A base may extend
another base. A cycle is an error naming the files in the loop
(`extends: cycle: tour.yaml -> base.yaml -> tour.yaml`).

**Merge rules.**

- Mappings merge key by key: set `style: {accent: ...}` in the scenario and the
  base's `caption_font` stays. The same goes for `timing`, `output`, `audio`,
  `auth`, `browser` and every nested block.
- Lists and scalars replace the base's value. `steps` and `formats` are never
  appended to.
- `blur` is the one exception: it adds up. The base's selectors come first, then
  the scenario's, with duplicates dropped. A scenario cannot drop a selector a
  base blurs (that keeps a base's `.api-key` from being un-blurred by accident),
  and `blur: []` does not clear it either.
- `null` keeps the base value; it does not unset it. To switch something off,
  give an explicit value: `logo: false`, `music_volume: 0`. A base value with no
  such off value (a `base_url`, an `auth.hook`) can only be replaced.
- `scenes` merge by name: the base's scenes come first in order, then the
  scenario's new ones. A scene with the same name replaces the base's scene
  whole (its steps are not merged). A `null` scene is not a way to delete one;
  it is an error.
- `intro` and `outro` cards are mappings too, so they merge key by key: a
  scenario cannot swap a base's text card (`card:`) for an `html:` card, or drop
  its `background`, because the base's keys stay. Keep such cards out of the
  base and write them in each scenario.

**Paths.** The path in `extends:` is relative to the file that names it, and so
is every other path in a base (`auth.hook`, `browser.executable`, `logo`,
`card_template`, `music`, a `background` image, a scene's `setup` hook
and so on): it resolves against the base file it is written in, not against the
scenario. An `extends` path must stay inside the scenario's folder (the folder
of the file you run `annai` on, and below it): `..` escapes and symlinks that
point out are an error (`key 'extends': ../x.yaml is outside the project
folder ...`). A base reached through a symlink that stays inside the folder
resolves its own relative paths against the link's target, not the link.

**Languages.** `languages:` and per-language sets may live in a base. The files
are merged first and the sets are resolved once, on the result. A set merges with
what is under the same key in the other file, so a key that varies by language
must be a set in the base too, or not set there: a base `intro: {card: Hi}` with
a scenario `intro: {en-us: {...}, es-us: {...}}` is an error (`intro: key 'card'
is not one of the languages`), because the scenario cannot remove `card`.

**Errors.** Mistakes in a file are reported against it (`base file ...`,
`scenario ...`), exit 2. A mistake that only shows after the merge says
`scenario ... (with bases)`: the key may be written in one of the base files. A
missing or unreadable base, a bad `extends:` value and a cycle all exit 2. The
old `site:` key is an error too, and says how to migrate.

**Caching.** Fingerprints follow the merged result, so editing a base re-records
or rebuilds exactly what the same edit in the scenario would (see
[Clips, status and caching](status-and-caching.md)).

`blur:` applies to recorded pages, HTML/SVG stills and email bodies; cards (including `html:`
cards), raster stills and SMS screens are not blurred.

## Migrating from site files

Site files (`sites/<name>.yaml`, `site: <name>`)
are gone. Move the file next to your scenarios as a base file (for example
`base.yaml`), fix its relative paths so they resolve from its new place, and
replace `site: <name>` with `extends: base.yaml` in each scenario. Nothing is
re-recorded or rebuilt: the scenario's fingerprints are the same as before. A
scenario's own `blur:` adds to the base's, as it did with a site file. (A
selector written in both counts once now, which re-records a scene that
repeated one.)


# SMS scenes

A scene with an `sms:` key shows a phone messaging screen drawn from the YAML alone: no
screenshot, nothing recorded.

<!-- fragment -->
```yaml
scenes:
  text_alert:
    device: phone
    sms:
      look: android                # optional: android (default) or ios
      name: Taskboard              # required: the contact shown in the app bar
      time: "Today 8:02 AM"        # optional: the separator above the first message
      accent: "#0f9d76"            # optional: app bar and outgoing bubbles
      placeholder: "Text message"  # optional: composer hint
      messages:                    # required, at least one
        - them: "3 tasks are overdue: Renew the domain name, Submit the expense report"
        - me: "Snooze the domain one to Friday"
    caption: "A text message tells you when tasks are overdue."
    hold: 3s
```

| Key | Default | |
|---|---|---|
| `look` | `android` | `android` or `ios` |
| `name` | required | the contact, in the app bar (iOS: under the avatar) |
| `time` | none | the separator above the first message; none when left out |
| `accent` | Android: the scenario's `style.accent` when it is a hex colour, else `#0f9d76`; iOS: `#0a84ff` | a `#rgb` or `#rrggbb` colour: the app bar (iOS: the avatar, the chevron and the send button) and your bubbles |
| `placeholder` | `Text message` (iOS: `Text Message`) | the composer's hint |
| `messages` | required | a list, each `them: text` (left, grey) or `me: text` (right, accent) |

- **Where.** An SMS scene needs `device: phone` or `tablet`, from the scene, the scenario
  or a base file; anything else is an error naming the scene.
- **A scene kind of its own.** `sms:` cannot be combined with `still`, `steps`, `start`,
  `setup` or `email`. It takes `caption`, `hold`, `voice`, `style` and `device`. Like a
  still, it shows for `hold` (default `timing.still_hold`, 3 s), which must be above 0.
  Unknown keys under `sms:` are errors, and so is `delivered` (there is no delivery
  receipt).
- **Errors.** Each names the scene, for example `scene 'text_alert': key 'sms.name' is
  required`. The others: an empty `name`; a `look` other than `android` or `ios`; an
  `accent` that is not `#rgb` or `#rrggbb` (named colours and `rgb()` are refused); a
  missing or empty `messages` list; a message that is not one `them:` or `me:` key with a
  text (`sms message 3: must be one key, them or me, with a text`) or whose text is blank;
  a non-text `name`, `time` or `placeholder`; and `sms:` combined with one of the keys above.
  A `null` value counts as not set, so `time: null` shows no separator.
- **Text.** Numbers become text, so quote a time such as `"8:02"`, which YAML would read
  as a number. Every text may be a per-language set, like a caption. Right-to-left text
  (Arabic, Hebrew) reads in its own direction, in a bubble on its sender's side. Markup in
  any text is shown as written, never parsed.
- **The screen.** It is the device screen under the status bar; on the Android look the
  status bar takes the accent 15% darker with white clock and icons. Messages from the same
  side group with tighter spacing. A conversation that fits starts at the top, under the app
  bar; one taller than the screen keeps the newest
  messages and the composer in view, and the oldest are cut off under the app bar. On a
  tablet the same layout spans the wider screen. Bubbles
  wrap at about 74% of a phone's width (60% on a tablet), long words and URLs included,
  and keep their line breaks (runs of spaces collapse to one); a bubble that wraps is as
  wide as its longest line.
- **The `ios` look.** An iMessage-like thread: a pale header in one band with the status
  bar, a back chevron, a round avatar with the name's initial on the accent and the name
  centred under it, no call or menu icons; grey incoming and accent outgoing bubbles, with
  a tail on the last bubble of each group; a rounded field with a round accent send arrow
  inside its right end. The default accent is the iOS blue `#0a84ff`: the scenario's
  `style.accent` is not used (set `sms.accent` to change it). The placeholder defaults to
  `Text Message`. The status bar stays light with dark clock and icons whatever
  `frame.theme` is.
- **Languages.** The default placeholder is English whatever the language. When the
  scenario lists `languages:`, give `placeholder` a per-language set:

  <!-- fragment -->
  ```yaml
  languages: [en-us, es-us]
  scenes:
    text_alert:
      device: phone
      sms:
        name: Taskboard
        placeholder: {en-us: "Text message", es-us: "Mensaje de texto"}
        messages:
          - them: {en-us: "3 tasks are overdue.", es-us: "3 tareas vencidas."}
  ```
- **Rendering.** The screen is rendered offline with JavaScript off, like an email still;
  it loads nothing (the icons are inline SVG) and `blur:` does not apply (every text on it
  is your own). Nothing is recorded: an edit to `sms:` shows `rebuild` in `annai status`,
  never `stale` or `missing`.
- **Not shown:** animation (bubbles appearing, a typing indicator), images, reactions, read
  or delivery receipts and group chats. The screen is a still.


# Devices: phone and tablet scenes

A video can mix desktop, phone and tablet scenes. One key, `device:`, picks per scene
between `desktop` (the default), `phone` and `tablet`. Phone and tablet are the
touch devices: a touch browser at the device's size (less its status and address bars),
filmed inside a generic device frame, with a tap marker instead of a mouse pointer.

<!-- fragment -->
```yaml
device: desktop            # optional default for every scene (also allowed in a base file)
devices:                   # optional tuning of the presets
  phone: { viewport: 390x844 }
  tablet: { viewport: 1180x820 }   # landscape; default 820x1180
scenes:
  overview: { start: /index.html, steps: [{ caption: "The desktop site." }] }
  alerts:
    device: phone
    start: /alerts/
    steps: [{ caption: "The same page on a phone." }]
  inbox:
    device: phone
    still: screens/inbox.png
  dashboard:
    device: tablet
    start: /dashboard/
    steps: [{ caption: "And on a tablet." }]
```

<figure markdown="span">
  ![A desktop scene: the Taskboard task list in a browser window with traffic lights and a taskboard.app address bar, over a slate background, with the caption "The Taskboard web app on a laptop."](../assets/img/devices/desktop-window.webp){ loading=lazy }
  <figcaption>A desktop scene, in a browser window.</figcaption>
</figure>

<figure markdown="span">
  ![The same Taskboard site recorded on a phone: a Board page with task cards inside a phone frame with a status bar and address bar, and the caption "The same site on a phone." at the lower left.](../assets/img/devices/phone-recorded.webp){ loading=lazy }
  <figcaption><code>device: phone</code>: the page is recorded at the phone's size and filmed inside the frame, with the caption beside it.</figcaption>
</figure>

<figure markdown="span">
  ![The Taskboard task list on a landscape tablet frame with a camera dot, a status bar and the address bar taskboard.app, captioned "And on a tablet."](../assets/img/devices/tablet.webp){ loading=lazy }
  <figcaption><code>device: tablet</code>, here with <code>devices.tablet.viewport: 1180x820</code>.</figcaption>
</figure>

- **Precedence.** `device:` may be set in a base file (via `extends`), the scenario or a
  scene; the most specific wins (base, then scenario, then scene). With no `device:`
  anywhere, every scene is a desktop scene.
- **`devices:`** tunes the presets and accepts only `phone.viewport` (default `390x844`)
  and `tablet.viewport` (default `820x1180`); any other key is an error. The viewport is
  the device's whole screen, bars included (see "Status and address bars" below). Both
  must be even and positive, and tall enough for the bars (at least 94 px on a phone, 90
  on a tablet). The phone must be portrait (width below height); the tablet may be
  portrait or landscape. A base file's and the scenario's `devices:` merge per key, the
  scenario winning. An explicit `device: desktop`, or a `devices:` block with no touch
  scene, changes nothing.
- **`desktop`** is the scenario's `viewport` and `style.frame`. The
  canvas, captions and cards stay tied to the scenario `viewport` and `output.size`; cards
  ignore `device:`. For a portrait video, set `output.size` or `aspect` as usual.
- **Emulation and user agents.** A touch scene gets its own browser context: the page
  viewport (the screen less its bars) on a screen of the device's size, touch on, mobile viewport handling, and a generic Chrome user agent (the phone's
  carries the `Mobile` token, the tablet's does not, so sites serve their tablet layout).
  `output.scale` sets the pixel density as for any scene. An `auth` hook runs in every
  scene's own context, touch included, and its cookies are added there, so they sign the
  user in on every device.
- **Touch model.** On a touch scene `click` is a tap and shows the tap marker. `fill` and
  `select` work as usual and also show the dot on the field. `hover` stays a hover, with no
  dot. `drag` uses mouse events, as on the desktop.
- **Tap marker and `style.cursor`.** The cursor is a dot that appears where a tap lands,
  presses and fades; no pointer travels between taps. The click ripple
  (`cursor.ripple`, `ripple_color`) plays on each tap. On touch scenes `cursor.style` is
  ignored (the dot is the cursor) and `cursor.size` scales the dot. Desktop scenes keep
  their cursor settings. Hooks can read `ctx.device` and `ctx.touch`, and on touch
  `ctx.click` taps.
- **Frames.** `phone` and `tablet` are generic, unbranded frames: a rounded body, a slim
  bezel, a camera dot centred on the top bezel and a 1 px rim around the body (light on a
  dark body, dark on a light one) so it stands off any background. The bezel is 2.5% of
  the screen's short side on a phone and 3.5% on a tablet; the body's corners are 10% of
  its short side on a phone and 7% on a tablet, and the screen's corners follow them. These
  scale with the device on the canvas, never with `frame.radius`. The frames are chosen only by
  `device:` (writing `phone` as `style.frame.window` is an error). The device is fitted
  inside the canvas minus `frame.padding` (default 48) and centred, so portrait and
  landscape outputs both work, with no cropping. `frame.theme` (`dark` or `light`) sets the
  body colour; `background` (default `#64748b`), `padding` and `shadow` apply as for any
  frame; `title` and `radius` do not. Zoom,
  highlight, spotlight and blur act inside the page. A captioned phone scene puts its
  caption beside the phone, at the lower left (see the phone image above); a captioned tablet is fitted
  above (or below) the caption band (see the tablet image). See [Captions](customizing.md#captions).
- **Status and address bars.** Every phone and tablet scene has a status bar at the top of
  the screen (28 CSS px on a phone, 24 on a tablet): `9:41` at the left, signal, Wi-Fi and
  battery at the right, dark on light or white on near-black by `frame.theme` (an SMS scene
  sets its own colours, see [SMS scenes](sms.md)). The clock and icons are inset from the screen's sides by the screen's corner radius or 5% of its width,
  whichever is larger, so they clear the rounded corners. A web scene
  adds a 44 px address bar under it: a rounded pill with a lock and the host only, no path.
  The host follows the desktop frame's rules: `frame.host` replaces `base_url`'s host,
  a `go` to another site shows that site, a fixed-text `url:` is shown as written, and
  `url: false` hides the address bar and gives its height to the page. An email scene has
  its header strip under the status bar; an HTML or SVG still and an SMS scene (see
  [SMS scenes](sms.md)) the status bar only; an image still (`.png`, `.jpg`, ...) no bars at all, since a phone screenshot has its own.
- **Which page size the site sees.** The page is the screen less the bars above it. With
  the default phone (390x844) a web scene's page is 390x772 (390x816 with `url: false`),
  an email body 390x752 and an HTML still 390x816; on the default tablet (820x1180) a web
  page is 820x1112. `window.innerHeight` reports that height and `screen.height` the
  screen's. Changing the bars' size (a device viewport, or `url: false`) re-records the
  touch web scenes it affects; desktop scenes never change.
- **Image stills.** A `.png`, `.jpg` or `.webp` still on a touch device sets the screen's
  shape: the device is built around the image's own aspect ratio, and the image fills the
  whole screen with no bars. For a sharp result the
  image should be at least as tall as the device's screen on the canvas: about 900 px for
  1080p and 1800 px for 4K. A phone screenshot such as 1080x2400 is plenty. HTML and SVG
  stills on a touch device render without mobile emulation, at the screen size less the
  status bar.
- **Your site needs a viewport meta tag** for its phone layout:
  `<meta name="viewport" content="width=device-width">`. Without it a phone shows the
  desktop layout, squeezed.

A video's scenes may change frame freely; each scene is staged with its own geometry and
the scene fade covers the change.

## Email scenes

A still is an email scene when it has an `email:` key or its `still:` is a `.eml` file.
`email:` is allowed only on still scenes.

<!-- fragment -->
```yaml
scenes:
  reminder:
    still: emails/reminder.html
    email: { from: "Taskboard <noreply@taskboard.app>", to: sam@example.com,
             subject: "3 tasks are overdue", date: "Mon 8:02 AM" }
  overdue:
    device: phone
    still: emails/overdue.eml
```

<figure markdown="span">
  ![The reminder email on a phone: a header strip under the status bar with the subject and sender, then a green banner, a list of overdue tasks and an Open my tasks button.](../assets/img/devices/email-phone.webp){ loading=lazy }
  <figcaption>The <code>overdue</code> scene: an <code>.eml</code> still on a phone, with its compact header strip.</figcaption>
</figure>

- `email:` takes `from`, `to`, `subject` and `date`, all optional strings (each may be a
  per-language set); one you leave out is not shown. The date is shown as written.
- A `.eml` still is read with Python's standard `email` package. Its From, To, Subject and
  Date headers fill the header, and the scene's `email:` keys override them. The body is
  the `text/html` part, else the `text/plain` part escaped and wrapped to keep its line
  breaks. `cid:` inline images are resolved from the message's parts. Attachments are not
  shown.
- **Desktop look.** An email scene is drawn in a mail window whatever `style.frame.window`
  is: rounded, no traffic lights or address bar, the subject in the title bar, then a
  header with the sender (name in bold), To and Date, a divider and the body. It uses the
  frame's `background`, `padding`, `theme`, `radius` and `shadow` (with the window defaults,
  padding 48 and `#64748b`, when they are not set). A header line left out is not drawn,
  and the header block shrinks to the lines it has.

    <figure markdown="span">
      ![A desktop mail window with the subject 3 tasks are overdue in the title bar, From, To and Date lines, and the reminder email below, captioned "And on the desktop."](../assets/img/devices/email-desktop.webp){ loading=lazy }
      <figcaption>The <code>reminder</code> scene: the desktop mail window.</figcaption>
    </figure>

- **Touch look.** On `device: phone` or `tablet` the header is a compact 64 px strip
  under the device's status bar: the subject in bold, then sender and date on one line.
  The body renders at the screen less both (390x752 on the default phone). It does not
  scroll; it is a still.
- **Safety and offline rendering.** Email HTML renders with JavaScript off and nothing is
  fetched from the network. The top frame loads the still once, and every other
  navigation, a refresh of the still included, is ignored. `data:` URLs load. For `.html` stills only images, stylesheets and fonts
  inside the still's own folder load; frames, `<object>`/`<embed>` and directory listings
  are blocked. Remote loads are blocked, so a remote image shows broken: inline it
  (a `data:` URL) or, in an `.eml`, use `cid:`. `blur:` still applies whatever the
  email's markup or CSP says, unless an element's own `style` attribute sets `filter`
  with `!important` (as in any HTML still). Each email render has a 15 s limit; a timeout,
  or any other browser error, names the scene, and nothing is cached.
- Not shown: attachments, threads, reply UI and mail-client branding.


## Limits

- No landscape phones and no device variants (iPhone, Pixel, notch styles); the tablet may
  be landscape. The status bar always shows `9:41` and full signal.
- A very long caption beside a phone wraps into a tall box that can run off the canvas;
  keep phone captions short.
- `highlight` keeps a 140 px band clear at the bottom (or top) of a phone's page although
  the phone's caption sits beside it.
- `drag` on a touch device uses mouse events, not touch events.
- Email scenes do not show attachments, threads or reply UI, and have no Gmail or Outlook
  look.
- The address bar follows `start` and `go` steps only: a page a click navigated to is not
  seen, so the URL stays as it was.

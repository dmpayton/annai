# Phones, tablets, email and SMS

One 32-second video that mixes a desktop browser window, a phone, a tablet, two
text-message screens and two emails. Three of the seven scenes are recorded
(the web ones); the SMS and email scenes are drawn at build time from the YAML
and the message files, so nothing is filmed for them.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/devices.mp4"></video>

The scenario extends the same `base.yaml` as the other examples and uses the
`emails/` files in `examples/demo/`:

```
devices.yaml                 the scenario below
emails/overdue.eml           an email for the phone; its logo is inline through cid:
emails/reminder-body.html    the reminder body for the desktop mail window
```

## The scenario

```yaml
# examples/demo/devices.yaml
# annai demo: desktop, phone and tablet scenes in one video (see the Devices guide, docs/guides/devices.md).
# Serve the app first: python -m http.server 8765 -d examples/demo/site
title: Taskboard on every screen
extends: base.yaml                # base_url, accent, blur
viewport: 1280x720                # the desktop viewport; also sizes the canvas, captions and cards
output:
  scale: 2                        # film at 2x so phone and tablet text stays sharp
  size: 1080p                     # build a 1920x1080 canvas
style:
  frame:
    window: browser               # desktop scenes sit in a browser window; touch devices use their own frame
    theme: dark                   # dark browser window, device bodies and mail window
    host: taskboard.app           # shown in the address bars in place of localhost:8765
devices:                          # tune the presets (only viewport, per device)
  tablet:
    viewport: 1180x820            # landscape; the default is 820x1180 portrait (phone default 390x844)

scenes:
  overview:                       # no device: key, so a desktop scene exactly as before
    start: /index.html
    steps:
      - caption: "The Taskboard web app on a laptop."
        hold: 3s
      - highlight: ".api-key"
        caption: "The sync key is blurred in every scene."
        hold: 2.5s

  phone_add:
    device: phone                 # a 390x844 phone screen: the page is 390x772 under its status and address bars
    start: /tasks.html
    setup: ./steps/reset_board.py
    steps:
      - caption: "The same site on a phone."
        hold: 2.5s
      - click: { role: button, name: "Add task" }      # a tap, with a tap dot
      - wait_for: "#task-form"
      - fill: { css: "#title", value: "Water the office plants" }
        caption: "Add a task with a few taps."
      - click: { role: button, name: "Save task" }
        hold: 0.5s
      - highlight: ".card.just-added"                  # scrolls the new card into view and rings it
        hold: 2s

  text_alert:
    device: phone
    sms:                          # an SMS screen drawn from the YAML: no screenshot needed
      name: Taskboard             # the contact in the app bar
      time: "Today 8:02 AM"       # the separator above the first message
      messages:                   # them: on the left, me: on the right; the accent comes from base.yaml
        - them: "3 tasks are overdue: Renew the domain name, Reply to the venue about catering, Submit the expense report"
        - me: "Snooze the domain one to Friday"
        - them: "Done. ‘Renew the domain name’ is now due Fri Dec 19."
        - me: "Mark catering done"
        - them: "Nice! ‘Reply to the venue about catering’ is complete. 1 task still overdue."
        - me: "Who has the expense report?"
        - them: "Sam Rivera. Reply REMIND to nudge them."
        - me: "REMIND"
        - them: "Reminder sent to Sam."
    caption: "A text message tells you when tasks are overdue."
    hold: 3s

  text_alert_ios:
    device: phone
    sms:
      look: ios                   # iMessage-like: avatar header, tails, iOS blue unless accent: is set
      name: Taskboard
      time: "Today 8:02 AM"
      messages:
        - them: "3 tasks are overdue: Renew the domain name, Reply to the venue about catering, Submit the expense report"
        - me: "Snooze the domain one to Friday"
        - them: "Done. ‘Renew the domain name’ is now due Fri Dec 19."
        - me: "Mark catering done"
    caption: "Or an iMessage-style thread, from the same YAML."
    hold: 3s

  tablet_overview:
    device: tablet                # 1180x820 from devices.tablet above
    start: /index.html
    steps:
      - caption: "And on a tablet."
        hold: 3s

  email_phone:
    device: phone
    still: emails/overdue.eml     # an .eml still is an email scene: header from the message, cid: images inline
    email: { date: "Mon 8:02 AM" }  # override one header field (the .eml's own date is a full RFC date)
    caption: "The reminder email, on a phone."
    hold: 3s

  email_desktop:
    still: emails/reminder-body.html   # an email: key makes any still an email scene
    email:                        # header fields; each is optional and overrides an .eml's header
      from: "Taskboard <reminders@taskboard.example>"
      to: "Sam Rivera <sam@example.com>"
      subject: "3 tasks are overdue"
      date: "Mon 8:02 AM"
    caption: "And on the desktop."
    hold: 3s
```

What it shows:

- **A video that changes device.** `overview` has no `device:` key, so it is
  the desktop site in the dark browser window (`style.frame`). `phone_add` and
  `tablet_overview` set `device: phone` and `device: tablet`: each is filmed in
  a touch browser at the device's size and drawn inside a generic device
  frame. See [Devices](../guides/devices.md).
- **Taps instead of a pointer.** On the phone, `click` is a tap with a dot
  that appears where it lands. `highlight` scrolls the new card into view and
  rings it inside the phone's screen.
- **Tuned presets.** `devices.tablet.viewport: 1180x820` makes the tablet
  landscape; the phone keeps its default 390x844.
- **Captions beside the phone.** The phone keeps its size and place, and its
  caption moves to the lower left of the canvas. On the tablet, browser
  window and mail window the frame is fitted clear of the caption band instead.
  See [Captions](../guides/customizing.md#captions).
- **`host: taskboard.app`.** The address bars show it in place of
  `localhost:8765`.
- **Two SMS scenes.** `text_alert` uses the default Android look, with the
  accent from `base.yaml`; `text_alert_ios` sets `look: ios`. Both come from
  the `sms:` key alone. See [SMS scenes](../guides/sms.md).
- **Two email scenes.** `email_phone` shows an `.eml` file on a phone (header
  from the message, `date` overridden); `email_desktop` shows an HTML body in
  a mail window, with the header fields written in `email:`. See
  [Email scenes](../guides/devices.md#email-scenes).
- **`output.scale: 2` and `size: 1080p`.** Filmed at 2x so phone and tablet
  text stays sharp, built at 1920x1080.

## Run it

```sh
python -m http.server 8765 -d examples/demo/site &
annai record examples/demo/devices.yaml       # the three web scenes
annai build  examples/demo/devices.yaml       # out/devices.mp4
kill %1
```

`annai record` lists the SMS and email scenes as `(rendered at build)`. Edit an
`sms:` message and `annai status` shows `rebuild` for that scene, never `stale`.

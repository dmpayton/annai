# Examples

Short videos made with annai, each with the scenario that produced it. All of
them record the small "Taskboard" demo app that ships in the repository
(`examples/demo/site/`), and extend the same base file:

```yaml
# examples/demo/base.yaml
# Settings every demo scenario shares; each says extends: base.yaml.
# Serve the demo app with: python -m http.server 8765 -d examples/demo/site
base_url: http://localhost:8765
style:
  accent: "#0f9d76"
  # frame:
  #   host: taskboard.app  # shown instead of localhost:8765 when a scenario turns the browser frame on
blur: [".api-key"]
```

To run any of them, serve the app and point annai at the scenario, from the
repository root:

```sh
python -m http.server 8765 -d examples/demo/site &   # serve the app
annai record examples/demo/follow.yaml
annai build  examples/demo/follow.yaml
kill %1                                              # stop the server
```

| Example | Shows | Length |
| --- | --- | --- |
| [Task board tour](task-board.md) | every step verb, a setup hook, a run hook, an HTML still, styled cards | 50 s |
| [Styled cards](cards.md) | a styled built-in intro, a still, an `html:` outro; nothing recorded | 9 s |
| [Blurred fields](blur.md) | base and scenario `blur:` lists | 7.5 s |
| [A ring that follows](follow.md) | a highlight that tracks its element through a scroll | 6.4 s |
| [Vertical social cut](vertical.md) | a 9:16 canvas, a portrait viewport, phone-sized captions | 14 s |
| [Vertical phone cut](vertical-phone.md) | a 9:16 canvas with the video inside a phone frame (`device: phone`) | 14.5 s |
| [Logging in with the auth hook](login.md) | an `auth.hook` cookie that opens a gated page already signed in | 8 s |
| [Zoom and pan](zoom.md) | an explicit zoom in, a pan with the cursor, a zoom out | 9.9 s |
| [Phones, tablets, email and SMS](devices.md) | desktop, phone and tablet scenes, two SMS looks, two email scenes, captions beside the phone | 32 s |
| [Music and voice](showcase.md) | a music bed ducked under a spoken voice, a styled frame, spotlight and auto zoom | 50 s |

<div class="grid cards" markdown>

-   **[Task board tour](task-board.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/task-board.mp4"></video>

    The full 50-second demo.

-   **[Styled cards](cards.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/cards.mp4"></video>

    Built-in, styled and HTML cards; nothing recorded.

-   **[Blurred fields](blur.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/blur.mp4"></video>

    Secrets blurred in the page before filming.

-   **[A ring that follows](follow.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/follow.mp4"></video>

    The highlight ring tracks its element through a scroll.

-   **[Vertical social cut](vertical.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/vertical.mp4"></video>

    A 9:16 cut for phones.

-   **[Vertical phone cut](vertical-phone.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/vertical-phone.mp4"></video>

    A 9:16 cut inside a phone frame.

-   **[Logging in with the auth hook](login.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/login.mp4"></video>

    A gated page that opens already signed in.

-   **[Zoom and pan](zoom.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/zoom.mp4"></video>

    Zoom in on a detail, pan with the cursor, zoom out.

-   **[Phones, tablets, email and SMS](devices.md)**

    ---

    <video controls muted playsinline preload="metadata" width="100%" src="../assets/video/devices.mp4"></video>

    Desktop, phone and tablet scenes in one video, with SMS and email screens.

-   **[Music and voice](showcase.md)**

    ---

    <video controls playsinline preload="metadata" width="100%" src="../assets/video/showcase.mp4"></video>

    A narrated tour with a music bed under the voice. Turn the sound on.

</div>

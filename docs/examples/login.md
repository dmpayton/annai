# Logging in with the auth hook

The demo app's account page shows a "Sign in" wall unless a `demo_session`
cookie is set. An `auth.hook` returns that cookie before the scene starts, so
the video opens on the signed-in page with no login steps filmed. The login is
fake: the cookie's value is not checked, only that it is there.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/login.mp4"></video>

```yaml
# examples/demo/login.yaml
# The auth hook signs in before filming, so the gated page opens already signed in.
title: Logging in with the auth hook
extends: base.yaml
viewport: 1280x720
output:
  scale: 2                       # film at 2x so the 1080p canvas stays sharp
  size: 1080p                    # build a 1920x1080 canvas
auth:
  hook: ./steps/login.py         # def cookies(ctx): returns the demo_session cookie

scenes:
  signed_in:
    start: /account.html         # shows a "Sign in" wall without the cookie
    steps:
      - highlight: ".profile"
        caption: "The auth hook set a session cookie, so the page opens signed in."
        hold: 3.5s
      - highlight: { css: ".profile .row", nth: 1 }
        caption: "No login steps are filmed; the hook runs before the first frame."
        hold: 3s
```

The hook, `examples/demo/steps/login.py`:

```python
# examples/demo/steps/login.py
"""Auth hook: sign the demo user in.

The demo app has no real login. account.html shows a "Sign in" wall unless the
demo_session cookie is set, so this hook just returns that cookie. annai calls
cookies(ctx) at the start of every recorded scene, before anything is filmed.
"""


def cookies(ctx):
    return [{"name": "demo_session", "value": "sam-rivera", "url": ctx.base_url}]
```

What it shows:

- **`auth.hook`** names a file with `def cookies(ctx)`. It runs at the start of
  every recorded scene, before `setup`, and is not filmed.
- **`ctx.base_url`** is the cookie's `url`, so it applies to the demo server
  whatever port it runs on.
- Remove the `auth:` block and record again to see the "Sign in" wall instead.

See [Hooks](../guides/hooks.md#the-auth-hook).

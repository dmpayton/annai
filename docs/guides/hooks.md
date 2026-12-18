# Hooks

Hooks are small Python files for what a YAML step cannot say: logging in,
resetting test data, or doing something that depends on what is on the page.
annai loads them by path; there is nothing to install or register.

| Where | The file defines | Runs |
| --- | --- | --- |
| scene `setup:` | `def setup(ctx)` | before the scene is filmed (cut from the video) |
| step `run:` | `def step(page, ctx)` | during recording, as a step |
| `auth.hook` (scenario or base file) | `def cookies(ctx) -> list[dict]` | at the start of every recorded scene, before `setup` (cut from the video) |

Return values of `setup` and `step` are ignored. Hooks only run for recorded
(steps) scenes, never for cards, stills, email or SMS scenes.

## Setup hooks

A `setup` hook prepares a scene: reset data, seed records, open the right
page. It runs in the same browser and page as the filmed part, after the auth
hook and before `start` loads, and everything it does is trimmed off the
video.

<!-- fragment -->
```yaml
scenes:
  add_task:
    start: /tasks.html
    setup: ./steps/reset_board.py
    steps:
      - click: { role: button, name: "Add task" }
```

```python
# steps/reset_board.py
def setup(ctx):
    # localStorage is per origin, so load a page of the site first.
    ctx.page.goto(ctx.url("/tasks.html"), wait_until="load")
    ctx.page.evaluate("() => localStorage.clear()")
```

What carries over into the filmed part: cookies, storage, anything the server
did, the current page (what you see if the scene has no `start`), and the
pointer position. What does not: captions and highlights set during setup are
dropped, and clicks made during setup show no ripple.

Since setup is not filmed, raw Playwright calls (`page.goto`, `page.click`)
are fine there.

## Step hooks

A `run:` step calls `step(page, ctx)` in the middle of a scene. Everything it
does is filmed.

<!-- fragment -->
```yaml
steps:
  - go: /tasks.html
  - run: ./steps/summarize_board.py
```

```python
# steps/summarize_board.py
def step(page, ctx):
    done = page.locator(".col-done .card").count()
    total = done + page.locator(".col-todo .card").count()
    ctx.caption(f"{done} of {total} tasks done.")
    ctx.highlight(".col-done")
    ctx.move(".col-done h2")
    ctx.hold(4)
```

A `hold:` on the `run:` step still applies after the hook returns.

## The auth hook

The scenario, or more usefully a base file, can name a hook that returns
cookies:

```yaml
# base.yaml
base_url: http://localhost:8000
auth:
  hook: ./auth.py
```

```python
# auth.py
import os

def cookies(ctx):
    return [{
        "name": "sessionid",
        "value": os.environ["APP_SESSION"],
        "url": ctx.base_url,
    }]
```

`cookies(ctx)` runs at the start of every recorded scene, before `setup` and
before any page is loaded. If it returns a non-empty list, each item is passed
to Playwright's `context.add_cookies`, so it must be a Playwright cookie dict
with `name`, `value`, and either `url` or both `domain` and `path`. An empty
result adds nothing. Like setup, it is not filmed. With no hook, no cookies are
added.

The path in `auth.hook` resolves against the file that contains it (the base
file's folder for a base file). It runs in every scene's own browser context,
touch scenes included, so the cookies sign the user in on every device.

## The `ctx` object

`ctx` is the same object annai's own verbs use, so a hook can do anything a
step can, and the overlay sees it.

| Member | What it does |
| --- | --- |
| `ctx.page` | The Playwright `Page` being recorded. |
| `ctx.scenario` | The loaded scenario. |
| `ctx.scene` | The scene name. |
| `ctx.base_url` | The scenario's `base_url`. |
| `ctx.lang` | The language being recorded as a tag such as `"es-US"`, or `None` without `languages:`. The environment variable `ANNAI_LANG` holds the same tag while a hook runs. |
| `ctx.device` | `"desktop"`, `"phone"` or `"tablet"`. |
| `ctx.touch` | True on a phone or tablet, where `ctx.click` taps. |
| `ctx.timing` | The scene's resolved [`timing`](customizing.md#timing) block. |
| `ctx.url(path)` | The absolute URL for a path, as `start` and `go` build it. |
| `ctx.go(path)` | Like the `go` verb. |
| `ctx.click(loc)` | Like the `click` verb: glide, pause, ripple, click. |
| `ctx.move(loc)` | Scroll the element into view if needed, glide the cursor to it, and return it (a Playwright locator). |
| `ctx.glide(x, y)` | Glide the cursor to a point in the viewport. |
| `ctx.drag(src, dst, within)` | Like the `drag` verb. `within` is required; pass `None` for none. |
| `ctx.highlight(loc)` | Like the `highlight` verb. `ctx.highlight(None)` ends the ring. |
| `ctx.clear_highlight()` | End the ring, if any. |
| `ctx.scroll(px)` | Like the `scroll` verb: smooth-scroll to `px` from the top. |
| `ctx.caption(text)` | Show a caption; `""` or `None` clears it. |
| `ctx.hold(seconds)` | Pause, keeping the ring on its element. |
| `ctx.mouse` | A stand-in for `page.mouse` that the overlay sees: `move(x, y)` glides, `down()` presses (with a ripple), `up()` releases, `click(x, y)` glides, ripples and clicks. |
| `ctx.resolve(loc)` | Turn a locator into a Playwright locator, without waiting. |

Every `loc` argument (`click`, `move`, `drag`, `highlight`, `resolve`) accepts:

- a CSS string: `ctx.click("#save")`;
- an `annai.models.Locator`: `Locator(role="button", name="Save")`;
- a Playwright locator: `ctx.click(page.get_by_text("Save"))`.

Plain dicts are not accepted.

```python
from annai.models import Locator

def step(page, ctx):
    ctx.click(Locator(role="button", name="Add task"))
    page.fill("#title", "Water the plants")        # filmed, but the cursor does not move
    ctx.click(page.get_by_role("button", name="Save task"))
    ctx.hold(1.5)
```

### Go through `ctx` for anything the overlay should show

The cursor, ripples, captions and ring are drawn at build time from a log that
`ctx` writes as it acts. Raw Playwright calls still work on the page, but the
log does not see them:

- `page.mouse.move(...)` or `page.click(...)`: the page reacts, but the drawn
  cursor does not move and no ripple appears. Use `ctx.mouse`, `ctx.move` or
  `ctx.click`.
- `page.wait_for_timeout(...)`: time passes, but the ring is not re-measured,
  so it stays frozen at its last position. Use `ctx.hold`.

`ctx.click` logs the ripple just before Playwright's real click. If Playwright
has to wait for the element (it is still moving or covered), the ripple can
show slightly before the click lands.

## Loading rules

- A hook file is loaded fresh every time it is used, straight from source: an
  edit always takes effect, and module-level variables do not survive between
  calls.
- A hook may import modules that sit next to it, but **only at the top of the
  file**. The hook's folder is on `sys.path` only while the file is being
  loaded, so an `import` inside `setup()`, `step()` or `cookies()` will not
  find a sibling module.
- If the file is missing, fails to import, or lacks the function, the scene
  fails with a message naming the file. Any exception in a hook fails the
  scene in that phase (`setup: ...`, `auth: ...`, `step 3: ...`), and annai
  saves `.build/<scenario>/clips/<scene>.fail.png`.

## Hooks and status

The contents of `setup`, `run` and auth hook files are part of what annai
fingerprints for a recording, so editing a hook makes the scenes that use it
`stale`. Modules a hook imports are not tracked; re-record by name after
changing one. See [Status and caching](status-and-caching.md).

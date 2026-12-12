"""Record one scene to a webm with Playwright (sync API).

Each scene gets a fresh browser and context with video recording on. The
overlay (annai/overlay/overlay.js) is injected into every document; it draws
the fake cursor, caption bar, highlight ring and the black fade cover.

Limitation: the overlay lives in the normal stacking order (max z-index on
children of <html>). Elements in the browser's top layer -- ``<dialog>`` opened
with ``showModal()`` and ``popover`` elements -- always paint above it, so while
one is open the cursor, caption and fade cover are hidden behind it. There is
no workaround in v1.
"""

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Locator as PwLocator
from playwright.sync_api import Page, sync_playwright

from annai.cache import clip_dir, clip_path, fail_path, fingerprint, sidecar_path, write_sidecar
from annai.hooks import load_hook
from annai.locators import resolve as resolve_locator
from annai.models import Locator, Scenario, Scene
from annai.overlay import overlay_script, render_card

# Read at record time (tests shorten it).
STEP_TIMEOUT_MS = 10_000
NAV_TIMEOUT_MS = 30_000
MOUSE_STEPS = 25
CLICK_PAUSE = 0.4
SCROLL_PAUSE = 1.2
SETTLE = 0.5          # pause after the page appears and before the fade-out
DEFAULT_HOLD = 3.0    # still and card scenes
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_HIGHLIGHT_ATTR = "data-annai-hl"
CAPTION_CLEARANCE = 140  # px at the bottom of the viewport the caption bar may cover
_CENTRE_IF_HIDDEN = """(el, clear) => {
  const r = el.getBoundingClientRect();
  if (r.top >= 0 && r.bottom <= innerHeight - clear) return false;
  el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'smooth'});
  return true;
}"""


class RecordError(Exception):
    """A scene failed. ``step_index`` is 1-based; 0 = before the steps (setup etc.)."""

    def __init__(self, scene: str, step_index: int, cause: BaseException, label: str | None = None):
        self.scene = scene
        self.step_index = step_index
        self.cause = cause
        text = str(cause).strip() or type(cause).__name__
        super().__init__(f"{label or f'step {step_index}'}: {text}")


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


class Ctx:
    """Helpers shared by the step verbs and the ``setup``/``run``/auth hooks."""

    def __init__(self, page: Page, scenario: Scenario, scene: str, started: float):
        self.page = page
        self.scenario = scenario
        self.scene = scene
        self.base_url = scenario.site.base_url
        self.trim_start: float | None = None
        self._started = started
        self._caption = ""
        self._origin: str | None = None
        # While a scene's ``setup`` hook runs nothing is revealed: navigation
        # there is not filmed and does not set ``trim_start``.
        self._in_setup = False

    # -- primitives -------------------------------------------------------
    def resolve(self, locator: Locator | PwLocator | str) -> PwLocator:
        if isinstance(locator, str):
            locator = Locator(css=locator)
        if isinstance(locator, Locator):
            return resolve_locator(self.page, locator)
        return locator

    def url(self, path: Any) -> str:
        path = str(path)
        if _SCHEME.match(path):
            return path
        return self.base_url.rstrip("/") + "/" + path.lstrip("/")

    def hold(self, seconds: float) -> None:
        if seconds and seconds > 0:
            self.page.wait_for_timeout(seconds * 1000)

    def caption(self, text: str | None) -> None:
        self._caption = text or ""
        self.page.evaluate("t => window.annai.caption(t)", self._caption)

    def reveal(self) -> None:
        """Restore the current caption and fade in on the current document.

        The first reveal marks ``trim_start``; build cuts everything before it.
        Does nothing during ``setup``."""
        if self._in_setup:
            return
        if self.trim_start is None:
            self.trim_start = time.monotonic() - self._started
        self._origin = _origin(self.page.url)
        if self._caption:
            self.caption(self._caption)
        self.page.evaluate("() => window.annai.fadeIn()")

    def sync_origin(self) -> None:
        """Re-reveal if the page has moved to another origin since the last reveal.

        The overlay keeps caption and cover state in sessionStorage, which is
        per-origin: a document on a new origin starts black with no caption,
        however it got there (go, a clicked link, a redirect, a hook). Does
        nothing before the first reveal (setup is not filmed)."""
        if self.trim_start is None or self._in_setup:
            return
        self.page.wait_for_load_state("load")
        if _origin(self.page.url) != self._origin:
            self.reveal()

    def go(self, path: Any) -> None:
        self.page.goto(self.url(path), wait_until="load")
        if self._in_setup:
            return
        if self.trim_start is None:
            self.reveal()
            self.hold(SETTLE)
        else:
            self.sync_origin()

    def move(self, locator: Locator | PwLocator | str) -> PwLocator:
        """Animate the (fake) cursor to the element's centre; returns the element."""
        target = self.resolve(locator)
        target.scroll_into_view_if_needed()
        x, y = self._centre(target)
        self.page.mouse.move(x, y, steps=MOUSE_STEPS)
        return target

    def click(self, locator: Locator | PwLocator | str) -> None:
        target = self.move(locator)
        self.hold(CLICK_PAUSE)
        target.click()

    # -- verbs ------------------------------------------------------------
    def _centre(self, target: PwLocator) -> tuple[float, float]:
        box = target.bounding_box()
        if box is None:
            raise RuntimeError("element is not visible (no bounding box)")
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def drag(self, src: Locator, dst: Locator, within: Locator | None) -> None:
        start = self.move(src)
        x0, y0 = self._centre(start)
        x1, y1 = self._centre(self.resolve(dst))
        if within is not None:
            x0 = x1 = self._centre(self.resolve(within))[0]
            self.page.mouse.move(x0, y0, steps=MOUSE_STEPS)
        mouse = self.page.mouse
        mouse.down()
        half = max(MOUSE_STEPS // 2, 1)
        mouse.move((x0 + x1) / 2, (y0 + y1) / 2, steps=half)
        mouse.move(x1, y1, steps=half)
        self.hold(0.2)
        mouse.up()

    def highlight(self, locator: Locator | PwLocator | str | None) -> None:
        """Ring the target; ``None`` clears the ring."""
        if locator is None:
            self.page.evaluate("() => window.annai.clearHighlight()")
            return
        # The overlay highlights by CSS selector; text/role locators have none,
        # so tag the element and point the overlay at the tag.
        target = self.resolve(locator)
        target.wait_for(state="visible")
        # Centre the target unless it is already fully above the caption bar
        # (scroll_into_view_if_needed counts "under the caption" as visible).
        if target.evaluate(_CENTRE_IF_HIDDEN, CAPTION_CLEARANCE):
            self.hold(SCROLL_PAUSE)
        self.page.evaluate(
            "a => document.querySelectorAll(`[${a}]`).forEach(e => e.removeAttribute(a))",
            _HIGHLIGHT_ATTR,
        )
        target.evaluate("(el, a) => el.setAttribute(a, '')", _HIGHLIGHT_ATTR)
        if not self.page.evaluate("s => window.annai.highlight(s)", f"[{_HIGHLIGHT_ATTR}]"):
            raise RuntimeError("highlight target vanished")

    def scroll(self, px: Any) -> None:
        """Smooth-scroll the window to ``px`` from the top."""
        if isinstance(px, bool) or not isinstance(px, (int, float)):
            raise ValueError(f"scroll needs a number of pixels, got {px!r}")
        self.page.evaluate("y => window.scrollTo({top: y, behavior: 'smooth'})", px)
        self.hold(SCROLL_PAUSE)

    def run_step(self, step) -> None:
        verb, arg = step.verb, step.arg
        if step.caption is not None and verb != "caption":
            self.caption(step.caption)
        if verb == "go":
            self.go(arg)
        elif verb == "click":
            self.click(arg)
        elif verb == "hover":
            self.move(arg).hover()
        elif verb in ("fill", "select"):
            target = self.move(arg["locator"])
            if verb == "fill":
                target.fill(str(arg["value"]))
            else:
                target.select_option(str(arg["value"]))
        elif verb == "drag":
            self.drag(arg["from"], arg["to"], arg["within"])
        elif verb == "scroll":
            self.scroll(arg)
        elif verb == "highlight":
            self.highlight(arg)
        elif verb == "caption":
            self.caption(arg)
        elif verb == "hold":
            pass  # arg is applied below as the step's hold
        elif verb == "wait_for":
            self.resolve(arg).wait_for(state="visible")
        elif verb == "screenshot":
            self.page.screenshot(path=str(_screenshot_path(self.scenario, self.scene, arg)))
        elif verb == "run":
            load_hook(arg, "step")(self.page, self)
        else:  # pragma: no cover - models.py rejects unknown verbs
            raise ValueError(f"unknown verb {verb!r}")
        self.sync_origin()
        self.hold(arg if verb == "hold" else step.hold)
        self.sync_origin()  # a navigation may have landed during the hold


def _screenshot_path(sc: Scenario, scene: str, name: Any) -> Path:
    """``clips/<scenario>/<scene>-<name>.png``; a ``.png`` in ``name`` is not doubled."""
    name = re.sub(r"[^\w.-]", "_", str(name))
    if name.lower().endswith(".png"):
        name = name[:-4]
    return clip_dir(sc) / f"{scene}-{name}.png"


def _executable(sc: Scenario) -> str | None:
    if sc.site.browser_executable:
        return str(sc.site.browser_executable)
    return os.environ.get("ANNAI_CHROMIUM") or None


def _data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0]
    if path.suffix.lower() == ".svg":
        mime = "image/svg+xml"
    return f"data:{mime or 'application/octet-stream'};base64,{base64.b64encode(path.read_bytes()).decode()}"


def _still_html(path: Path) -> str:
    return (
        "<!doctype html><html><head><style>html,body{margin:0;height:100%;background:#000}"
        "img{display:block;width:100vw;height:100vh;object-fit:contain}</style></head>"
        f'<body><img src="{_data_uri(path)}" alt=""></body></html>'
    )


def _phase(scene: str, index: int, label: str | None, fn, *args) -> None:
    try:
        fn(*args)
    except RecordError:
        raise
    except Exception as exc:
        raise RecordError(scene, index, exc, label) from exc


def _perform(sc: Scenario, scene: str, ctx: Ctx) -> None:
    page = ctx.page
    if sc.site.auth_hook and scene not in ("_intro", "_outro"):
        def auth():
            cookies = load_hook(sc.site.auth_hook, "cookies")(ctx)
            if cookies:
                page.context.add_cookies(list(cookies))
        _phase(scene, 0, "auth", auth)

    if scene in ("_intro", "_outro"):
        card = sc.intro if scene == "_intro" else sc.outro
        logo = sc.site.style.logo

        def show_card():
            uri = _data_uri(logo) if logo else None
            page.set_content(render_card(card, sc.site.style, sc.viewport, uri))
            ctx.reveal()
            ctx.hold(DEFAULT_HOLD)
        _phase(scene, 0, "card", show_card)
    else:
        s: Scene = sc.scenes[scene]
        if s.setup:
            def setup():
                ctx._in_setup = True
                try:
                    load_hook(s.setup, "setup")(ctx)
                finally:
                    ctx._in_setup = False
                # Nothing set during setup carries into the filmed scene.
                ctx._caption = ""
                _quietly(page.evaluate, "() => window.annai && window.annai.caption('')")
            _phase(scene, 0, "setup", setup)
        if s.still:
            def show_still():
                if s.still.suffix.lower() in (".html", ".htm"):
                    page.goto(s.still.as_uri(), wait_until="load")
                else:
                    page.set_content(_still_html(s.still))
                if s.caption:
                    ctx.caption(s.caption)
                ctx.reveal()
                ctx.hold(s.hold if s.hold is not None else DEFAULT_HOLD)
            _phase(scene, 0, "still", show_still)
        else:
            if s.caption:
                ctx._caption = s.caption  # shown by the first reveal
            if s.start:
                _phase(scene, 0, "start", ctx.go, s.start)
            for index, step in enumerate(s.steps, start=1):
                def one(step=step):
                    if ctx.trim_start is None and step.verb != "go":
                        ctx.reveal()  # no start page: fade in on whatever is showing
                    ctx.run_step(step)
                _phase(scene, index, None, one)
            ctx.hold(s.hold)  # scene-level pause after the last step

    def finish():
        if ctx.trim_start is None:
            ctx.reveal()
        ctx.hold(SETTLE)
        page.evaluate("() => window.annai.fadeOut()")
        ctx.hold(0.2)
    _phase(scene, 0, "finish", finish)


def _probe_duration(path: Path) -> float | None:
    """Real duration of a webm. Playwright's webm often lacks a container
    duration, so fall back to the last video packet's timestamp."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "format=duration:packet=pts_time,duration_time", "-of", "json", str(path)],
            capture_output=True, text=True, check=True,
        ).stdout
        data = json.loads(out)
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None
    try:
        return float(data["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        pass
    ends = []
    for packet in data.get("packets", []):
        try:
            ends.append(float(packet["pts_time"]) + float(packet.get("duration_time") or 0))
        except (KeyError, TypeError, ValueError):
            continue
    return max(ends) if ends else None


_UNVEIL = """() => {
  const c = document.getElementById('annai-cover');
  if (c) { c.style.transition = 'none'; c.style.opacity = '0'; }
}"""


def _quietly(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except Exception:
        pass


def _save_failure(page: Page | None, path: Path) -> None:
    """Screenshot the page as it is, without the black fade cover."""
    if page is None:
        return
    _quietly(page.evaluate, _UNVEIL)
    _quietly(page.screenshot, path=str(path))


def _install(sc: Scenario, target: Path, video: Path, ctx: Ctx, snapshot: str, duration: float) -> None:
    """Swap the new clip in atomically, then write its sidecar.

    The old sidecar goes first, so a crash in between leaves the scene
    ``missing`` rather than pairing the new clip with the old fingerprint."""
    part = target.with_name(f".{target.name}.part")
    try:
        shutil.move(str(video), part)
        sidecar_path(sc, ctx.scene).unlink(missing_ok=True)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    write_sidecar(sc, ctx.scene, trim_start=round(ctx.trim_start or 0.0, 3),
                  duration=round(duration, 3), fingerprint=snapshot)


def _record(sc: Scenario, scene: str, browser, tmp: Path, snapshot: str, phase) -> Path:
    width, height = sc.viewport
    context = page = None
    try:
        context = phase("browser", browser.new_context,
                        viewport={"width": width, "height": height},
                        device_scale_factor=1,
                        record_video_dir=str(tmp),
                        record_video_size={"width": width, "height": height})
        phase("browser", context.set_default_timeout, STEP_TIMEOUT_MS)
        phase("browser", context.set_default_navigation_timeout,
              max(NAV_TIMEOUT_MS, STEP_TIMEOUT_MS))
        phase("browser", context.add_init_script,
              overlay_script(sc.site.style, [*sc.site.blur, *sc.blur]))
        page = phase("browser", context.new_page)
        started = time.monotonic()  # the video starts with the page
        ctx = Ctx(page, sc, scene, started)
        _perform(sc, scene, ctx)
    except RecordError:
        _save_failure(page, fail_path(sc, scene))
        if context is not None:
            _quietly(context.close)  # must not mask the RecordError
        raise
    try:
        context.close()
        wall = time.monotonic() - started
        video = Path(page.video.path())
        duration = _probe_duration(video) or wall
        target = clip_path(sc, scene)
        _install(sc, target, video, ctx, snapshot, duration)
    except Exception as exc:
        raise RecordError(scene, 0, exc, "save") from exc
    return target


def record_scene(sc: Scenario, scene: str) -> Path:
    """Record ``scene`` to ``clip_path``. On failure the previous clip and sidecar
    are untouched, a screenshot goes to ``fail_path`` and RecordError is raised."""
    if scene not in sc.ordered_scene_names():
        raise ValueError(f"unknown scene {scene!r}")
    snapshot = fingerprint(sc, scene)  # what we are about to record
    clip_dir(sc).mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="annai-video-"))

    def phase(label, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            raise RecordError(scene, 0, exc, label) from exc

    try:
        with sync_playwright() as pw:
            browser = phase("browser", pw.chromium.launch,
                            headless=True, executable_path=_executable(sc))
            try:
                target = _record(sc, scene, browser, tmp, snapshot, phase)
            finally:
                _quietly(browser.close)
        fail_path(sc, scene).unlink(missing_ok=True)
        return target
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

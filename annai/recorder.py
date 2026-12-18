"""Record one scene to a clean webm plus a timeline, with Playwright (sync API).

Each scene gets a fresh browser and context with video recording on. Nothing
is drawn into the page: the only init script is the blur ``<style>``
(annai/blur.py). The recorder logs what the build overlays -- pointer samples,
clicks, highlight boxes, step start times, hook captions -- to a TimelineLog,
and the build composites cursor, ring, captions and fades afterwards.
"""

import contextlib
import math
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import Locator as PwLocator
from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from annai.blur import blur_script
from annai.browser import executable
from annai.cache import (
    clip_dir, clip_path, fail_path, migrate, record_fingerprint, recorded, sidecar_path, timeline_path, write_sidecar,
)
from annai.compose import TICK
from annai.devices import (
    context_options, device_viewport, is_touch, page_viewport, scene_device,
)
from annai.hooks import load_hook
from annai.locators import nth_timeout_message
from annai.locators import resolve as resolve_locator
from annai.models import Locator, Scenario, Scene
from annai.settings import DEFAULT_SETTINGS, Timing, effective_settings
from annai.timeline import TimelineLog, save_timeline, shift_timeline

# Read at record time (tests shorten it).
STEP_TIMEOUT_MS = 10_000
NAV_TIMEOUT_MS = 30_000
# The defaults of the scenario's ``timing`` block (annai/settings.py); a Ctx reads its own.
CLICK_PAUSE = DEFAULT_SETTINGS.timing.click_pause
SCROLL_PAUSE = DEFAULT_SETTINGS.timing.scroll_pause
SETTLE = DEFAULT_SETTINGS.timing.settle            # pause after the page appears and before the end
GLIDE_SPEED = DEFAULT_SETTINGS.timing.glide_speed  # px/s
GLIDE_MIN = DEFAULT_SETTINGS.timing.glide_min      # s
GLIDE_MAX = DEFAULT_SETTINGS.timing.glide_max      # s
END_TAIL = 0.4  # s after ``settle`` at the end of every scene: room for the build's fade-out
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
CAPTION_CLEARANCE = 140  # px at the caption's edge of the viewport the caption bar may cover
# ``clear`` is [top_clear, bottom_clear]: the bands a highlighted element must stay out of.
_CENTRE_IF_HIDDEN = """(el, clear) => {
  const r = el.getBoundingClientRect();
  if (r.top >= clear[0] && r.bottom <= innerHeight - clear[1]) return false;
  el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'smooth'});
  return true;
}"""
_BOX = "e => e.isConnected ? (r => [r.x, r.y, r.width, r.height])(e.getBoundingClientRect()) : null"
# The element's corner radius in CSS px: the largest of the four corners (a % resolves against
# the short side, an elliptical "10px 20px" uses its first value), clamped to half the short side.
_RADIUS = """e => {
  const s = getComputedStyle(e), r = e.getBoundingClientRect(), m = Math.min(r.width, r.height);
  let best = 0;
  for (const k of ['borderTopLeftRadius', 'borderTopRightRadius', 'borderBottomRightRadius',
                   'borderBottomLeftRadius']) {
    const v = (s[k] || '').trim().split(/\\s+/)[0];
    const px = v.endsWith('%') ? parseFloat(v) / 100 * m : parseFloat(v);
    if (isFinite(px) && px > best) best = px;
  }
  return Math.min(best, m / 2);
}"""


class RecordError(Exception):
    """A scene failed. ``step_index`` is 1-based; 0 = before the steps (setup etc.)."""

    def __init__(self, scene: str, step_index: int, cause: BaseException, label: str | None = None):
        self.scene = scene
        self.step_index = step_index
        self.cause = cause
        text = str(cause).strip() or type(cause).__name__
        super().__init__(f"{label or f'step {step_index}'}: {text}")


def glide_duration(dist: float, timing: Timing = DEFAULT_SETTINGS.timing) -> float:
    return min(max(dist / timing.glide_speed, timing.glide_min), timing.glide_max)


def _ease(f: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * f)


def _quietly(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except Exception:
        pass


class _VideoOrigin:
    """Where the clip's video starts, in seconds after ``log.begin()``.

    Playwright's webm starts at the first screencast frame, not when the page
    opens, and Chromium only sends a frame when something repaints. A first
    paint made before the screencast is running is lost, so a static start page
    could be missing from the video and every logged time would be off by
    however long the page stayed still. ``wait`` repaints annai's own blank
    lead-in document (not filmed: it is before ``start``) until the first frame
    arrives; a one-frame screencast client reads that frame's timestamp.

    A first frame that arrives only after ``wait`` gives up still sets the
    offset (the client keeps listening until it has one frame). The offset is 0
    only when ``page.screencast`` is unavailable or no frame ever arrives.

    The client is added after the video's own: if frames already arrived,
    Playwright replays its last frame to it. That is the video's first frame only
    if at most one frame arrived before ``screencast.start()`` -- true in
    practice, as it runs right after ``new_page()``, before anything is drawn."""

    def __init__(self, page: Page):
        self._page = page
        self._wall0 = time.time()  # taken right after log.begin()
        self._first: float | None = None
        self._listening = False
        try:
            page.screencast.start(on_frame=self._frame)
            self._listening = True
        except Exception:
            pass

    def wait(self, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        shade = False
        while self._listening and self._first is None and time.monotonic() < deadline:
            shade = not shade  # two near-identical whites: a repaint, nothing to see
            colour = "#fefefe" if shade else "#fff"
            self._page.set_content(f"<html style='background:{colour}'></html>")
            self._page.wait_for_timeout(TICK * 1000)

    def _frame(self, frame) -> None:
        if self._first is None:
            self._first = frame["timestamp"] / 1000 - self._wall0
            self._listening = False
            _quietly(self._page.screencast.stop)

    @property
    def offset(self) -> float:
        return self._first or 0.0


class LoggedMouse:
    """``page.mouse`` for hooks, with every position and press logged.

    ``move`` glides (one ``mouse.move`` per tick); a press logs a click. On a touch device
    the glide logs no pointer samples: a press still logs a click (the tap's dot)."""

    def __init__(self, ctx: "Ctx"):
        self._ctx = ctx

    def move(self, x: float, y: float, **_: Any) -> None:
        self._ctx.glide(x, y)

    def down(self, **kwargs: Any) -> None:
        ctx = self._ctx
        ctx.log.click(*ctx._position())
        ctx.page.mouse.down(**kwargs)

    def up(self, **kwargs: Any) -> None:
        self._ctx.page.mouse.up(**kwargs)

    def click(self, x: float, y: float, **kwargs: Any) -> None:
        ctx = self._ctx
        ctx.glide(x, y)
        ctx.log.click(x, y)
        ctx.page.mouse.click(x, y, **kwargs)


class Ctx:
    """Helpers shared by the step verbs and the ``setup``/``run``/auth hooks.

    ``timing`` is the scene's resolved ``timing`` block; hooks may read it. ``caption_position``
    (top or bottom) picks the band ``highlight`` keeps its target out of. ``device`` is the
    device the scene is filmed on and ``touch`` whether it is a phone or tablet (hooks may
    read both): on touch, pointer actions tap and log a dot, never pointer samples."""

    def __init__(self, page: Page, scenario: Scenario, scene: str, log: TimelineLog,
                 video_origin: _VideoOrigin | None = None,
                 timing: Timing = DEFAULT_SETTINGS.timing, caption_position: str = "bottom",
                 device: str = "desktop"):
        self.page = page
        self.device = device
        self.touch = is_touch(device)
        self.timing = timing
        # the band the caption bar covers: top or bottom CAPTION_CLEARANCE px
        self._clearance = ([CAPTION_CLEARANCE, 0] if caption_position == "top"
                           else [0, CAPTION_CLEARANCE])
        self._video_origin = video_origin
        self.scenario = scenario
        self.scene = scene
        self.lang = scenario.lang  # canonical tag, or None for a plain scenario
        self.base_url = scenario.site.base_url
        self.log = log
        self.mouse = LoggedMouse(self)
        self._pos: tuple[float, float] | None = None
        self._ring = None  # element handle of the open highlight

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

    def _ticks(self, n: int, each=None) -> None:
        """Wait ``n`` ticks on the wall clock; after each, call ``each(i)`` and sample the ring."""
        t0 = time.monotonic()
        for i in range(1, n + 1):
            left = t0 + i * TICK - time.monotonic()
            if left > 0:
                self.page.wait_for_timeout(left * 1000)
            if each is not None:
                each(i)
            self._sample_ring()

    def hold(self, seconds: float | None) -> None:
        if seconds and seconds > 0:
            self._ticks(max(1, math.ceil(seconds / TICK - 1e-9)))

    def caption(self, text: str | None) -> None:
        """A hook-set caption; ``""``/``None`` clears it. Logged as text."""
        self.log.caption(text or "")

    def _position(self) -> tuple[float, float]:
        """The pointer position; the first use puts it at the viewport centre."""
        if self._pos is None:
            size = self.page.viewport_size or {}
            w, h = size.get("width"), size.get("height")
            if not (w and h):  # the scene's page viewport, as its context was opened
                w, h = page_viewport(self.scenario, self.scene)
            self._pos = (w / 2, h / 2)
            self.page.mouse.move(*self._pos)
        return self._pos

    def glide(self, x: float, y: float) -> None:
        """Ease the pointer from where it is to (x, y), one ``mouse.move`` per tick. On touch
        the mouse still moves but no pointer is logged: there is no cursor to draw."""
        x0, y0 = self._position()
        if not self.touch:
            self.log.pointer(x0, y0)  # anchor: the build holds here until the glide starts
        dist = math.hypot(x - x0, y - y0)
        if dist < 0.5:
            return
        n = max(1, math.ceil(glide_duration(dist, self.timing) / TICK - 1e-9))

        def step(i: int) -> None:
            f = _ease(i / n)
            px, py = (x, y) if i == n else (x0 + (x - x0) * f, y0 + (y - y0) * f)
            self.page.mouse.move(px, py)
            self._pos = (px, py)
            if not self.touch:
                self.log.pointer(px, py)
        self._ticks(n, step)

    def go(self, path: Any) -> None:
        self.clear_highlight()  # the ring ends as the page starts to leave
        self.page.goto(self.url(path), wait_until="load")
        if self.log.in_setup or self.log.started:
            return
        self.log.mark_start()
        self.hold(self.timing.settle)

    def move(self, locator: Locator | PwLocator | str) -> PwLocator:
        """Glide the pointer to the element's centre; returns the element. On touch there is
        no pointer to glide: the position just becomes the centre (where a tap lands)."""
        target = self.resolve(locator)
        target.scroll_into_view_if_needed()
        box = self._box(target)
        self.log.focus(box)  # the zoom target, as the glide to it starts
        if self.touch:
            self._pos = _centre_of(box)
        else:
            self.glide(*_centre_of(box))
        return target

    def click(self, locator: Locator | PwLocator | str) -> None:
        """Click the element; on touch, tap it."""
        target = self.move(locator)
        self.hold(self.timing.click_pause)
        self.log.click(*self._position())
        if self.touch:
            target.tap()
        else:
            target.click()

    # -- highlight --------------------------------------------------------
    def _drop_ring(self) -> None:
        if self._ring is not None:
            _quietly(self._ring.dispose)
            self._ring = None

    def _sample_ring(self) -> None:
        if self._ring is None:
            return
        try:
            box = self._ring.evaluate(_BOX)
            if box is not None and (box[2] or box[3]):
                self.log.highlight_sample(tuple(box))
                return
        except Exception:
            pass
        self.log.highlight_end()  # removed, hidden (0x0), navigated away, or unreadable
        self._drop_ring()

    def clear_highlight(self) -> None:
        self.log.highlight_end()
        self._drop_ring()

    def highlight(self, locator: Locator | PwLocator | str | None) -> None:
        """Ring the target; ``None`` clears the ring."""
        if locator is None:
            self.clear_highlight()
            return
        target = self.resolve(locator)
        target.wait_for(state="visible")
        # Centre the target unless it is already fully above the caption bar
        # (scroll_into_view_if_needed counts "under the caption" as visible).
        if target.evaluate(_CENTRE_IF_HIDDEN, self._clearance):
            self.hold(self.timing.scroll_pause)
        handle = target.element_handle()
        box = handle.evaluate(_BOX)
        if box is None:
            _quietly(handle.dispose)
            raise RuntimeError("highlight target vanished")
        self._drop_ring()
        if self.log.in_setup:  # not filmed: nothing to follow
            _quietly(handle.dispose)
            return
        try:
            radius = handle.evaluate(_RADIUS)
        except Exception:
            radius = None
        if isinstance(radius, bool) or not isinstance(radius, (int, float)):
            radius = None
        self._ring = handle
        self.log.highlight_begin(tuple(box), radius)

    # -- verbs ------------------------------------------------------------
    def _box(self, target: PwLocator) -> tuple[float, float, float, float]:
        """The element's bounding box (x, y, w, h in CSS px)."""
        box = target.bounding_box()
        if box is None:
            raise RuntimeError("element is not visible (no bounding box)")
        return box["x"], box["y"], box["width"], box["height"]

    def _centre(self, target: PwLocator) -> tuple[float, float]:
        return _centre_of(self._box(target))

    def drag(self, src: Locator, dst: Locator, within: Locator | None) -> None:
        """Press on ``src``, glide to ``dst`` and release. On touch it is the same mouse drag
        (pages see mouse events), with the press's dot and no pointer samples."""
        start = self.move(src)  # logs the from box
        x0, y0 = self._centre(start)
        end = self._box(self.resolve(dst))
        self.log.focus(end)
        x1, y1 = _centre_of(end)
        if within is not None:
            x0 = x1 = self._centre(self.resolve(within))[0]
            if not self.touch:
                self.glide(x0, y0)
        self.log.click(x0, y0)
        if self.touch:
            self.page.mouse.move(x0, y0)  # the mouse never went to the press point
            self._pos = (x0, y0)
        self.page.mouse.down()
        self.glide(x1, y1)
        self.hold(self.timing.drag_pause)
        self.page.mouse.up()

    def scroll(self, px: Any) -> None:
        """Smooth-scroll the window to ``px`` from the top."""
        if isinstance(px, bool) or not isinstance(px, (int, float)):
            raise ValueError(f"scroll needs a number of pixels, got {px!r}")
        self.page.evaluate("y => window.scrollTo({top: y, behavior: 'smooth'})", px)
        self.hold(self.timing.scroll_pause)

    def run_step(self, step, index: int) -> None:
        try:
            self._run_step(step, index)
        except PlaywrightTimeout as exc:
            found = [v for v in (step.arg.values() if isinstance(step.arg, dict) else [step.arg])
                     if isinstance(v, Locator)]
            try:
                message = nth_timeout_message(self.page, found)
            except Exception:
                message = None  # counting failed: the timeout is the real error
            if message is None:
                raise
            raise RuntimeError(message) from exc

    def _run_step(self, step, index: int) -> None:
        """Run one scenario step. Step captions are not logged: the build reads
        them from the scenario at the step's logged start time."""
        self.log.step(index)
        verb, arg = step.verb, step.arg
        if verb == "go":
            self.go(arg)
        elif verb == "click":
            self.click(arg)
        elif verb == "hover":
            self.move(arg).hover()
        elif verb in ("fill", "select"):
            target = self.move(arg["locator"])
            if self.touch:
                self.log.click(*self._position())  # the tap that focuses the field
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
        elif verb in ("caption", "hold", "zoom"):
            pass  # caption, zoom: drawn by the build; hold: applied below
        elif verb == "wait_for":
            self.resolve(arg).wait_for(state="visible")
        elif verb == "screenshot":
            self.page.screenshot(path=str(_screenshot_path(self.scenario, self.scene, arg)))
        elif verb == "run":
            load_hook(arg, "step")(self.page, self)
        else:  # pragma: no cover - models.py rejects unknown verbs
            raise ValueError(f"unknown verb {verb!r}")
        if verb == "hold":
            self.hold(arg)  # its own pause: no step_hold on top
        else:
            self.hold(step.hold if step.hold is not None else self.timing.step_hold)


def _centre_of(box: tuple[float, float, float, float]) -> tuple[float, float]:
    x, y, w, h = box
    return x + w / 2, y + h / 2


def _screenshot_path(sc: Scenario, scene: str, name: Any) -> Path:
    """``.build/<scenario>/clips/<scene>-<name>.png``; a ``.png`` in ``name`` is not doubled."""
    name = re.sub(r"[^\w.-]", "_", str(name))
    if name.lower().endswith(".png"):
        name = name[:-4]
    return clip_dir(sc) / f"{scene}-{name}.png"


def _phase(scene: str, index: int, label: str | None, fn, *args) -> None:
    try:
        fn(*args)
    except RecordError:
        raise
    except Exception as exc:
        raise RecordError(scene, index, exc, label) from exc


def _perform(sc: Scenario, scene: str, ctx: Ctx) -> None:
    page, log = ctx.page, ctx.log
    if sc.site.auth_hook:
        def auth():
            # Not filmed, like setup: a ctx.go("/login") here must not mark the scene start.
            log.in_setup = True
            try:
                cookies = load_hook(sc.site.auth_hook, "cookies")(ctx)
            finally:
                log.in_setup = False
            if cookies:
                page.context.add_cookies(list(cookies))
        _phase(scene, 0, "auth", auth)

    s: Scene = sc.scenes[scene]
    if s.setup:
        def setup():
            # Not filmed: captions and highlights are dropped, the pointer carries over.
            log.in_setup = True
            try:
                load_hook(s.setup, "setup")(ctx)
            finally:
                log.in_setup = False
        _phase(scene, 0, "setup", setup)
    if s.start:
        _phase(scene, 0, "start", ctx.go, s.start)
    for index, step in enumerate(s.steps, start=1):
        def one(step=step, index=index):
            if not log.started and step.verb != "go":
                log.mark_start()  # no start page: film from whatever is showing
            ctx.run_step(step, index)
        _phase(scene, index, None, one)
    _phase(scene, 0, "hold", ctx.hold, s.hold)  # scene-level pause after the last step

    def finish():
        log.mark_start()  # no-op once started
        tail = ctx.timing.settle + END_TAIL  # the build fades out over the end
        ctx.hold(tail)
        log.mark_end(tail=tail)
    _phase(scene, 0, "finish", finish)


def _save_failure(page: Page | None, path: Path) -> None:
    if page is not None:
        _quietly(page.screenshot, path=str(path))


def _install(sc: Scenario, target: Path, video: Path, ctx: Ctx, snapshot: str) -> None:
    """Swap the new clip in atomically, then write its timeline and sidecar.

    The old sidecar goes first, so a crash in between leaves the scene
    ``missing`` rather than pairing the new clip with the old fingerprint."""
    tl = ctx.log.result()
    if ctx._video_origin is not None:
        tl = shift_timeline(tl, ctx._video_origin.offset)
    part = target.with_name(f".{target.name}.part")
    try:
        shutil.move(str(video), part)
        sidecar_path(sc, ctx.scene).unlink(missing_ok=True)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    save_timeline(tl, timeline_path(sc, ctx.scene))
    write_sidecar(sc, ctx.scene, fingerprint=snapshot)


def _launch_args(scale: int) -> list[str]:
    """Chromium flags for ``output.scale``. Playwright 1.66's screencast (the video) is
    captured at CSS px under an emulated device scale factor, and padded grey up to a larger
    video size; with the browser's own device scale factor forced to match, its frames hold
    device pixels (spike: tests/test_record_browser.py, text.html)."""
    return [f"--force-device-scale-factor={scale}"] if scale != 1 else []


def _record(sc: Scenario, scene: str, browser, tmp: Path, snapshot: str, phase) -> Path:
    device = scene_device(sc, scene)
    # CSS px: the page (a touch scene's screen less its bars); the video is ``scale`` times
    # as large. The screen is the device's.
    viewport = page_viewport(sc, scene)
    settings = effective_settings(sc, scene)  # validated at load
    timing = settings.timing
    scale = settings.output.scale
    context = page = None
    log = TimelineLog(viewport, scale=scale, device=device)
    try:
        context = phase("browser", browser.new_context,
                        **context_options(device, viewport, scale,
                                          device_viewport(sc, scene)),
                        record_video_dir=str(tmp),
                        **({"locale": sc.lang} if sc.lang else {}))
        phase("browser", context.set_default_timeout, STEP_TIMEOUT_MS)
        phase("browser", context.set_default_navigation_timeout,
              max(NAV_TIMEOUT_MS, STEP_TIMEOUT_MS))
        blur = [*sc.site.blur, *sc.blur]
        if blur:
            phase("browser", context.add_init_script, blur_script(blur))
        page = phase("browser", context.new_page)
        log.begin()  # the page is open; its video starts at its first frame
        origin = _VideoOrigin(page)
        phase("browser", origin.wait)
        ctx = Ctx(page, sc, scene, log, origin, timing=timing,
                  caption_position=settings.caption.position, device=device)
        _perform(sc, scene, ctx)
    except RecordError:
        _save_failure(page, fail_path(sc, scene))
        if context is not None:
            _quietly(context.close)  # must not mask the RecordError
        raise
    try:
        context.close()
        video = Path(page.video.path())
        target = clip_path(sc, scene)
        _install(sc, target, video, ctx, snapshot)
    except Exception as exc:
        raise RecordError(scene, 0, exc, "save") from exc
    return target


@contextlib.contextmanager
def _lang_env(lang: str | None):
    """Set ``ANNAI_LANG`` to ``lang`` for the block, then restore it. No-op without a language."""
    if lang is None:
        yield
        return
    before = os.environ.get("ANNAI_LANG")
    os.environ["ANNAI_LANG"] = lang
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("ANNAI_LANG", None)
        else:
            os.environ["ANNAI_LANG"] = before


def record_scene(sc: Scenario, scene: str) -> Path | None:
    """Record ``scene`` to ``clip_path`` with its timeline and sidecar. Cards and stills
    are rendered at build, so they return ``None`` and do nothing. On failure
    the previous clip, timeline and sidecar are untouched, a screenshot goes to ``fail_path`` and RecordError is raised."""
    if scene not in sc.ordered_scene_names():
        raise ValueError(f"unknown scene {scene!r}")
    if not recorded(sc, scene):
        return None
    snapshot = record_fingerprint(sc, scene)  # what we are about to film
    migrate(sc)
    clip_dir(sc).mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="annai-video-"))

    def phase(label, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            raise RecordError(scene, 0, exc, label) from exc

    try:
        with _lang_env(sc.lang), sync_playwright() as pw:
            args = _launch_args(effective_settings(sc, scene).output.scale)
            browser = phase("browser", pw.chromium.launch,
                            headless=True, executable_path=executable(sc.site, sc.path),
                            **({"args": args} if args else {}))
            try:
                target = _record(sc, scene, browser, tmp, snapshot, phase)
            finally:
                _quietly(browser.close)
        fail_path(sc, scene).unlink(missing_ok=True)
        return target
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

"""Record one scene to a clean webm plus a timeline, with Playwright (sync API).

Each scene gets a fresh browser and context with video recording on. Nothing
is drawn into the page: the only init script is the blur ``<style>``
(annai/blur.py). The recorder logs what the build overlays -- pointer samples,
clicks, highlight boxes, step start times, hook captions -- to a TimelineLog,
and the build composites cursor, ring, captions and fades afterwards.
"""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import Locator as PwLocator
from playwright.sync_api import Page, sync_playwright

from annai.blur import blur_script
from annai.browser import executable
from annai.cache import (
    clip_dir, clip_path, fail_path, fingerprint, sidecar_path, timeline_path, write_sidecar,
)
from annai.compose import FADE, TICK
from annai.hooks import load_hook
from annai.locators import resolve as resolve_locator
from annai.models import Locator, Scenario, Scene
from annai.render import data_uri, render_card, still_html
from annai.timeline import TimelineLog, save_timeline, shift_timeline

# Read at record time (tests shorten it).
STEP_TIMEOUT_MS = 10_000
NAV_TIMEOUT_MS = 30_000
CLICK_PAUSE = 0.4
SCROLL_PAUSE = 1.2
SETTLE = 0.5          # pause after the page appears and before the end
DEFAULT_HOLD = 3.0    # still and card scenes
GLIDE_SPEED = 1600    # px/s
GLIDE_MIN = 0.2       # s
GLIDE_MAX = 0.7       # s
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
CAPTION_CLEARANCE = 140  # px at the bottom of the viewport the caption bar may cover
_CENTRE_IF_HIDDEN = """(el, clear) => {
  const r = el.getBoundingClientRect();
  if (r.top >= 0 && r.bottom <= innerHeight - clear) return false;
  el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'smooth'});
  return true;
}"""
_BOX = "e => e.isConnected ? (r => [r.x, r.y, r.width, r.height])(e.getBoundingClientRect()) : null"


class RecordError(Exception):
    """A scene failed. ``step_index`` is 1-based; 0 = before the steps (setup etc.)."""

    def __init__(self, scene: str, step_index: int, cause: BaseException, label: str | None = None):
        self.scene = scene
        self.step_index = step_index
        self.cause = cause
        text = str(cause).strip() or type(cause).__name__
        super().__init__(f"{label or f'step {step_index}'}: {text}")


def glide_duration(dist: float) -> float:
    return min(max(dist / GLIDE_SPEED, GLIDE_MIN), GLIDE_MAX)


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

    ``move`` glides (one ``mouse.move`` per tick); a press logs a click."""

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
    """Helpers shared by the step verbs and the ``setup``/``run``/auth hooks."""

    def __init__(self, page: Page, scenario: Scenario, scene: str, log: TimelineLog,
                 video_origin: _VideoOrigin | None = None):
        self.page = page
        self._video_origin = video_origin
        self.scenario = scenario
        self.scene = scene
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
            w, h = size.get("width") or self.scenario.viewport[0], size.get("height") or self.scenario.viewport[1]
            self._pos = (w / 2, h / 2)
            self.page.mouse.move(*self._pos)
        return self._pos

    def glide(self, x: float, y: float) -> None:
        """Ease the pointer from where it is to (x, y), one ``mouse.move`` per tick."""
        x0, y0 = self._position()
        self.log.pointer(x0, y0)  # anchor: the build holds here until the glide starts
        dist = math.hypot(x - x0, y - y0)
        if dist < 0.5:
            return
        n = max(1, math.ceil(glide_duration(dist) / TICK - 1e-9))

        def step(i: int) -> None:
            f = _ease(i / n)
            px, py = (x, y) if i == n else (x0 + (x - x0) * f, y0 + (y - y0) * f)
            self.page.mouse.move(px, py)
            self._pos = (px, py)
            self.log.pointer(px, py)
        self._ticks(n, step)

    def go(self, path: Any) -> None:
        self.clear_highlight()  # the ring ends as the page starts to leave
        self.page.goto(self.url(path), wait_until="load")
        if self.log.in_setup or self.log.started:
            return
        self.log.mark_start()
        self.hold(SETTLE)

    def move(self, locator: Locator | PwLocator | str) -> PwLocator:
        """Glide the pointer to the element's centre; returns the element."""
        target = self.resolve(locator)
        target.scroll_into_view_if_needed()
        self.glide(*self._centre(target))
        return target

    def click(self, locator: Locator | PwLocator | str) -> None:
        target = self.move(locator)
        self.hold(CLICK_PAUSE)
        self.log.click(*self._position())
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
        if target.evaluate(_CENTRE_IF_HIDDEN, CAPTION_CLEARANCE):
            self.hold(SCROLL_PAUSE)
        handle = target.element_handle()
        box = handle.evaluate(_BOX)
        if box is None:
            _quietly(handle.dispose)
            raise RuntimeError("highlight target vanished")
        self._drop_ring()
        if self.log.in_setup:  # not filmed: nothing to follow
            _quietly(handle.dispose)
            return
        self._ring = handle
        self.log.highlight_begin(tuple(box))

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
            self.glide(x0, y0)
        self.log.click(x0, y0)
        self.page.mouse.down()
        self.glide(x1, y1)
        self.hold(0.2)
        self.page.mouse.up()

    def scroll(self, px: Any) -> None:
        """Smooth-scroll the window to ``px`` from the top."""
        if isinstance(px, bool) or not isinstance(px, (int, float)):
            raise ValueError(f"scroll needs a number of pixels, got {px!r}")
        self.page.evaluate("y => window.scrollTo({top: y, behavior: 'smooth'})", px)
        self.hold(SCROLL_PAUSE)

    def run_step(self, step, index: int) -> None:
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
        elif verb in ("caption", "hold"):
            pass  # caption: drawn by the build; hold: applied below
        elif verb == "wait_for":
            self.resolve(arg).wait_for(state="visible")
        elif verb == "screenshot":
            self.page.screenshot(path=str(_screenshot_path(self.scenario, self.scene, arg)))
        elif verb == "run":
            load_hook(arg, "step")(self.page, self)
        else:  # pragma: no cover - models.py rejects unknown verbs
            raise ValueError(f"unknown verb {verb!r}")
        self.hold(arg if verb == "hold" else step.hold)


def _screenshot_path(sc: Scenario, scene: str, name: Any) -> Path:
    """``clips/<scenario>/<scene>-<name>.png``; a ``.png`` in ``name`` is not doubled."""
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
            uri = data_uri(logo) if logo else None
            page.set_content(render_card(card, sc.site.style, sc.viewport, uri))
            log.mark_start()
            ctx.hold(DEFAULT_HOLD)
        _phase(scene, 0, "card", show_card)
    else:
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
        if s.still:
            def show_still():
                if s.still.suffix.lower() in (".html", ".htm"):
                    page.goto(s.still.as_uri(), wait_until="load")
                else:
                    page.set_content(still_html(s.still))
                log.mark_start()
                ctx.hold(s.hold if s.hold is not None else DEFAULT_HOLD)
            _phase(scene, 0, "still", show_still)
        else:
            if s.start:
                _phase(scene, 0, "start", ctx.go, s.start)
            for index, step in enumerate(s.steps, start=1):
                def one(step=step, index=index):
                    if not log.started and step.verb != "go":
                        log.mark_start()  # no start page: film from whatever is showing
                    ctx.run_step(step, index)
                _phase(scene, index, None, one)
            ctx.hold(s.hold)  # scene-level pause after the last step

    def finish():
        log.mark_start()  # no-op once started
        ctx.hold(SETTLE + FADE)  # the build fades out over the last FADE seconds
        log.mark_end()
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


def _save_failure(page: Page | None, path: Path) -> None:
    if page is not None:
        _quietly(page.screenshot, path=str(path))


def _install(sc: Scenario, target: Path, video: Path, ctx: Ctx, snapshot: str, duration: float) -> None:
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
    # trim_start/duration keep the current builder working until it reads the timeline.
    write_sidecar(sc, ctx.scene, trim_start=tl.start,
                  duration=round(duration, 3), fingerprint=snapshot)


def _record(sc: Scenario, scene: str, browser, tmp: Path, snapshot: str, phase) -> Path:
    width, height = sc.viewport
    context = page = None
    log = TimelineLog(sc.viewport)
    try:
        context = phase("browser", browser.new_context,
                        viewport={"width": width, "height": height},
                        device_scale_factor=1,
                        record_video_dir=str(tmp),
                        record_video_size={"width": width, "height": height})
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
        ctx = Ctx(page, sc, scene, log, origin)
        _perform(sc, scene, ctx)
    except RecordError:
        _save_failure(page, fail_path(sc, scene))
        if context is not None:
            _quietly(context.close)  # must not mask the RecordError
        raise
    try:
        context.close()
        wall = log.now() - origin.offset  # the video starts at its first frame
        video = Path(page.video.path())
        duration = _probe_duration(video) or wall
        target = clip_path(sc, scene)
        _install(sc, target, video, ctx, snapshot, duration)
    except Exception as exc:
        raise RecordError(scene, 0, exc, "save") from exc
    return target


def record_scene(sc: Scenario, scene: str) -> Path:
    """Record ``scene`` to ``clip_path`` with its timeline and sidecar. On failure
    the previous clip, timeline and sidecar are untouched, a screenshot goes to ``fail_path`` and RecordError is raised."""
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
                            headless=True, executable_path=executable(sc.site))
            try:
                target = _record(sc, scene, browser, tmp, snapshot, phase)
            finally:
                _quietly(browser.close)
        fail_path(sc, scene).unlink(missing_ok=True)
        return target
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

import math
import os
from pathlib import Path

import pytest

from annai.compose import TICK
from annai.models import Scenario, Site
from annai.recorder import Ctx, RecordError
from annai.timeline import TimelineLog


def ctx():
    sc = Scenario(name="s", path=Path("/x/s.yaml"), root=Path("/x"),
                  site=Site(base_url="http://h:1/app/"), scenes={})
    return Ctx(None, sc, "a", TimelineLog(sc.viewport))


@pytest.mark.parametrize("value, expected", [
    ("/a", "http://h:1/app/a"),
    ("a/b", "http://h:1/app/a/b"),
    ("https://other/x", "https://other/x"),
    ("file:///tmp/x.html", "file:///tmp/x.html"),
    ("localhost:3000/x", "http://h:1/app/localhost:3000/x"),
])
def test_url(value, expected):
    assert ctx().url(value) == expected


def test_record_error_message():
    err = RecordError("a", 2, RuntimeError("boom"))
    assert str(err) == "step 2: boom" and err.scene == "a" and err.step_index == 2
    assert str(RecordError("a", 0, RuntimeError("x"), "setup")) == "setup: x"


def test_screenshot_name_keeps_single_extension(tmp_path):
    from annai.recorder import _screenshot_path
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes={})
    assert _screenshot_path(sc, "a", "list.png").name == "a-list.png"
    assert _screenshot_path(sc, "a", "list.PNG").name == "a-list.png"
    assert _screenshot_path(sc, "a", "list").name == "a-list.png"
    assert _screenshot_path(sc, "a", "x/y z").name == "a-x_y_z.png"


class _FakeMouse:
    def __init__(self):
        self.moves = []
        self.events = []  # ("move" | "down" | "up" | "click", ...) in order

    def move(self, x, y, **kw):
        self.moves.append((x, y))
        self.events.append(("move", x, y))

    def down(self, **kw):
        self.events.append(("down",))

    def up(self, **kw):
        self.events.append(("up",))

    def click(self, x, y, **kw):
        self.events.append(("click", x, y))


BOX = {"x": 100, "y": 200, "width": 80, "height": 40}
BOX_CENTRE = (140.0, 220.0)


class _FakeElement:
    """What ``page.locator(css).first`` resolves to: every element is ``BOX``."""

    def __init__(self, box=BOX):
        self.box = dict(box)
        self.tapped = self.clicked = self.hovered = False
        self.filled = self.selected = None

    @property
    def first(self):
        return self

    def scroll_into_view_if_needed(self):
        pass

    def bounding_box(self):
        return dict(self.box)

    def tap(self):
        self.tapped = True

    def click(self):
        self.clicked = True

    def hover(self):
        self.hovered = True

    def fill(self, value):
        self.filled = value

    def select_option(self, value):
        self.selected = value


class _FakePage:
    def __init__(self, viewport=(1280, 720)):
        self.url = "about:blank"
        self.viewport_size = {"width": viewport[0], "height": viewport[1]}
        self.mouse = _FakeMouse()
        self.locators = {}

    def locator(self, css):
        return self.locators.setdefault(css, _FakeElement())

    def set_content(self, html):
        pass

    def evaluate(self, *a):
        pass

    def wait_for_timeout(self, ms):
        pass


def test_record_scene_skips_cards_and_stills(tmp_path, monkeypatch):
    from annai import recorder
    from annai.models import Card, Scene
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path, site=Site(base_url="http://h"),
                  intro=Card(card="Hi"), scenes={"p": Scene(still=tmp_path / "x.png")})

    def no_browser():
        raise AssertionError("must not launch a browser")

    monkeypatch.setattr(recorder, "sync_playwright", no_browser)
    assert recorder.record_scene(sc, "_intro") is None
    assert recorder.record_scene(sc, "p") is None
    assert not (tmp_path / ".build").exists()


def _live(tmp_path, lang=None, device="desktop"):
    from annai.devices import DEFAULT_VIEWPORTS
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path, lang=lang,
                  site=Site(base_url="http://h"), scenes={}, viewport=(1280, 720))
    vp = DEFAULT_VIEWPORTS.get(device, sc.viewport)
    log = TimelineLog(vp, device=device)
    log.begin()
    return Ctx(_FakePage(vp), sc, "a", log, device=device)


def fake_locator(c, css):
    """The fake element ``c.click(css)`` etc. resolved to."""
    return c.page.locator(css)


def test_setup_go_does_not_mark_start(tmp_path):
    c = _live(tmp_path)
    c.page.goto = lambda url, **kw: setattr(c.page, "url", url)
    c.log.in_setup = True
    c.go("/x")
    assert not c.log.started
    c.log.in_setup = False
    c.go("/y")
    assert c.log.started


class _FakeHandle:
    def __init__(self, box=(10, 20, 30, 40)):
        self.box = box
        self.calls = 0

    def evaluate(self, script, *a):
        self.calls += 1
        return list(self.box) if self.box is not None else None

    def dispose(self):
        pass


class _FakeLocator:
    def __init__(self, handle):
        self.handle = handle

    def wait_for(self, **kw):
        pass

    def evaluate(self, script, *a):
        return False  # already clear of the caption bar: no scroll

    def element_handle(self):
        return self.handle


def test_hold_samples_open_highlight_once_per_tick(tmp_path):
    c = _live(tmp_path)
    handle = _FakeHandle()
    c.highlight(_FakeLocator(handle))
    begun = handle.calls
    c.hold(10 * TICK)
    tl = c.log.result()
    assert len(tl.highlights) == 1
    assert handle.calls - begun == 10
    assert len(tl.highlights[0].boxes) == 1 + 10


def test_highlight_ends_when_element_is_gone(tmp_path):
    c = _live(tmp_path)
    handle = _FakeHandle()
    c.highlight(_FakeLocator(handle))
    handle.box = None
    c.hold(3 * TICK)
    assert not c.log.highlight_open
    calls = handle.calls
    c.hold(3 * TICK)
    assert handle.calls == calls  # no more sampling once ended


def test_highlight_none_clears(tmp_path):
    c = _live(tmp_path)
    c.highlight(_FakeLocator(_FakeHandle()))
    c.highlight(None)
    assert not c.log.highlight_open


def test_first_glide_starts_at_viewport_centre_and_logs_start(tmp_path):
    c = _live(tmp_path)
    c.glide(640 + 800, 360)  # 800 px: 0.5 s
    cursor = c.log.result().cursor
    assert cursor[0][1:] == (640, 360)
    moves = c.page.mouse.moves
    assert moves[-1] == (1440, 360)
    # one move per tick over ceil(0.5 / TICK) ticks, plus the centre itself
    ticks = math.ceil(0.5 / TICK - 1e-9)
    assert len(moves) == 1 + ticks
    expected = [(640, 360), *moves[1:]]
    assert [s[1:] for s in cursor] == [pytest.approx(p, abs=1e-3) for p in expected]
    # ease-in-out: slow at both ends
    xs = [x for x, _ in moves[1:]]
    steps = [b - a for a, b in zip([640, *xs], xs)]
    assert steps[0] < steps[len(steps) // 2] > steps[-1]


def test_second_glide_starts_where_the_first_ended(tmp_path):
    c = _live(tmp_path)
    c.glide(700, 360)
    n = len(c.log.result().cursor)
    c.glide(700, 400)
    cursor = c.log.result().cursor
    assert cursor[n][1:] == (700, 360)  # anchor sample at the start of the glide
    assert cursor[-1][1:] == (700, 400)


@pytest.mark.parametrize("dist, seconds", [(10, 0.2), (800, 0.5), (5000, 0.7)])
def test_glide_duration_is_clamped(tmp_path, dist, seconds):
    from annai.recorder import glide_duration
    assert glide_duration(dist) == pytest.approx(seconds)


def test_caption_is_logged(tmp_path):
    c = _live(tmp_path)
    c.caption("hi")
    c.caption(None)
    assert [t for _, t in c.log.result().captions] == ["hi", ""]


def test_install_removes_old_sidecar_before_replacing_clip(tmp_path, monkeypatch):
    from annai import recorder
    from annai.cache import clip_path, sidecar_path
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes={})
    target = clip_path(sc, "a")
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old clip")
    sidecar_path(sc, "a").write_text('{"fingerprint": "old"}')
    video = tmp_path / "new.webm"
    video.write_bytes(b"new clip")

    def boom(*a, **k):
        raise OSError("crash between replace and sidecar")
    monkeypatch.setattr(recorder, "write_sidecar", boom)
    with pytest.raises(OSError):
        recorder._install(sc, target, video, Ctx(None, sc, "a", TimelineLog(sc.viewport)), "fp")
    assert not sidecar_path(sc, "a").exists()

    seen = []
    monkeypatch.setattr(recorder.os, "replace",
                        lambda a, b: seen.append(sidecar_path(sc, "a").exists()))
    sidecar_path(sc, "a").write_text('{"fingerprint": "old"}')
    video.write_bytes(b"new clip")
    with pytest.raises(OSError):
        recorder._install(sc, target, video, Ctx(None, sc, "a", TimelineLog(sc.viewport)), "fp")
    assert seen[0] is False  # first replace is the clip; the sidecar was already gone


def test_install_writes_clip_timeline_then_sidecar(tmp_path):
    from annai import recorder
    from annai.cache import clip_path, read_sidecar, timeline_path
    from annai.timeline import load_timeline
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes={})
    times = iter([0.0, 1.25, 2.5, 2.5, 2.5])
    log = TimelineLog(sc.viewport, clock=lambda: next(times))
    log.begin()
    log.mark_start()
    log.mark_end()
    target = clip_path(sc, "a")
    target.parent.mkdir(parents=True)
    video = tmp_path / "new.webm"
    video.write_bytes(b"new clip")
    recorder._install(sc, target, video, Ctx(None, sc, "a", log), "fp")
    assert target.read_bytes() == b"new clip"
    tl = load_timeline(timeline_path(sc, "a"))
    assert (tl.start, tl.end) == (1.25, 2.5)
    side = read_sidecar(sc, "a")
    assert side["format"] == 2 and side["record_fingerprint"] == "fp"
    assert "trim_start" not in side and "duration" not in side


class _FakeScreencast:
    def __init__(self):
        self.on_frame = None
        self.stopped = False

    def start(self, on_frame=None, **kw):
        self.on_frame = on_frame

    def stop(self):
        self.stopped = True


def test_video_origin_reads_first_frame_then_stops(monkeypatch):
    from annai import recorder
    page = _FakePage()
    page.screencast = _FakeScreencast()
    monkeypatch.setattr(recorder.time, "time", lambda: 100.0)
    origin = recorder._VideoOrigin(page)
    assert origin.offset == 0.0  # no frame yet: assume the video starts with the page
    page.screencast.on_frame({"timestamp": 100_250.0})
    assert page.screencast.stopped
    page.screencast.on_frame({"timestamp": 100_900.0})
    assert origin.offset == pytest.approx(0.25)


def test_video_origin_without_screencast_api():
    from annai import recorder
    assert recorder._VideoOrigin(_FakePage()).offset == 0.0


def test_video_origin_wait_repaints_until_first_frame(monkeypatch):
    from annai import recorder
    page = _FakePage()
    page.screencast = _FakeScreencast()
    painted = []

    def set_content(html):
        painted.append(html)
        if len(painted) == 3:
            page.screencast.on_frame({"timestamp": 0.0})
    page.set_content = set_content
    origin = recorder._VideoOrigin(page)
    origin.wait()
    assert len(painted) == 3 and len(set(painted)) == 2  # alternating blank documents
    origin.wait()
    assert len(painted) == 3  # already has its frame


def test_video_origin_late_frame_still_sets_offset(monkeypatch):
    from annai import recorder
    page = _FakePage()
    page.screencast = _FakeScreencast()
    page.set_content = lambda html: None
    monkeypatch.setattr(recorder.time, "time", lambda: 100.0)
    origin = recorder._VideoOrigin(page)
    origin.wait(timeout=0.05)  # gives up: no frame yet
    assert origin.offset == 0.0 and not page.screencast.stopped
    page.screencast.on_frame({"timestamp": 103_000.0})  # arrives later
    assert origin.offset == pytest.approx(3.0) and page.screencast.stopped


def test_zero_size_box_ends_highlight(tmp_path):
    c = _live(tmp_path)
    handle = _FakeHandle()
    c.highlight(_FakeLocator(handle))
    handle.box = (10, 20, 0, 0)  # connected but hidden (display: none)
    c.hold(TICK)
    assert not c.log.highlight_open


def test_go_ends_highlight_before_navigating(tmp_path):
    c = _live(tmp_path)
    c.highlight(_FakeLocator(_FakeHandle()))
    seen = []
    c.page.goto = lambda url, **kw: seen.append(c.log.highlight_open)
    c.go("/next")
    assert seen == [False]


def test_auth_hook_runs_as_setup_so_its_go_is_not_filmed(tmp_path):
    from annai import recorder
    from annai.models import Scene, Step
    hook = tmp_path / "auth.py"
    hook.write_text(
        "def cookies(ctx):\n"
        "    ctx.go('/login')\n"
        "    ctx.caption('hidden')\n"
        "    ctx.page.seen = (ctx.log.in_setup, ctx.log.started)\n"
        "    return []\n")
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h", auth_hook=hook),
                  scenes={"a": Scene(steps=[Step(verb="hold", arg=0.0)])}, viewport=(1280, 720))
    log = TimelineLog(sc.viewport)
    log.begin()
    c = Ctx(_FakePage(), sc, "a", log)
    c.page.goto = lambda url, **kw: setattr(c.page, "url", url)
    recorder._perform(sc, "a", c)
    assert c.page.seen == (True, False)  # the login page is not the scene start
    assert not log.in_setup
    assert log.result().captions == []


def test_error_in_scene_final_hold_is_a_record_error(tmp_path):
    from annai import recorder
    from annai.models import Scene, Step
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"),
                  scenes={"a": Scene(steps=[Step(verb="hold", arg=0.0)], hold=0.7)},
                  viewport=(1280, 720))
    log = TimelineLog(sc.viewport)
    log.begin()
    c = Ctx(_FakePage(), sc, "a", log)

    def hold(seconds):
        if seconds == 0.7:
            raise RuntimeError("page crashed")
    c.hold = hold
    with pytest.raises(RecordError, match=r"^hold: page crashed") as info:
        recorder._perform(sc, "a", c)
    assert info.value.scene == "a" and info.value.step_index == 0


# --- the timing block -----------------------------------------------------------

def _timed(tmp_path, scenes=None, **timing):
    from annai.settings import Timing
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), scenes=scenes or {}, viewport=(1280, 720))
    log = TimelineLog(sc.viewport)
    log.begin()
    c = Ctx(_FakePage(), sc, "a", log, timing=Timing(**timing))
    c.page.goto = lambda url, **kw: setattr(c.page, "url", url)
    waits = []  # (ticks, clicks logged so far)
    real = c._ticks

    def spy(n, each=None):
        waits.append((n, len(c.log.result().clicks)))
        real(n, each)
    c._ticks = spy
    return c, waits


class _Target:
    def scroll_into_view_if_needed(self):
        pass

    def bounding_box(self):
        return {"x": 630, "y": 350, "width": 20, "height": 20}  # centred: no glide

    def click(self):
        pass


def test_glide_duration_reads_timing():
    from annai.recorder import glide_duration
    from annai.settings import Timing
    assert glide_duration(800, Timing(glide_speed=800, glide_min=0.2, glide_max=2)) == 1.0
    assert glide_duration(10, Timing(glide_speed=800, glide_min=0.3, glide_max=2)) == 0.3


def test_module_constants_alias_the_defaults():
    from annai import recorder
    from annai.settings import DEFAULT_SETTINGS
    t = DEFAULT_SETTINGS.timing
    assert (recorder.CLICK_PAUSE, recorder.SCROLL_PAUSE, recorder.SETTLE) == (
        t.click_pause, t.scroll_pause, t.settle)
    assert (recorder.GLIDE_SPEED, recorder.GLIDE_MIN, recorder.GLIDE_MAX) == (
        t.glide_speed, t.glide_min, t.glide_max)
    assert recorder.END_TAIL == 0.4
    assert _live(Path("/x")).timing == t


def test_click_pause_from_timing(tmp_path):
    c, waits = _timed(tmp_path, click_pause=0.8)
    c.click(_Target())
    assert waits == [(20, 0)]  # 0.8 s before the click is logged
    assert len(c.log.result().clicks) == 1


def test_glide_scroll_settle_and_drag_pause_from_timing(tmp_path):
    c, waits = _timed(tmp_path, glide_speed=800, glide_min=0.2, glide_max=2, scroll_pause=0.6,
                      settle=0.2, drag_pause=0.4)
    c.glide(640 + 800, 360)
    c.scroll(100)
    c.go("/x")
    assert [n for n, _ in waits] == [25, 15, 5]
    waits.clear()
    c.drag(_Target(), _Target(), None)
    assert [n for n, _ in waits][-1] == 10


def test_step_hold_applies_to_steps_without_their_own_hold(tmp_path):
    from annai.models import Step
    c, waits = _timed(tmp_path, step_hold=0.5)
    c.run_step(Step(verb="caption", arg="x"), 1)
    assert [n for n, _ in waits] == [13]
    waits.clear()
    c.run_step(Step(verb="caption", arg="x", hold=0.2), 2)
    assert [n for n, _ in waits] == [5]
    waits.clear()
    c.run_step(Step(verb="caption", arg="x", hold=0.0), 3)
    assert waits == []
    c.run_step(Step(verb="hold", arg=0.3), 4)  # the hold verb's own arg is unaffected
    assert [n for n, _ in waits] == [8]


def test_finish_waits_settle_plus_end_tail_and_logs_the_tail(tmp_path):
    from annai import recorder
    from annai.models import Scene, Step
    scenes = {"a": Scene(steps=[Step(verb="hold", arg=0.0)])}
    c, waits = _timed(tmp_path, scenes, settle=1.0)
    recorder._perform(c.scenario, "a", c)
    assert [n for n, _ in waits][-1] == math.ceil((1.0 + recorder.END_TAIL) / TICK - 1e-9)
    assert c.log.result().tail == 1.4


def test_ctx_clearance_band_follows_the_caption_position():
    from annai import recorder
    sc = Scenario(name="s", path=Path("/x/s.yaml"), root=Path("/x"),
                  site=Site(base_url="http://h:1/app/"), scenes={})
    assert Ctx(None, sc, "a", TimelineLog(sc.viewport))._clearance == [0, recorder.CAPTION_CLEARANCE]
    top = Ctx(None, sc, "a", TimelineLog(sc.viewport), caption_position="top")
    assert top._clearance == [recorder.CAPTION_CLEARANCE, 0]


def test_scene_caption_position_override_reaches_the_recorders_ctx(monkeypatch):
    """A scene's ``style.caption.position: top`` is what ``_record`` hands the Ctx."""
    from unittest.mock import MagicMock
    from annai import recorder
    from annai.models import Scene
    seen = []

    class Stop(Exception):
        pass

    def perform(sc, scene, ctx):
        seen.append(ctx._clearance)
        raise Stop

    monkeypatch.setattr(recorder, "_VideoOrigin", MagicMock())
    monkeypatch.setattr(recorder, "_perform", perform)
    sc = Scenario(name="s", path=Path("/x/s.yaml"), root=Path("/x"),
                  site=Site(base_url="http://h:1/app/"),
                  scenes={"a": Scene(steps=[], style={"style.caption": {"position": "top"}}),
                          "b": Scene(steps=[])})
    for scene in ("a", "b"):
        with pytest.raises(Stop):
            recorder._record(sc, scene, MagicMock(), Path("/x"), "fp", lambda label, fn, *a, **k: fn(*a, **k))
    assert seen == [[recorder.CAPTION_CLEARANCE, 0], [0, recorder.CAPTION_CLEARANCE]]


# --- zoom: focus boxes and the zoom verb -------------------------------------------------

class _Boxed(_Target):
    def __init__(self, x, y, w=200, h=40):
        self.box = {"x": x, "y": y, "width": w, "height": h}
        self.calls = 0

    def bounding_box(self):
        self.calls += 1
        return dict(self.box)

    def hover(self):
        pass


def test_move_logs_the_focus_box_before_the_glide(tmp_path):
    c, _ = _timed(tmp_path)
    target = _Boxed(100, 300)
    c.click(target)
    tl = c.log.result()
    assert target.calls == 1  # the same bounding_box() read as the glide's target
    (t, *box), = tl.focus
    assert box == [100, 300, 200, 40]
    glide = [s for s in tl.cursor if (s[1], s[2]) != (640, 360)]
    assert glide and t <= glide[0][0]
    assert t <= tl.clicks[0][0]


def test_hover_fill_and_select_log_focus(tmp_path):
    from annai.models import Step
    c, _ = _timed(tmp_path)
    targets = iter([_Boxed(1, 2), _Boxed(3, 4)])

    class Filled(_Boxed):
        def fill(self, value):
            pass

    c.resolve = lambda loc: next(targets)
    c.run_step(Step(verb="hover", arg="x"), 1)
    c.run_step(Step(verb="click", arg="x"), 2)
    assert [f[1:3] for f in c.log.result().focus] == [(1, 2), (3, 4)]
    c.resolve = lambda loc: Filled(5, 6)
    c.run_step(Step(verb="fill", arg={"locator": "x", "value": "v"}), 3)
    assert [f[1:3] for f in c.log.result().focus][-1] == (5, 6)


def test_drag_logs_the_from_and_to_boxes(tmp_path):
    c, _ = _timed(tmp_path)
    src, dst = _Boxed(10, 20, 50, 30), _Boxed(400, 500, 60, 35)
    c.resolve = lambda loc: loc
    c.drag(src, dst, None)
    assert [tuple(f[1:]) for f in c.log.result().focus] == [(10, 20, 50, 30), (400, 500, 60, 35)]


def test_zoom_verb_logs_its_step_and_holds_and_nothing_else(tmp_path):
    from annai.models import Step
    c, waits = _timed(tmp_path, step_hold=0.2)
    c.run_step(Step(verb="zoom", arg=2.0), 1)
    tl = c.log.result()
    assert [i for i, _ in tl.steps] == [1]
    assert [n for n, _ in waits] == [5]
    assert (tl.cursor, tl.clicks, tl.focus, tl.highlights) == ([], [], [], [])
    assert c.page.mouse.moves == []
    waits.clear()
    c.run_step(Step(verb="click", arg=_Boxed(600, 340), zoom=2.0, hold=0.4), 2)
    assert len(c.log.result().focus) == 1 and [n for n, _ in waits][-1] == 10


def test_focus_not_logged_in_setup(tmp_path):
    c, _ = _timed(tmp_path)
    c.log.in_setup = True
    c.click(_Boxed(100, 300))
    assert c.log.result().focus == []


# --- languages: browser locale, ctx.lang, ANNAI_LANG ---------------------------------------

def recorded_scenario(tmp_path, lang=None, device=None):
    """Scene ``a`` (one hold). With ``device``: viewport 640x360, ``output.scale`` 2, and the
    scene filmed on ``device``."""
    from annai.models import Scene, Step
    if device is None:
        return Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path, lang=lang,
                        site=Site(base_url="http://h"), viewport=(1280, 720),
                        scenes={"a": Scene(steps=[Step(verb="hold", arg=1.0)])})
    return Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path, lang=lang,
                    site=Site(base_url="http://h"), viewport=(640, 360),
                    settings={"output": {"scale": 2}},
                    scenes={"a": Scene(steps=[Step(verb="hold", arg=1.0)], device=device)})


def fake_playwright(monkeypatch):
    from contextlib import contextmanager
    from annai import recorder

    class _Browser:
        def close(self):
            pass

    class _Chromium:
        def launch(self, **kw):
            return _Browser()

    class _Pw:
        chromium = _Chromium()

    @contextmanager
    def sync_playwright():
        yield _Pw()

    monkeypatch.setattr(recorder, "sync_playwright", sync_playwright)
    monkeypatch.setattr(recorder, "executable", lambda site, *a: None)


class _StopBrowser:
    def __init__(self):
        self.kwargs = None

    def new_context(self, **kwargs):
        self.kwargs = kwargs
        raise RuntimeError("stop")


def _phase(label, fn, *a, **kw):
    from annai import recorder
    try:
        return fn(*a, **kw)
    except Exception as exc:
        raise recorder.RecordError("a", 0, exc, label) from exc


@pytest.mark.parametrize("lang, expected", [("es-US", {"locale": "es-US"}), (None, {})])
def test_context_locale_only_with_a_language(tmp_path, lang, expected):
    from annai import recorder
    sc = recorded_scenario(tmp_path, lang=lang)
    browser = _StopBrowser()
    with pytest.raises(recorder.RecordError):
        recorder._record(sc, "a", browser, tmp_path, "fp", _phase)
    assert {k: v for k, v in browser.kwargs.items() if k == "locale"} == expected


def test_ctx_lang(tmp_path):
    assert _live(tmp_path).lang is None
    assert _live(tmp_path, lang="es-US").lang == "es-US"


def test_annai_lang_set_while_recording_and_restored(tmp_path, monkeypatch):
    from annai import recorder
    monkeypatch.setenv("ANNAI_LANG", "before")
    seen = []
    fake_playwright(monkeypatch)
    monkeypatch.setattr(recorder, "_record",
                        lambda sc, *a: seen.append(os.environ["ANNAI_LANG"]) or tmp_path / "x.webm")
    recorder.record_scene(recorded_scenario(tmp_path, lang="es-US"), "a")
    assert seen == ["es-US"] and os.environ["ANNAI_LANG"] == "before"


def test_annai_lang_restored_after_a_failed_recording(tmp_path, monkeypatch):
    from annai import recorder
    monkeypatch.delenv("ANNAI_LANG", raising=False)
    fake_playwright(monkeypatch)

    def boom(*a):
        raise recorder.RecordError("a", 1, RuntimeError("x"))

    monkeypatch.setattr(recorder, "_record", boom)
    with pytest.raises(recorder.RecordError):
        recorder.record_scene(recorded_scenario(tmp_path, lang="es-US"), "a")
    assert "ANNAI_LANG" not in os.environ


def test_no_language_leaves_annai_lang_alone(tmp_path, monkeypatch):
    from annai import recorder
    monkeypatch.setenv("ANNAI_LANG", "mine")
    seen = []
    fake_playwright(monkeypatch)
    monkeypatch.setattr(recorder, "_record",
                        lambda sc, *a: seen.append(os.environ.get("ANNAI_LANG")) or tmp_path / "x.webm")
    recorder.record_scene(recorded_scenario(tmp_path), "a")
    assert seen == ["mine"] and os.environ["ANNAI_LANG"] == "mine"


# --- devices: touch emulation, taps and dots -----------------------------------------------

from annai.devices import PHONE_UA, TABLET_UA  # noqa: E402


@pytest.mark.parametrize("device, size, extra", [
    ("desktop", (640, 360), {}),
    # a web scene's page: the screen less the status and address bars
    ("phone", (390, 772), {"is_mobile": True, "has_touch": True, "user_agent": PHONE_UA,
                           "screen": {"width": 390, "height": 844}}),
    ("tablet", (820, 1112), {"is_mobile": True, "has_touch": True, "user_agent": TABLET_UA,
                             "screen": {"width": 820, "height": 1180}}),
])
def test_context_options_per_device(tmp_path, device, size, extra):
    from annai import recorder
    sc = recorded_scenario(tmp_path, device=device)  # viewport 640x360, output.scale 2
    browser = _StopBrowser()
    with pytest.raises(recorder.RecordError):
        recorder._record(sc, "a", browser, tmp_path, "fp", _phase)
    k = browser.kwargs
    assert k["viewport"] == {"width": size[0], "height": size[1]} and k["device_scale_factor"] == 2
    assert k["record_video_size"] == {"width": size[0] * 2, "height": size[1] * 2}
    assert {key: k[key] for key in ("is_mobile", "has_touch", "user_agent", "screen")
            if key in k} == extra
    assert k["record_video_dir"] == str(tmp_path) and "locale" not in k


def test_desktop_context_options_are_exactly_todays():
    from annai.devices import context_options
    assert context_options("desktop", (1280, 720), 1) == {
        "viewport": {"width": 1280, "height": 720}, "device_scale_factor": 1,
        "record_video_size": {"width": 1280, "height": 720}}


def test_user_agents():
    assert "Mobile" in PHONE_UA and "Mobile" not in TABLET_UA
    assert "Android" in PHONE_UA and "Android" in TABLET_UA


@pytest.mark.parametrize("device, touch", [("desktop", False), ("phone", True), ("tablet", True)])
def test_ctx_device_and_touch(tmp_path, device, touch):
    c = _live(tmp_path, device=device)
    assert (c.device, c.touch) == (device, touch)


def test_ctx_defaults_to_desktop(tmp_path):
    c = ctx()
    assert (c.device, c.touch) == ("desktop", False)


def test_touch_click_taps_with_a_dot_and_no_pointer(tmp_path):
    c = _live(tmp_path, device="phone")
    c.click("#b")
    tl = c.log.result()
    assert c.touch and fake_locator(c, "#b").tapped and not fake_locator(c, "#b").clicked
    assert tl.cursor == [] and [tuple(k[1:]) for k in tl.clicks] == [BOX_CENTRE]
    assert len(tl.focus) == 1 and tuple(tl.focus[0][1:]) == (100, 200, 80, 40)
    assert c.page.mouse.events == []  # a tap moves no mouse
    assert c._position() == BOX_CENTRE


def test_touch_click_waits_click_pause_before_the_dot(tmp_path):
    from annai.settings import Timing
    c = _live(tmp_path, device="phone")
    c.timing = Timing(click_pause=0.8)
    waits = []
    real = c._ticks
    c._ticks = lambda n, each=None: (waits.append((n, len(c.log.result().clicks))), real(n, each))
    c.click("#b")
    assert waits == [(20, 0)]


def test_desktop_click_still_glides_and_clicks(tmp_path):
    c = _live(tmp_path)
    c.click("#b")
    tl = c.log.result()
    assert fake_locator(c, "#b").clicked and not fake_locator(c, "#b").tapped
    assert tl.cursor and tl.cursor[-1][1:] == BOX_CENTRE and c.page.mouse.moves


def test_touch_fill_shows_a_dot_on_the_field_and_hover_shows_none(tmp_path):
    from annai.models import Step
    c = _live(tmp_path, device="phone")
    c.run_step(Step(verb="fill", arg={"locator": "#f", "value": "hi"}), 1)
    tl = c.log.result()
    assert fake_locator(c, "#f").filled == "hi"
    assert [tuple(k[1:]) for k in tl.clicks] == [BOX_CENTRE] and tl.cursor == []
    c.run_step(Step(verb="select", arg={"locator": "#s", "value": "b"}), 2)
    assert fake_locator(c, "#s").selected == "b" and len(c.log.result().clicks) == 2
    c.run_step(Step(verb="hover", arg="#h"), 3)
    tl = c.log.result()
    assert fake_locator(c, "#h").hovered and len(tl.clicks) == 2 and tl.cursor == []
    assert len(tl.focus) == 3 and c.page.mouse.events == []


def test_desktop_fill_logs_no_click(tmp_path):
    from annai.models import Step
    c = _live(tmp_path)
    c.run_step(Step(verb="fill", arg={"locator": "#f", "value": "hi"}), 1)
    assert c.log.result().clicks == [] and fake_locator(c, "#f").filled == "hi"


def test_touch_drag_presses_moves_and_releases_with_one_dot(tmp_path):
    c = _live(tmp_path, device="phone")
    c.page.locators["#to"] = _FakeElement({"x": 100, "y": 600, "width": 80, "height": 40})
    c.drag("#from", "#to", None)
    tl = c.log.result()
    events = c.page.mouse.events
    assert events[0] == ("move", *BOX_CENTRE) and events[1] == ("down",) and events[-1] == ("up",)
    assert all(e[0] == "move" for e in events[2:-1]) and events[-2] == ("move", 140.0, 620.0)
    assert len(events) > 4  # the drag moves the mouse each tick
    assert [tuple(k[1:]) for k in tl.clicks] == [BOX_CENTRE] and tl.cursor == []
    assert [tuple(f[1:3]) for f in tl.focus] == [(100, 200), (100, 600)]


def test_touch_drag_within_keeps_the_column(tmp_path):
    c = _live(tmp_path, device="phone")
    c.page.locators["#to"] = _FakeElement({"x": 100, "y": 600, "width": 80, "height": 40})
    c.page.locators["#col"] = _FakeElement({"x": 0, "y": 0, "width": 300, "height": 800})
    c.drag("#from", "#to", "#col")
    tl = c.log.result()
    moves = [e for e in c.page.mouse.events if e[0] == "move"]
    assert moves[0] == ("move", 150.0, 220.0) and moves[-1] == ("move", 150.0, 620.0)
    assert [tuple(k[1:]) for k in tl.clicks] == [(150.0, 220.0)] and tl.cursor == []


def test_logged_mouse_on_touch_logs_a_dot_not_a_pointer(tmp_path):
    c = _live(tmp_path, device="tablet")
    c.mouse.move(300, 400)
    c.mouse.down()
    c.mouse.up()
    c.mouse.click(50, 60)
    tl = c.log.result()
    assert tl.cursor == []
    assert [tuple(k[1:]) for k in tl.clicks] == [(300, 400), (50, 60)]
    kinds = [e[0] for e in c.page.mouse.events]
    assert "down" in kinds and "up" in kinds and kinds[-1] == "click"
    assert ("move", 300, 400) in c.page.mouse.events


def test_touch_glide_moves_the_mouse_but_logs_no_pointer(tmp_path):
    c = _live(tmp_path, device="phone")
    c.glide(300, 700)
    assert c.log.result().cursor == [] and c.page.mouse.moves[-1] == (300, 700)


def test_auth_hook_runs_against_the_touch_context(tmp_path, monkeypatch):
    """Cookies go to the touch scene's own context; the hook sees ctx.device and ctx.touch."""
    from unittest.mock import MagicMock
    from annai import recorder
    from annai.models import Scene, Step
    hook = tmp_path / "auth.py"
    hook.write_text(
        "def cookies(ctx):\n"
        "    ctx.page.seen = (ctx.device, ctx.touch, ctx.page.viewport_size)\n"
        "    return [{'name': 'sid', 'value': '1', 'url': 'http://h'}]\n")
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h", auth_hook=hook), viewport=(1280, 720),
                  scenes={"a": Scene(steps=[Step(verb="hold", arg=0.0)], device="phone")})

    class Context:
        def __init__(self, **kwargs):
            self.kwargs, self.cookies = kwargs, []
            self.page = _FakePage((kwargs["viewport"]["width"], kwargs["viewport"]["height"]))
            self.page.context = self

        def set_default_timeout(self, ms):
            pass

        set_default_navigation_timeout = set_default_timeout

        def new_page(self):
            return self.page

        def add_cookies(self, cookies):
            self.cookies += cookies

        def close(self):
            pass

    class Browser:
        def new_context(self, **kwargs):
            self.context = Context(**kwargs)
            return self.context

    installed = []
    monkeypatch.setattr(recorder, "_VideoOrigin", MagicMock())
    monkeypatch.setattr(recorder, "_install", lambda sc, target, video, c, fp: installed.append(c))
    browser = Browser()
    browser_page_video = MagicMock()
    browser_page_video.path.return_value = str(tmp_path / "v.webm")
    monkeypatch.setattr(_FakePage, "video", browser_page_video, raising=False)
    recorder._record(sc, "a", browser, tmp_path, "fp", _phase)
    context = browser.context
    assert context.kwargs["has_touch"] and context.kwargs["user_agent"] == PHONE_UA
    assert context.page.seen == ("phone", True, {"width": 390, "height": 772})
    assert context.cookies == [{"name": "sid", "value": "1", "url": "http://h"}]
    (c,), = [installed]
    assert (c.device, c.touch) == ("phone", True)
    tl = c.log.result()
    assert (tl.device, tl.viewport) == ("phone", (390, 772))


def test_first_pointer_position_falls_back_to_the_device_viewport(tmp_path):
    """Without a page viewport size the pointer starts at the centre of the scene's page
    viewport (the device screen less its bars), not the scenario's desktop one."""
    from annai.models import Scene, Step
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path,
                  site=Site(base_url="http://h"), viewport=(1280, 720),
                  scenes={"a": Scene(steps=[Step(verb="hold", arg=0.0)], device="phone")})
    page = _FakePage()
    page.viewport_size = None
    log = TimelineLog((390, 844), device="phone")
    log.begin()
    c = Ctx(page, sc, "a", log, device="phone")
    assert c._position() == (195, 386)

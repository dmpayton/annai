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

    def move(self, x, y, **kw):
        self.moves.append((x, y))

    def down(self, **kw):
        pass

    def up(self, **kw):
        pass


class _FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.viewport_size = {"width": 1280, "height": 720}
        self.mouse = _FakeMouse()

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
    assert not (tmp_path / "clips").exists()


def _live(tmp_path, lang=None):
    sc = Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path, lang=lang,
                  site=Site(base_url="http://h"), scenes={}, viewport=(1280, 720))
    log = TimelineLog(sc.viewport)
    log.begin()
    return Ctx(_FakePage(), sc, "a", log)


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

def recorded_scenario(tmp_path, lang=None):
    from annai.models import Scene, Step
    return Scenario(name="s", path=tmp_path / "s.yaml", root=tmp_path, lang=lang,
                    site=Site(base_url="http://h"), viewport=(1280, 720),
                    scenes={"a": Scene(steps=[Step(verb="hold", arg=1.0)])})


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
    monkeypatch.setattr(recorder, "executable", lambda site: None)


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

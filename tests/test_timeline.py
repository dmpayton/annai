import json
from itertools import chain, repeat

import pytest

from annai.timeline import (
    TIMELINE_VERSION, Timeline, TimelineLog, load_timeline, save_timeline, shift_timeline, timeline_tail,
)


def make(*times):
    it = chain(times, repeat(times[-1]))
    return TimelineLog((1280, 720), clock=lambda: next(it))


def test_step_and_rounding():
    log = make(10.0, 10.5, 10.12345)
    log.begin()
    log.step(1)
    log.pointer(1.0, 2.0)
    tl = log.result()
    assert tl.steps == [(1, 0.5)]
    assert tl.cursor == [(0.123, 1.0, 2.0)]
    assert tl.viewport == (1280, 720)


def test_setup_drops_caption_and_highlight_keeps_pointer_click():
    log = make(0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0)
    log.begin()
    log.in_setup = True
    log.caption("hidden")
    log.highlight_begin((1, 2, 3, 4))
    assert not log.highlight_open
    log.pointer(5, 6)
    log.click(5, 6)
    log.in_setup = False
    log.caption("shown")
    tl = log.result()
    assert tl.captions == [(3.0, "shown")]
    assert len(tl.cursor) == 1 and len(tl.clicks) == 1
    assert tl.highlights == []


def test_highlight_begin_twice_closes_first():
    log = make(0.0, 1.0, 2.0, 3.0, 4.0, 5.0)
    log.begin()
    log.highlight_begin((1, 1, 1, 1))  # t=1
    log.highlight_sample((2, 2, 2, 2))  # t=2
    log.highlight_begin((3, 3, 3, 3))  # t=3
    assert log.highlight_open
    log.highlight_end()  # t=4
    assert not log.highlight_open
    tl = log.result()
    assert len(tl.highlights) == 2
    assert tl.highlights[0].until == 3.0
    assert tl.highlights[0].boxes == [(1.0, 1, 1, 1, 1), (2.0, 2, 2, 2, 2)]
    assert tl.highlights[1].until == 4.0


def test_mark_end_closes_open_ring():
    log = make(0.0, 1.0, 9.0, 9.5)
    log.begin()
    log.highlight_begin((1, 2, 3, 4))
    log.mark_end()
    tl = log.result()
    assert tl.end == 9.0
    assert tl.highlights[0].until == 9.0
    assert not log.highlight_open


def test_mark_start_idempotent():
    log = make(0.0, 1.0, 2.0, 3.0)
    log.begin()
    assert not log.started
    log.mark_start()
    log.mark_start()
    assert log.started
    assert log.result().start == 1.0


def test_start_defaults_zero():
    log = make(0.0, 1.0)
    log.begin()
    assert log.result().start == 0.0


def test_roundtrip(tmp_path):
    tl = Timeline(
        viewport=(1280, 720), start=0.5, end=3.0, steps=[(1, 0.5)],
        captions=[(1.0, "hi")], cursor=[(1.0, 2.0, 3.0)], clicks=[(1.5, 2.0, 3.0)],
        highlights=[{"boxes": [(1.0, 1, 2, 3, 4)], "until": 2.0}],
    )
    p = tmp_path / "s.timeline.json"
    save_timeline(tl, p)
    assert not (tmp_path / ".s.timeline.json.part").exists()
    assert load_timeline(p) == tl


def test_load_invalid(tmp_path):
    assert load_timeline(tmp_path / "nope.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("garbage")
    assert load_timeline(bad) is None
    tl = Timeline(viewport=(1, 1), start=0, end=1, steps=[], captions=[], cursor=[], clicks=[], highlights=[])
    v2 = tmp_path / "v2.json"
    data = tl.model_dump(mode="json")
    data["version"] = 2
    v2.write_text(json.dumps(data))
    assert load_timeline(v2) is None


def test_highlight_sample_noop_without_open_ring():
    log = make(0.0, 1.0, 2.0)
    log.begin()
    log.highlight_sample((1, 2, 3, 4))
    assert log.result().highlights == []


def test_rounding_clicks_and_boxes():
    log = make(0.0, 1.00049, 2.00051, 3.0)
    log.begin()
    log.click(1.23456, 2.34567)
    log.highlight_begin((1.11111, 2.22222, 3.33333, 4.44444))
    tl = log.result()
    assert tl.clicks == [(1.0, 1.235, 2.346)]
    assert tl.highlights[0].boxes == [(2.001, 1.111, 2.222, 3.333, 4.444)]


def test_frozen_after_mark_end():
    log = make(0.0, 1.0, 2.0, 3.0, 4.0)
    log.begin()
    log.highlight_begin((1, 1, 1, 1))
    log.mark_end()
    log.step(1)
    log.caption("x")
    log.pointer(1, 1)
    log.click(1, 1)
    log.highlight_begin((2, 2, 2, 2))
    log.highlight_sample((3, 3, 3, 3))
    log.mark_end()
    tl = log.result()
    assert tl.end == 2.0
    assert tl.steps == tl.captions == tl.cursor == tl.clicks == []
    assert len(tl.highlights) == 1 and tl.highlights[0].until == 2.0


def test_non_finite_rejected():
    import pytest

    log = make(0.0, 1.0)
    log.begin()
    with pytest.raises(ValueError):
        log.pointer(float("nan"), 1)
    with pytest.raises(ValueError):
        log.click(1, float("inf"))
    with pytest.raises(ValueError):
        log.highlight_begin((1, 2, float("inf"), 4))
    log.highlight_begin((1, 2, 3, 4))
    with pytest.raises(ValueError):
        log.highlight_sample((1, float("nan"), 3, 4))


def test_save_creates_parent_compact_and_cleans_part(tmp_path, monkeypatch):
    import os

    tl = Timeline(viewport=(1, 1), start=0, end=1, steps=[], captions=[], cursor=[], clicks=[], highlights=[])
    p = tmp_path / "a" / "b" / "s.timeline.json"
    save_timeline(tl, p)
    assert "\n" not in p.read_text()
    def boom(*a):
        raise OSError("x")
    monkeypatch.setattr(os, "replace", boom)
    import pytest

    with pytest.raises(OSError):
        save_timeline(tl, p)
    assert not (p.parent / ".s.timeline.json.part").exists()


def test_shift_timeline_moves_every_time():
    from annai.timeline import Highlight, shift_timeline
    tl = Timeline(viewport=(640, 360), start=1.0, end=5.0, steps=[(1, 1.2)],
                  captions=[(2.0, "a")], cursor=[(0.5, 1, 2), (1.5, 3, 4)],
                  clicks=[(3.0, 5, 6)],
                  highlights=[Highlight(boxes=[(2.5, 1, 2, 3, 4)], until=4.0)])
    out = shift_timeline(tl, 0.3)
    assert (out.start, out.end) == (0.7, 4.7)
    assert out.steps == [(1, 0.9)] and out.captions == [(1.7, "a")]
    assert out.cursor == [(0.2, 1, 2), (1.2, 3, 4)] and out.clicks == [(2.7, 5, 6)]
    assert out.highlights[0].boxes == [(2.2, 1, 2, 3, 4)] and out.highlights[0].until == 3.7
    assert shift_timeline(tl, 0.0) == tl


def test_shift_timeline_keeps_start_in_the_clip():
    from annai.timeline import shift_timeline
    tl = Timeline(viewport=(640, 360), start=0.1, end=2.0, steps=[], captions=[],
                  cursor=[(0.05, 1, 2)], clicks=[], highlights=[])
    out = shift_timeline(tl, 0.4)
    assert out.start == 0.0 and out.end == 1.6
    assert out.cursor == [(-0.35, 1, 2)]  # before the clip: the build holds it at the cut


# --- the recorded tail --------------------------------------------------------

def test_mark_end_stores_the_tail():
    log = make(0.0, 1.0, 2.0)
    log.begin()
    log.mark_end(tail=1.2)
    tl = log.result()
    assert tl.tail == 1.2 and timeline_tail(tl) == 1.2
    assert shift_timeline(tl, 0.5).tail == 1.2  # a duration, not a time
    assert TIMELINE_VERSION == 1


def test_mark_end_without_tail_and_old_files(tmp_path):
    log = make(0.0, 1.0)
    log.begin()
    log.mark_end()
    assert log.result().tail is None
    old = {"version": 1, "viewport": [64, 48], "start": 0.0, "end": 1.0, "steps": [],
           "captions": [], "cursor": [], "clicks": [], "highlights": []}
    path = tmp_path / "old.json"
    path.write_text(json.dumps(old))
    tl = load_timeline(path)
    assert tl is not None and tl.tail is None
    assert timeline_tail(tl) == 0.9  # the only tail annai recorded before


def test_mark_end_with_non_finite_tail_leaves_the_log_unfrozen():
    log = make(0.0, 1.0)
    log.begin()
    with pytest.raises(ValueError):
        log.mark_end(tail=float("nan"))
    log.mark_end(tail=0.4)  # still open: this one takes effect
    assert log.result().tail == 0.4


# --- scale (output.scale) ----------------------------------------------------

def test_timeline_without_scale_loads_as_one(tmp_path):
    raw = {"version": TIMELINE_VERSION, "viewport": [64, 48], "start": 0.0, "end": 1.0, "steps": [],
           "captions": [], "cursor": [], "clicks": [], "highlights": []}
    path = tmp_path / "t.json"
    path.write_text(json.dumps(raw))
    assert load_timeline(path).scale == 1


def test_timeline_log_writes_its_scale(tmp_path):
    log = TimelineLog((640, 360), clock=lambda: 0.0, scale=2)
    log.begin()
    log.pointer(10.0, 20.0)
    tl = log.result()
    assert tl.scale == 2 and tl.viewport == (640, 360)
    assert tl.cursor == [(0.0, 10.0, 20.0)]  # logged in CSS px
    save_timeline(tl, tmp_path / "t.json")
    assert load_timeline(tmp_path / "t.json").scale == 2
    assert TimelineLog((640, 360), clock=lambda: 0.0).result().scale == 1


# --- focus boxes (zoom targets) ------------------------------------------------

def test_focus_logged_rounded_and_ignored_in_setup_and_when_frozen():
    log = make(0.0, 1.0, 2.0, 3.0, 4.0)
    log.begin()
    log.focus((10.12345, 20.0, 200.0, 40.0))
    log.in_setup = True
    log.focus((1.0, 1.0, 1.0, 1.0))
    log.in_setup = False
    log.mark_end()
    log.focus((2.0, 2.0, 2.0, 2.0))
    assert log.result().focus == [(1.0, 10.123, 20.0, 200.0, 40.0)]
    with pytest.raises(ValueError):
        make(0.0).focus((float("nan"), 0.0, 1.0, 1.0))


def test_focus_roundtrips_and_old_files_load_empty(tmp_path):
    tl = Timeline(viewport=(1280, 720), start=0.5, end=3.0, steps=[(1, 0.5)], captions=[],
                  cursor=[], clicks=[], highlights=[], focus=[(0.7, 1.0, 2.0, 3.0, 4.0)])
    save_timeline(tl, tmp_path / "t.json")
    assert load_timeline(tmp_path / "t.json") == tl
    old = {"version": 1, "viewport": [64, 48], "start": 0.0, "end": 1.0, "steps": [],
           "captions": [], "cursor": [], "clicks": [], "highlights": []}
    (tmp_path / "old.json").write_text(json.dumps(old))
    assert load_timeline(tmp_path / "old.json").focus == []
    assert TIMELINE_VERSION == 1


def test_focus_shifts_and_scales():
    from annai.compose import scaled
    tl = Timeline(viewport=(640, 360), start=1.0, end=5.0, steps=[], captions=[], cursor=[],
                  clicks=[], highlights=[], focus=[(2.0, 10.0, 20.0, 200.0, 40.0)])
    assert shift_timeline(tl, 0.5).focus == [(1.5, 10.0, 20.0, 200.0, 40.0)]
    doubled = scaled(tl.model_copy(update={"scale": 2}))
    assert doubled.focus == [(2.0, 20.0, 40.0, 400.0, 80.0)]
    assert scaled(tl).focus == tl.focus


# --- devices: the device a clip was filmed on ---------------------------------------------

def make_tl(**over):
    return Timeline(**{"viewport": (390, 844), "start": 0.0, "end": 1.0, "steps": [],
                       "captions": [], "cursor": [], "clicks": [], "highlights": [], **over})


def test_device_saved_only_when_not_desktop(tmp_path):
    desk, phone = make_tl(), make_tl().model_copy(update={"device": "phone"})
    save_timeline(desk, tmp_path / "d.json")
    save_timeline(phone, tmp_path / "p.json")
    assert "device" not in json.loads((tmp_path / "d.json").read_text())
    assert json.loads((tmp_path / "p.json").read_text())["device"] == "phone"
    assert load_timeline(tmp_path / "p.json").device == "phone"
    assert load_timeline(tmp_path / "d.json").device == "desktop"


def test_desktop_timeline_file_is_byte_identical_to_the_old_dump(tmp_path):
    tl = make_tl(cursor=[(0.1, 2.0, 3.0)], tail=0.9, scale=2)
    save_timeline(tl, tmp_path / "d.json")
    old = tl.model_dump_json(exclude={"device"})
    assert (tmp_path / "d.json").read_text() == old and '"device"' not in old


def test_timeline_log_device():
    assert TimelineLog((1280, 720)).result().device == "desktop"
    log = TimelineLog((390, 844), scale=2, device="tablet")
    tl = log.result()
    assert (tl.device, tl.viewport, tl.scale) == ("tablet", (390, 844), 2)


def test_shift_keeps_the_device():
    tl = make_tl(device="phone", start=1.0)
    assert shift_timeline(tl, 0.5).device == "phone"


def test_timeline_device_is_desktop_phone_or_tablet(tmp_path):
    """A hand-edited device is refused: the timeline is unreadable (re-record), never a
    desktop clip drawn as touch."""
    from pydantic import ValidationError
    for device in ("desktop", "phone", "tablet"):
        assert make_tl().model_copy(update={"device": device}).device == device
    with pytest.raises(ValidationError):
        type(make_tl())(**{**make_tl().model_dump(), "device": "watch"})
    data = json.loads(make_tl().model_dump_json())
    (tmp_path / "w.json").write_text(json.dumps({**data, "device": "watch"}))
    assert load_timeline(tmp_path / "w.json") is None


def test_highlight_radius_is_logged_and_optional():
    log = make(0.0, 1.0, 2.0, 3.0, 4.0)
    log.begin()
    log.highlight_begin((1, 2, 3, 4), 6.0)
    log.highlight_begin((1, 2, 3, 4))
    tl = log.result()
    assert [h.radius for h in tl.highlights] == [6.0, None]
    old = json.loads(tl.model_dump_json())
    for h in old["highlights"]:
        h.pop("radius")  # a file written before the radius was logged
    assert [h.radius for h in Timeline.model_validate(old).highlights] == [None, None]


@pytest.mark.parametrize("radius", [-1, float("nan"), float("inf")])
def test_a_corrupt_highlight_radius_makes_the_timeline_unreadable(tmp_path, radius):
    """A hand-edited negative or non-finite radius is refused at load (timeline absent), not
    left to crash the build."""
    data = json.loads(make_tl().model_dump_json())
    data["highlights"] = [{"boxes": [[0.5, 1, 2, 30, 20]], "until": 1.0, "radius": radius}]
    (tmp_path / "r.json").write_text(json.dumps(data))
    assert load_timeline(tmp_path / "r.json") is None
    data["highlights"][0]["radius"] = 4.5
    (tmp_path / "ok.json").write_text(json.dumps(data))
    assert load_timeline(tmp_path / "ok.json").highlights[0].radius == 4.5

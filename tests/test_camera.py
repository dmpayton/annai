"""The camera path (spec 7.2, 7.3): zoom moves from the timeline, then per-frame crop rects."""

import math

import numpy as np
import pytest

from annai.camera import Move, camera_rects, ease, is_calm, rect_at, zoom_moves
from annai.models import Scene, Step
from annai.settings import ZoomLook
from annai.timeline import Highlight, Timeline

PAGE = (1000, 500)
AUTO = ZoomLook(auto=True)
FULL = 1000 / 1.8  # crop width at the default scale


def timeline(steps, end=10.0, start=0.0, cursor=(), clicks=(), focus=(), highlights=(),
             scale=1):
    return Timeline(viewport=PAGE, start=start, end=end, steps=list(steps), captions=[],
                    cursor=list(cursor), clicks=list(clicks), highlights=list(highlights),
                    focus=list(focus), scale=scale)


def scene(*verbs):
    """Steps from ``(verb, zoom)`` pairs or bare verbs."""
    steps = []
    for v in verbs:
        verb, zoom = (v, None) if isinstance(v, str) else v
        if verb == "zoom":
            steps.append(Step(verb="zoom", arg=zoom))
        else:
            steps.append(Step(verb=verb, zoom=zoom))
    return Scene(steps=steps)


def rects_for(tl, sc, look=AUTO):
    moves = zoom_moves(tl, sc, look, PAGE)
    return camera_rects(moves, look, PAGE, tl.end - tl.start)


def z_at(rects, t):
    return PAGE[0] / rect_at(rects, t)[2]


def centre_at(rects, t):
    x, y, w, h = rect_at(rects, t)
    return x + w / 2, y + h / 2


# --- auto zoom -------------------------------------------------------------------------------

def test_auto_click_without_focus_box_zooms_to_scale_and_returns():
    tl = timeline([(1, 1.0), (2, 3.0)], cursor=[(1.5, 800, 100)], clicks=[(1.7, 800, 100)])
    sc = scene("click", "hold")
    moves = zoom_moves(tl, sc, AUTO, PAGE)
    assert moves == [Move(t=1.0, cx=800, cy=100, z=1.8, kind="auto", until=pytest.approx(4.2))]
    rects = camera_rects(moves, AUTO, PAGE, 10.0)
    assert rects.shape == (250, 4)
    assert z_at(rects, 1.0) == pytest.approx(1.0)
    assert z_at(rects, 1.0 + 0.6) == pytest.approx(1.8, abs=1e-3)
    # centred as close to (800, 100) as the clamp allows: right and top edges
    x, y, w, h = rect_at(rects, 1.64)
    assert x == pytest.approx(1000 - w) and y == pytest.approx(0)
    assert z_at(rects, 4.0) == pytest.approx(1.8)  # holds until next step + linger
    assert z_at(rects, 4.2 + 0.6) == pytest.approx(1.0, abs=1e-3)  # back by then
    assert z_at(rects, 9.9) == pytest.approx(1.0)


def test_times_are_relative_to_the_cut_start():
    tl = timeline([(1, 2.0), (2, 4.0)], start=1.0, end=11.0, clicks=[(2.5, 500, 250)])
    moves = zoom_moves(tl, scene("click", "hold"), AUTO, PAGE)
    assert [(m.t, m.until) for m in moves] == [(1.0, pytest.approx(4.2))]


def test_focus_box_fits_below_scale_so_the_field_is_not_cropped():
    box = (350, 80, 600, 40)  # centre (650, 100)
    tl = timeline([(1, 1.0), (2, 3.0)], focus=[(1.0, *box)], clicks=[(1.7, 650, 100)])
    rects = rects_for(tl, scene("click", "hold"))
    fit = min(1000 / (600 + 96), 500 / (40 + 96))
    assert fit < 1.8
    assert z_at(rects, 2.0) == pytest.approx(fit)
    x, y, w, h = rect_at(rects, 2.0)
    assert x <= 350 and x + w >= 950 and y <= 80 and y + h >= 120


def test_focus_box_as_large_as_the_page_does_not_zoom():
    tl = timeline([(1, 1.0), (2, 3.0)], focus=[(1.0, 50, 25, 900, 450)])
    sc = scene("click", "hold")
    assert zoom_moves(tl, sc, AUTO, PAGE) == []
    assert rects_for(tl, sc) is None


def test_focus_margin_scales_with_the_device_scale():
    # A scaled (2x) timeline: page 2000x1000, box 1200x80, margin 96 px.
    page = (2000, 1000)
    tl = Timeline(viewport=page, start=0, end=5, steps=[(1, 1.0)], captions=[], cursor=[],
                  clicks=[], highlights=[], focus=[(1.0, 700, 160, 1200, 80)], scale=2)
    (move,) = zoom_moves(tl, scene("click"), AUTO, page)
    assert move.z == pytest.approx(2000 / (1200 + 192))


def test_two_clicks_close_together_pan_without_returning():
    tl = timeline([(1, 1.0), (2, 1.5), (3, 5.0)],
                  clicks=[(1.2, 200, 250), (1.7, 800, 250)])
    rects = rects_for(tl, scene("click", "click", "hold"))
    zs = [z_at(rects, t) for t in np.arange(2.12, 6.2, 0.04)]  # after the second move ends
    assert min(zs) == pytest.approx(1.8, abs=1e-3)  # never eases out between them
    assert centre_at(rects, 2.2)[0] == pytest.approx(1000 - FULL / 2)
    assert z_at(rects, 6.2 + 0.6) == pytest.approx(1.0, abs=1e-3)


def test_target_inside_the_dead_zone_does_not_pan():
    tl = timeline([(1, 1.0), (2, 2.0), (3, 3.0)],
                  clicks=[(1.2, 300, 250), (2.2, 330, 260)])
    rects = rects_for(tl, scene("click", "click", "hold"))
    held = rects[int(1.6 * 25) + 1:int(4.2 * 25)]
    assert np.allclose(held, held[0])


def test_target_outside_the_dead_zone_pans():
    tl = timeline([(1, 1.0), (2, 2.0), (3, 3.0)],
                  clicks=[(1.2, 300, 250), (2.2, 700, 250)])
    rects = rects_for(tl, scene("click", "click", "hold"))
    assert centre_at(rects, 2.8)[0] == pytest.approx(700)


def test_highlight_box_fits_to_min_of_scale_and_fit():
    small = Highlight(boxes=[(1.05, 450, 225, 100, 50)], until=4.0)
    tl = timeline([(1, 1.0), (2, 3.0)], highlights=[small])
    (move,) = zoom_moves(tl, scene("highlight", "hold"), AUTO, PAGE)
    assert move.z == pytest.approx(min(1.8, 1000 / 196, 500 / 146))
    assert (move.cx, move.cy) == (500, 250)
    large = Highlight(boxes=[(1.05, 300, 150, 400, 200)], until=4.0)
    tl = timeline([(1, 1.0), (2, 3.0)], highlights=[large])
    (move,) = zoom_moves(tl, scene("highlight", "hold"), AUTO, PAGE)
    assert move.z == pytest.approx(min(1.8, 1000 / 496, 500 / 296))


def test_verbs_not_in_on_do_not_auto_zoom():
    tl = timeline([(1, 1.0)], cursor=[(1.4, 300, 300)])
    assert zoom_moves(tl, scene("hover"), AUTO, PAGE) == []
    look = ZoomLook(auto=True, on=("hover",))
    assert [m.kind for m in zoom_moves(tl, scene("hover"), look, PAGE)] == ["auto"]


def test_fill_without_focus_box_uses_the_last_pointer_sample():
    tl = timeline([(1, 1.0), (2, 2.0)], cursor=[(1.1, 100, 100), (1.3, 300, 200), (2.1, 9, 9)])
    (move,) = zoom_moves(tl, scene("fill", "hold"), AUTO, PAGE)
    assert (move.cx, move.cy, move.z) == (300, 200, 1.8)


def test_steps_without_a_target_are_skipped():
    tl = timeline([(1, 1.0), (2, 2.0), (3, 3.0)])  # no clicks, no pointer, no ring
    assert zoom_moves(tl, scene("click", "fill", "highlight"), AUTO, PAGE) == []


def test_drag_spans_the_from_and_to_boxes():
    tl = timeline([(1, 1.0)], focus=[(1.0, 100, 100, 50, 50), (1.5, 300, 200, 50, 50)])
    look = ZoomLook(auto=True, on=("drag",))
    (move,) = zoom_moves(tl, scene("drag"), look, PAGE)
    assert (move.cx, move.cy) == (225, 175)
    assert move.z == pytest.approx(min(1.8, 1000 / (250 + 96), 500 / (150 + 96)))


def test_drag_without_focus_spans_press_point_and_last_pointer_sample():
    tl = timeline([(1, 1.0)], clicks=[(1.4, 100, 100)], cursor=[(1.5, 200, 120), (1.9, 400, 300)])
    look = ZoomLook(auto=True, on=("drag",))
    (move,) = zoom_moves(tl, scene("drag"), look, PAGE)
    assert (move.cx, move.cy) == (250, 200)


def test_focus_boxes_outside_the_viewport_are_clamped():
    # A drag's to-box read without scrolling: partly below the page.
    tl = timeline([(1, 1.0)], focus=[(1.0, 800, 450, 100, 200)])
    (move,) = zoom_moves(tl, scene("click"), AUTO, PAGE)
    assert (move.cx, move.cy) == (850, 475)  # the visible part, 800..900 x 450..500
    tl = timeline([(1, 1.0)], focus=[(1.0, 100, 900, 100, 50)])  # wholly below
    (move,) = zoom_moves(tl, scene("click"), AUTO, PAGE)
    assert 0 <= move.cx <= 1000 and move.cy == 500
    rects = camera_rects([move], AUTO, PAGE, 5.0)
    assert np.isfinite(rects).all()


# --- explicit zoom ---------------------------------------------------------------------------

def test_explicit_zoom_stays_sticky_through_fills_until_zoom_out():
    tl = timeline([(1, 1.0), (2, 3.0), (3, 5.0), (4, 7.0)], end=10.0,
                  focus=[(1.0, 80, 90, 40, 20), (3.0, 750, 385, 100, 30),
                         (5.0, 150, 385, 100, 30)])
    sc = scene(("click", 2.0), "fill", "fill", ("zoom", "out"))
    look = ZoomLook()  # auto off: sticky pans regardless
    moves = zoom_moves(tl, sc, look, PAGE)
    assert [(m.kind, m.z) for m in moves] == [("sticky", 2.0), ("sticky", 2.0), ("sticky", 2.0),
                                              ("out", 1.0)]
    rects = camera_rects(moves, look, PAGE, 10.0)
    for t in np.arange(1.6, 7.0, 0.04):
        assert z_at(rects, t) == pytest.approx(2.0)
    assert centre_at(rects, 2.5) == pytest.approx((250, 125))  # clamped to the top-left
    assert centre_at(rects, 4.5) == pytest.approx((750, 375))  # clamped to the bottom
    assert centre_at(rects, 6.5) == pytest.approx((250, 375))
    assert z_at(rects, 7.6) == pytest.approx(1.0, abs=1e-3)


def test_explicit_value_wins_over_auto():
    tl = timeline([(1, 1.0), (2, 3.0)], focus=[(1.0, 450, 225, 100, 50)])
    (move, *_) = zoom_moves(tl, scene(("click", 1.3), "hold"), AUTO, PAGE)
    assert (move.kind, move.z) == ("sticky", 1.3)


def test_zoom_verb_targets_open_ring_else_cursor_else_centre():
    ring = Highlight(boxes=[(0.5, 100, 100, 40, 40)], until=9.0)
    tl = timeline([(1, 1.0)], highlights=[ring], cursor=[(0.2, 700, 300)])
    (move,) = zoom_moves(tl, scene(("zoom", 2.0)), ZoomLook(), PAGE)
    assert (move.cx, move.cy, move.z) == (120, 120, 2.0)
    tl = timeline([(1, 1.0)], cursor=[(0.2, 700, 300)])
    (move,) = zoom_moves(tl, scene(("zoom", 2.0)), ZoomLook(), PAGE)
    assert (move.cx, move.cy) == (700, 300)
    tl = timeline([(1, 1.0)])
    (move,) = zoom_moves(tl, scene(("zoom", 2.0)), ZoomLook(), PAGE)
    assert (move.cx, move.cy) == (500, 250)


def test_no_auto_and_no_explicit_zoom_gives_no_rects():
    tl = timeline([(1, 1.0)], clicks=[(1.2, 500, 250)])
    look = ZoomLook(auto=False)
    assert zoom_moves(tl, scene("click"), look, PAGE) == []
    assert camera_rects([], look, PAGE, 10.0) is None


def test_scene_none_gives_no_moves():
    assert zoom_moves(timeline([(1, 1.0)]), None, AUTO, PAGE) == []


# --- easing, invariants, calm ----------------------------------------------------------------

@pytest.mark.parametrize("name, mid", [("linear", 0.5), ("ease-in-out", 0.5),
                                       ("ease-in", 0.125), ("ease-out", 0.875)])
def test_easing_curves(name, mid):
    f = np.array([0.0, 0.5, 1.0])
    assert ease(name, f) == pytest.approx([0.0, mid, 1.0])
    dense = ease(name, np.linspace(0, 1, 101))
    assert np.all(np.diff(dense) >= 0)


def test_rects_stay_inside_the_page_at_the_page_aspect():
    tl = timeline([(1, 0.2), (2, 0.9), (3, 1.6), (4, 4.0)], end=8.0,
                  clicks=[(0.3, 0, 0), (1.0, 1000, 500), (1.7, 990, 5)],
                  focus=[(4.0, 0, 480, 30, 20)])
    rects = rects_for(tl, scene("click", "click", ("click", 2.5), "fill"),
                      ZoomLook(auto=True, max_scale=2.5))
    x, y, w, h = rects.T
    assert np.all(x >= -1e-9) and np.all(y >= -1e-9)
    assert np.all(x + w <= 1000 + 1e-9) and np.all(y + h <= 500 + 1e-9)
    assert np.allclose(w / h, 2.0)


def test_rect_at_is_nearest_frame_clamped():
    rects = np.arange(40, dtype=float).reshape(10, 4)
    assert rect_at(rects, 0.0) == (0, 1, 2, 3)
    assert rect_at(rects, 0.05) == tuple(rects[1])  # 1.25 frames -> 1
    assert rect_at(rects, -1) == tuple(rects[0])
    assert rect_at(rects, 99) == tuple(rects[-1])


def test_is_calm_false_mid_move_true_while_holding():
    tl = timeline([(1, 1.0), (2, 3.0)], clicks=[(1.2, 500, 250)])
    rects = rects_for(tl, scene("click", "hold"))
    assert not is_calm(rects, int(1.3 * 25))
    assert is_calm(rects, int(2.5 * 25))
    assert is_calm(rects, 0)
    assert is_calm(None, 5)


def test_deterministic():
    tl = timeline([(1, 1.0), (2, 1.5), (3, 5.0)], clicks=[(1.2, 200, 250), (1.7, 800, 250)])
    sc = scene("click", "click", "hold")
    a, b = rects_for(tl, sc), rects_for(tl, sc)
    assert np.array_equal(a, b) and math.isfinite(float(a.sum()))


def test_a_scene_whose_only_zoom_is_out_has_no_camera():
    tl = timeline([(1, 1.0), (2, 3.0)], clicks=[(1.2, 500, 250)])
    look = ZoomLook()  # auto off: only the explicit `zoom: out`
    moves = zoom_moves(tl, scene("click", ("zoom", "out")), look, PAGE)
    assert [m.kind for m in moves] == ["out"]
    assert camera_rects(moves, look, PAGE, 10.0) is None


@pytest.mark.parametrize("module", ["annai.camera", "annai.stage"])
def test_camera_and_stage_do_not_import_moviepy(module):
    import subprocess
    import sys
    code = f"import sys, {module}; print('moviepy' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"

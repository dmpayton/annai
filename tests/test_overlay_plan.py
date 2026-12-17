"""The overlay plan shared by the pass-through and staged paths, and its sprite blend."""

import numpy as np
import pytest

from annai.compose import scaled
from annai.overlay import Blit, OverlayPlan, blend, plan_overlay
from annai.render import caption_position
from annai.settings import DEFAULT_SETTINGS, CaptionLook, HighlightLook, Settings, resolve
from annai.sprites import RIPPLE_FRAMES, cursor_hotspot, cursor_sprite, ring_margin, tap_sprites
from annai.stage import layout
from annai.timeline import Highlight, Timeline

VP = (160, 120)
ACCENT = (37, 99, 235)


def sprite(w, h, rgba):
    return np.broadcast_to(np.array(rgba, np.uint8), (h, w, 4)).copy()


def test_blend_opaque_and_transparent():
    dst = np.full((10, 10, 3), 100, np.uint8)
    blend(dst, Blit(sprite(4, 4, (255, 0, 0, 255)), 2, 3))
    assert tuple(dst[3, 2]) == (255, 0, 0) and tuple(dst[6, 5]) == (255, 0, 0)
    assert tuple(dst[2, 2]) == (100, 100, 100) and tuple(dst[7, 2]) == (100, 100, 100)
    blend(dst, Blit(sprite(4, 4, (255, 0, 0, 0)), 0, 0))
    assert tuple(dst[0, 0]) == (100, 100, 100)


def test_blend_half_alpha_and_blit_alpha():
    dst = np.zeros((4, 4, 3), np.uint8)
    blend(dst, Blit(sprite(2, 2, (200, 200, 200, 255)), 0, 0, alpha=0.5))
    assert abs(int(dst[0, 0, 0]) - 100) <= 1
    dst[:] = 0
    blend(dst, Blit(sprite(2, 2, (200, 200, 200, 128)), 0, 0))
    assert abs(int(dst[0, 0, 0]) - 100) <= 1


@pytest.mark.parametrize("x, y", [(-2, -3), (8, 7), (-2, 7), (8, -3)])
def test_blend_clips_at_the_frame_edges(x, y):
    dst = np.zeros((10, 10, 3), np.uint8)
    blend(dst, Blit(sprite(4, 5, (9, 9, 9, 255)), x, y))
    xs, ys = range(max(x, 0), min(x + 4, 10)), range(max(y, 0), min(y + 5, 10))
    expect = np.zeros((10, 10), bool)
    expect[ys.start:ys.stop, xs.start:xs.stop] = True
    assert ((dst[..., 0] == 9) == expect).all()


def test_blend_outside_the_frame_is_a_no_op():
    dst = np.zeros((10, 10, 3), np.uint8)
    for x, y in [(-4, 0), (10, 0), (0, -5), (0, 10), (20, 20)]:
        blend(dst, Blit(sprite(4, 5, (9, 9, 9, 255)), x, y))
    assert not dst.any()


def timeline(**kw) -> Timeline:
    base = dict(viewport=VP, start=0.0, end=2.0, steps=[], captions=[],
                cursor=[(0.1, 20.0, 10.0), (0.5, 60.0, 20.0)], clicks=[(0.6, 60.0, 20.0)],
                highlights=[Highlight(boxes=[(0.3, 60.0, 40.0, 40.0, 20.0)], until=1.5)])
    base.update(kw)
    return Timeline(**base)


def test_page_blits_ring_then_ripple_then_cursor():
    plan = plan_overlay(timeline(), [], DEFAULT_SETTINGS, ACCENT, layout(DEFAULT_SETTINGS, VP, 1))
    blits = plan.page_blits(0.65)
    assert len(blits) == 3
    ring, ripple, cursor = blits
    m = ring_margin()
    assert (ring.x, ring.y) == (60 - m, 40 - m)
    c = ripple.sprite.shape[0] // 2
    assert (ripple.x, ripple.y) == (60 - c, 20 - c)
    hx, hy = cursor_hotspot()
    assert (cursor.x, cursor.y) == (60 - hx, 20 - hy)
    assert np.array_equal(cursor.sprite, cursor_sprite())
    assert plan.page_blits(0.05) == []  # before the first sample, the ring and the click


def test_page_blits_interpolate_the_cursor():
    tl = timeline(cursor=[(0.28, 20.0, 10.0), (0.32, 60.0, 20.0)], clicks=[], highlights=[])
    plan = plan_overlay(tl, [], DEFAULT_SETTINGS, ACCENT,
                        layout(DEFAULT_SETTINGS, VP, 1))
    (cursor,) = plan.page_blits(0.3)
    hx, hy = cursor_hotspot()
    assert (cursor.x, cursor.y) == (40 - hx, 15 - hy)
    # samples further apart than two frames are not joined: the cursor rests
    rest = plan_overlay(timeline(clicks=[], highlights=[]), [], DEFAULT_SETTINGS, ACCENT,
                        layout(DEFAULT_SETTINGS, VP, 1))
    (cursor,) = rest.page_blits(0.3)
    assert (cursor.x, cursor.y) == (20 - hx, 10 - hy)


def test_spot_only_with_spotlight():
    tl = timeline()
    geo = layout(DEFAULT_SETTINGS, VP, 1)
    assert plan_overlay(tl, [], DEFAULT_SETTINGS, ACCENT, geo).spot(1.0) is None
    on = Settings(highlight=HighlightLook(spotlight=True))
    box, level = plan_overlay(tl, [], on, ACCENT, geo).spot(1.0)
    assert box == (54, 34, 52, 32) and level == 16
    assert plan_overlay(tl, [], on, ACCENT, geo).spot(0.1) is None


def test_caption_blits_on_the_canvas_with_fade():
    look = Settings(caption=CaptionLook(margin=10))
    geo = layout(resolve({"output": {"size": "1080p", "aspect": "9:16"}}), VP, 1)
    cap = sprite(300, 60, (255, 0, 0, 255))
    plan = plan_overlay(timeline(), [(0.5, 1.5, cap)], look, ACCENT, geo)
    (b,) = plan.caption_blits(1.0)
    assert (b.x, b.y) == caption_position((300, 60), geo.canvas, margin=10, u=geo.u)
    assert b.y + 60 > geo.content[1] + geo.content[3]  # the canvas bottom, below the page
    assert b.alpha == 1.0
    (fading,) = plan.caption_blits(0.5 + look.timing.caption_fade / 2)
    assert fading.alpha == pytest.approx(0.5, abs=0.01)
    assert plan.caption_blits(0.4) == [] and plan.caption_blits(1.5) == []


def test_plan_uses_the_timeline_scale_for_sprites():
    tl = scaled(timeline(scale=2, viewport=(80, 60)))
    geo = layout(resolve({"output": {"scale": 2}}), (80, 60), 2)
    plan = plan_overlay(tl, [], DEFAULT_SETTINGS, ACCENT, geo)
    cursor = plan.page_blits(0.3)[-1]
    assert np.array_equal(cursor.sprite, cursor_sprite(scale=2))


def test_empty_plan_draws_nothing():
    plan = OverlayPlan()
    assert plan.page_blits(0.5) == [] and plan.caption_blits(0.5) == [] and plan.spot(0.5) is None


def _geo():
    return layout(DEFAULT_SETTINGS, VP, 1)


def test_touch_plan_draws_taps_and_no_cursor():
    tl = timeline().model_copy(update={"device": "phone"})
    plan = plan_overlay(tl, [], DEFAULT_SETTINGS, ACCENT, _geo())
    assert plan.cursor is None and len(plan.taps) == RIPPLE_FRAMES and plan.ripples
    t = plan.taps[0].start
    assert [b.sprite for b in plan.page_blits(t)][-1] is plan.taps[0].sprite  # tap above the ripple
    c = plan.taps[0].sprite.shape[0] // 2
    assert (plan.taps[0].x, plan.taps[0].y) == (60 - c, 20 - c)


def test_touch_plan_ignores_cursor_style_and_uses_size():
    look = resolve({"style.cursor": {"style": "none", "size": 2.0}})
    tl = timeline().model_copy(update={"device": "tablet"})
    plan = plan_overlay(tl, [], look, ACCENT, _geo())
    assert plan.cursor is None
    assert plan.taps and plan.taps[0].sprite is tap_sprites(2.0, 1.0)[0]


def test_touch_plan_without_ripple_still_taps():
    look = resolve({"style.cursor": {"ripple": False}})
    tl = timeline().model_copy(update={"device": "phone"})
    plan = plan_overlay(tl, [], look, ACCENT, _geo())
    assert plan.ripples == [] and len(plan.taps) == RIPPLE_FRAMES


def test_desktop_plan_has_no_taps():
    plan = plan_overlay(timeline(), [], DEFAULT_SETTINGS, ACCENT, _geo())
    assert plan.taps == [] and plan.cursor is not None



def test_caption_beside_a_phone_is_placed_at_the_left_margin():
    from dataclasses import replace
    look = resolve({"output": {"size": "1080p"}})
    phone = replace(look, frame=replace(look.frame, window="phone"))
    geo = layout(phone, (1280, 720), 1, screen=(390, 844), strips=(("status", 28),),
                 captioned=True)
    assert geo.caption_side > 0
    png = np.zeros((120, 500, 4), np.uint8)
    tl = Timeline(viewport=(390, 816), start=0.0, end=2.0, steps=[], captions=[], cursor=[],
                  clicks=[], highlights=[], device="phone")
    plan = plan_overlay(tl, [(0.0, 2.0, png)], look, (0, 0, 255), geo)
    (still,) = plan.captions
    assert (still.x, still.y) == caption_position((500, 120), geo.canvas, u=geo.u, align="left")
    assert still.x + 500 - round(24 * geo.u) < geo.window[0]


def test_the_recorded_radius_reaches_the_ring_and_the_spotlight():
    """The element's radius (CSS px) is scaled with the timeline, then used, plus the padding,
    by both the ring sprite and the spotlight; a timeline without one keeps the fixed radius."""
    from annai.sprites import ring_sprite
    box = [(0.3, 60.0, 40.0, 40.0, 20.0)]
    on = Settings(highlight=HighlightLook(spotlight=True))
    pad = on.highlight.padding
    tl = timeline(scale=2, viewport=VP, highlights=[Highlight(boxes=box, until=1.5, radius=4.0)])
    geo = layout(on, (VP[0] * 2, VP[1] * 2), 1)
    plan = plan_overlay(scaled(tl), [], on, ACCENT, geo)
    assert plan.rings[0].sprite is ring_sprite(80, 40, ACCENT, pad, 2, 8.0)
    assert plan.spot_radius_at(1.0) == 8 + round(pad * 2)
    old = timeline(scale=2, highlights=[Highlight(boxes=box, until=1.5)])
    plan = plan_overlay(scaled(old), [], on, ACCENT, geo)
    assert plan.rings[0].sprite is ring_sprite(80, 40, ACCENT, pad, 2, None)
    assert plan.spot_radius_at(1.0) == plan.spot_radius == round(10 * 2)

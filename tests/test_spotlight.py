import numpy as np
import pytest
from PIL import Image

from annai import spotlight

from annai.compose import RingRun, ring_runs
from annai.spotlight import (
    FADE_LEVELS,
    SPOT_FADE,
    SPOT_RADIUS,
    apply_spotlight,
    box_mask,
    dim_lut,
    spotlight_at,
    spotlight_transform,
)
from annai.timeline import Highlight


def flat(value=200, size=(80, 100)):
    return np.full((*size, 3), value, np.uint8)


def test_constants():
    assert (SPOT_FADE, SPOT_RADIUS, FADE_LEVELS) == (0.25, 10, 16)


def test_dim_lut():
    lut = dim_lut(0.5, 16)
    assert len(lut) == 768 and lut[200] == 100 and lut[256 + 200] == 100 and lut[512 + 255] == 128
    assert dim_lut(0.5, 0)[:256] == list(range(256))
    assert dim_lut(0.5, 8)[200] == 150  # half way through the fade
    assert dim_lut(0.5, 16) is lut  # cached


def test_box_mask():
    m = box_mask(40, 30, 10)
    assert m.mode == "L" and m.size == (40, 30)
    assert m.getpixel((20, 15)) == 255 and m.getpixel((0, 15)) == 255
    assert m.getpixel((0, 0)) == 0  # outside the rounded corner
    assert any(0 < m.getpixel((x, y)) < 255 for x in range(6) for y in range(6))  # anti-aliased arc
    assert box_mask(40, 30, 10) is m


def test_apply_spotlight_dims_outside_the_rounded_box():
    frame = flat()
    before = frame.copy()
    out = apply_spotlight(frame, (20, 20, 40, 30), 0.5, 16, 10)
    assert abs(int(out[5, 5, 0]) - 100) <= 1 and abs(int(out[75, 95, 2]) - 100) <= 1
    assert (out[35, 40] == 200).all()  # inside
    assert (out[20, 40] == 200).all()  # the top edge, clear of the corners
    assert abs(int(out[20, 20, 0]) - 100) <= 2  # just inside the box's corner, outside the rounding
    assert np.array_equal(frame, before)  # input untouched
    assert out.flags.writeable and out is not frame and out.shape == frame.shape


def test_apply_spotlight_into_a_buffer():
    frame, buf = flat(), np.zeros((80, 100, 3), np.uint8)
    out = apply_spotlight(frame, (20, 20, 40, 30), 0.5, 16, 10, out_buf=buf)
    assert out is buf and buf.flags.writeable
    assert np.array_equal(buf, apply_spotlight(frame, (20, 20, 40, 30), 0.5, 16, 10))


def test_apply_spotlight_level_and_clipping():
    frame = flat()
    assert (apply_spotlight(frame, (20, 20, 40, 30), 0.5, 0, 10) == 200).all()
    out = apply_spotlight(frame, (-30, 60, 60, 50), 0.5, 16, 10)  # hangs off the left and bottom
    assert (out[75, 10] == 200).all() and abs(int(out[30, 10, 0]) - 100) <= 1
    out = apply_spotlight(frame, (200, 200, 10, 10), 0.5, 16, 10)  # wholly outside
    assert abs(int(out[40, 50, 0]) - 100) <= 1


def test_apply_spotlight_keeps_colour():
    frame = flat()
    frame[..., 0], frame[..., 1], frame[..., 2] = 200, 100, 40
    out = apply_spotlight(frame, (0, 0, 10, 10), 0.5, 16, 0)
    assert tuple(int(v) for v in out[50, 50]) == (100, 50, 20)


def run(start=1.0, end=3.0, w=40, h=20, points=None):
    r = RingRun(start=start, end=end, w=w, h=h, points=points or [(start, 10.0, 12.0)])
    r.chain = (start, end)
    return r


def test_spotlight_at_fades_and_box():
    runs = [run()]
    assert spotlight_at(runs, 6, 0.5, 4.0) is None
    assert spotlight_at(runs, 6, 3.5, 4.0) is None
    box, level = spotlight_at(runs, 6, 1.1, 4.0)
    assert 0 < level < FADE_LEVELS
    assert box == (10 - 6, 12 - 6, 40 + 12, 20 + 12)
    assert spotlight_at(runs, 6, 1.0 + SPOT_FADE + 0.01, 4.0)[1] == FADE_LEVELS
    assert spotlight_at(runs, 6, 2.0, 4.0)[1] == FADE_LEVELS
    assert 0 < spotlight_at(runs, 6, 2.9, 4.0)[1] < FADE_LEVELS  # fading out


def test_spotlight_at_follows_the_box():
    runs = [run(points=[(1.0, 10.0, 12.0), (2.0, 30.0, 12.0)])]
    box, _ = spotlight_at(runs, 0, 1.5, 4.0)
    assert box[:2] == (20, 12)


def test_no_fade_between_size_change_runs_of_one_highlight():
    h = Highlight(boxes=[(1.0, 10, 12, 40, 20), (2.0, 10, 12, 50, 20)], until=3.0)
    runs = ring_runs(h, 0.0, 4.0)
    assert len(runs) == 2 and runs[0].chain == runs[1].chain == (1.0, 3.0)
    assert spotlight_at(runs, 0, 1.99, 4.0)[1] == FADE_LEVELS
    box, level = spotlight_at(runs, 0, 2.01, 4.0)
    assert level == FADE_LEVELS and box[2] == 50
    assert 0 < spotlight_at(runs, 0, 1.1, 4.0)[1] < FADE_LEVELS  # the highlight's own fade in


def test_abutting_highlights_fade_between_them():
    # the recorder closes one ring at the same t it opens the next
    a = Highlight(boxes=[(1.0, 10, 12, 40, 20)], until=2.0)
    b = Highlight(boxes=[(2.0, 300, 200, 40, 20)], until=3.0)
    runs = sorted(ring_runs(a, 0.0, 4.0) + ring_runs(b, 0.0, 4.0), key=lambda r: r.start)
    assert runs[0].end == runs[1].start
    assert 0 < spotlight_at(runs, 0, 1.9, 4.0)[1] < FADE_LEVELS  # a fades out
    box, level = spotlight_at(runs, 0, 2.1, 4.0)
    assert 0 < level < FADE_LEVELS and box[0] == 300  # b fades in
    assert spotlight_at(runs, 0, 2.5, 4.0)[1] == FADE_LEVELS


def test_ring_runs_chain_breaks_at_hidden_gaps():
    h = Highlight(boxes=[(0.0, 0, 0, 20, 10), (1.0, 0, 0, 0, 0), (2.0, 0, 0, 20, 10)], until=3.0)
    assert [r.chain for r in ring_runs(h, 0.0, 10.0)] == [(0.0, 1.0), (2.0, 3.0)]


def test_transform_returns_the_source_outside_runs():
    runs = [run()]
    frame = flat()
    fn = spotlight_transform(runs, 6, 0.5, 10, 4.0)
    assert fn(lambda t: frame, 0.5) is frame
    assert fn(lambda t: frame, 1.0) is frame  # level 0 at the very start: nothing to dim
    out = fn(lambda t: frame, 2.0)
    assert out is not frame and abs(int(out[70, 90, 0]) - 100) <= 1


def test_apply_spotlight_matches_a_numpy_reference():
    from annai.spotlight import _curve, _raw_bytes
    from PIL import Image
    rng = np.random.default_rng(1)
    frame = rng.integers(0, 256, (90, 130, 3), dtype=np.uint8)
    out = apply_spotlight(frame, (30, 20, 50, 40), 0.55, 11, 10)
    curve = np.array(_curve(0.55, 11), np.uint8)
    outside = np.ones((90, 130), bool)
    outside[20:60, 30:80] = False
    assert np.array_equal(out[outside], curve[frame[outside]])
    assert np.array_equal(out[25:55, 40:70], frame[25:55, 40:70])  # inside, clear of the corners
    img = Image.fromarray(frame)
    assert _raw_bytes(img) == img.tobytes()


def _spot(frame):
    return apply_spotlight(frame, (30, 20, 50, 40), 0.55, 11, 10)


def test_fast_export_is_used_on_this_pillow(monkeypatch):
    """If a Pillow upgrade drops the private encoder helper, this fails loudly."""
    assert spotlight._getencoder is not None
    calls = []
    real = spotlight._getencoder
    monkeypatch.setattr(spotlight, "_getencoder", lambda *a: calls.append(a) or real(*a))
    monkeypatch.setattr(Image.Image, "tobytes", lambda self, *a, **k: pytest.fail("tobytes used"))
    _spot(np.random.default_rng(2).integers(0, 256, (90, 130, 3), dtype=np.uint8))
    assert calls


@pytest.mark.parametrize("encoder", ["missing", "short"])
def test_export_fallback_matches_the_fast_path(monkeypatch, encoder):
    frame = np.random.default_rng(3).integers(0, 256, (90, 130, 3), dtype=np.uint8)
    fast = _spot(frame)

    class Short:
        def setimage(self, im):
            pass

        def encode(self, size):
            return 0, 0, b"x"

    monkeypatch.setattr(spotlight, "_getencoder", None if encoder == "missing" else lambda *a: Short())
    slow = _spot(frame)
    assert np.array_equal(slow, fast) and slow.flags.writeable


def test_spot_radius_follows_the_element_and_falls_back_for_old_timelines():
    from annai.spotlight import spot_radius_at
    runs = [RingRun(start=0.0, end=1.0, w=20, h=10, points=[(0.0, 0, 0)], radius=8.0),
            RingRun(start=1.0, end=2.0, w=20, h=10, points=[(1.0, 0, 0)], radius=0.0),
            RingRun(start=2.0, end=3.0, w=20, h=10, points=[(2.0, 0, 0)])]
    assert spot_radius_at(runs, 12, 0.5, 20) == 20  # element radius + padding
    assert spot_radius_at(runs, 12, 1.5, 20) == 12  # a square element: the padding alone
    assert spot_radius_at(runs, 12, 2.5, 20) == 20  # no radius logged: the fixed one
    assert spot_radius_at(runs, 12, -1.0, 20) == 20
    assert spot_radius_at([], 12, 0.0, 20) == 20

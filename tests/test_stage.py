import pytest

from annai.settings import DEFAULT_SETTINGS, OutputLook, resolve
from annai.stage import Geometry, canvas_size, layout

VP = (1280, 720)


@pytest.mark.parametrize("output, viewport, scale, expected", [
    (OutputLook(), VP, 1, (1280, 720)),
    (OutputLook(scale=2), VP, 2, (2560, 1440)),
    (OutputLook(size="1080p"), VP, 1, (1920, 1080)),
    (OutputLook(size="720p"), (1366, 768), 1, (1280, 720)),
    (OutputLook(size="1440p"), VP, 1, (2560, 1440)),
    (OutputLook(size="4k"), VP, 1, (3840, 2160)),
    (OutputLook(size="1080p", aspect="9:16"), VP, 1, (1080, 1920)),
    (OutputLook(size="1080p", aspect="1:1"), VP, 1, (1080, 1080)),
    (OutputLook(size="1080p", aspect="4:5"), VP, 1, (1080, 1350)),
    (OutputLook(size="1080p", aspect="16:9"), VP, 1, (1920, 1080)),
    (OutputLook(size="1280x800"), VP, 1, (1280, 800)),
    # aspect without size: the recorded short side
    (OutputLook(aspect="9:16"), VP, 1, (720, 1280)),
    (OutputLook(aspect="1:1"), VP, 2, (1440, 1440)),
    (OutputLook(aspect="4:5"), VP, 1, (720, 900)),
    # odd results round to even: 768 * 16 / 9 = 1365.33
    (OutputLook(aspect="16:9"), (1366, 768), 1, (1366, 768)),
    (OutputLook(aspect="16:9"), (1000, 700), 1, (1244, 700)),
    (OutputLook(size="720p", aspect="4:5"), VP, 1, (720, 900)),
])
def test_canvas_size(output, viewport, scale, expected):
    got = canvas_size(output, viewport, scale)
    assert got == expected
    assert got[0] % 2 == 0 and got[1] % 2 == 0


def test_canvas_size_rounds_odd_to_even():
    # 1:1 of a 1001-wide-short viewport cannot happen (viewports are even), but 4:5 can:
    # short 722 -> 722 * 5 / 4 = 902.5 -> 902
    assert canvas_size(OutputLook(aspect="4:5"), (1282, 722), 1) == (722, 902)


def at(**output):
    return resolve({"output": output} if output else {})


def test_layout_contain_16_9_page_in_9_16_canvas():
    geo = layout(at(size="1080p", aspect="9:16"), VP, 1)
    assert geo.canvas == (1080, 1920)
    assert geo.page == (1280, 720)
    # k = min(1080/1280, 1920/720) = 0.84375: the page fills the width
    assert geo.content == (0, (1920 - 608) // 2, 1080, 608)
    assert geo.window is None and geo.bar == 0 and geo.radius == 0
    assert geo.passthrough is False


def test_layout_contain_letterboxes_a_wide_page_in_a_taller_canvas():
    geo = layout(at(size="1080p", aspect="1:1"), VP, 1)
    assert geo.content == (0, (1080 - 608) // 2, 1080, 608)


def test_layout_contain_pillarboxes_in_a_wider_canvas():
    geo = layout(at(size="1920x720"), VP, 1)
    assert geo.content == (320, 0, 1280, 720)


def test_layout_content_even_and_inside_the_canvas():
    geo = layout(at(size="1080p", aspect="4:5"), (1366, 768), 1)
    x, y, w, h = geo.content
    assert w % 2 == 0 and h % 2 == 0
    assert x >= 0 and y >= 0 and x + w <= geo.canvas[0] and y + h <= geo.canvas[1]


def test_passthrough_defaults_and_scale_2_without_size():
    geo = layout(DEFAULT_SETTINGS, VP, 1)
    assert geo == Geometry(canvas=VP, page=VP, u=1.0, content=(0, 0, 1280, 720), window=None,
                           bar=0, radius=0, passthrough=True)
    geo2 = layout(at(scale=2), VP, 2)
    assert geo2.passthrough and geo2.canvas == (2560, 1440) and geo2.u == 2.0
    assert geo2.content == (0, 0, 2560, 1440)


def test_not_passthrough_when_the_canvas_differs():
    assert not layout(at(size="1080p"), VP, 1).passthrough


def test_ui_scale():
    assert layout(at(size="1080p"), (1366, 768), 1).u == 1.40625
    assert layout(at(size="1080p"), VP, 1).u == 1.5


# --- Stage: the staged frame path ------------------------------------------------------------

import numpy as np  # noqa: E402

from annai.overlay import OverlayPlan, plan_overlay  # noqa: E402
from annai.stage import Stage, scene_plan  # noqa: E402
from annai.settings import CaptionLook, Settings  # noqa: E402
from annai.timeline import Highlight, Timeline  # noqa: E402


def red_page(size=VP):
    return np.broadcast_to(np.array((255, 0, 0), np.uint8), (size[1], size[0], 3)).copy()


def black(geo):
    return np.zeros((geo.canvas[1], geo.canvas[0], 3), np.uint8)


def test_stage_letterboxes_a_red_page_in_a_square_canvas():
    geo = layout(at(size="720p", aspect="1:1"), VP, 1)
    x, y, w, h = geo.content
    assert (x, w) == (0, 720) and h == 404 and y == (720 - 404) // 2  # 405 rounds to even
    out = Stage(geo, [(0.0, black(geo))], OverlayPlan()).frame(red_page(), 0.5)
    assert out.shape == (720, 720, 3)
    assert not out[: y - 1].any() and not out[y + h + 1:].any()  # black bars
    inner = out[y + 2: y + h - 2, 2: w - 2].reshape(-1, 3)
    assert (inner == (255, 0, 0)).all()


def test_stage_pillarboxes_and_uses_the_background():
    geo = layout(at(size="1920x720"), VP, 1)
    blue = black(geo)
    blue[..., 2] = 200
    out = Stage(geo, [(0.0, blue)], OverlayPlan()).frame(red_page(), 0.0)
    assert tuple(out[360, 100]) == (0, 0, 200) and tuple(out[360, 1800]) == (0, 0, 200)
    assert tuple(out[360, 960]) == (255, 0, 0)


def test_stage_picks_the_background_by_time():
    geo = layout(at(size="1920x720"), VP, 1)
    one, two = black(geo), black(geo)
    two[..., 1] = 90
    stage = Stage(geo, [(0.0, one), (1.0, two)], OverlayPlan())
    assert tuple(stage.frame(red_page(), 0.5)[10, 10]) == (0, 0, 0)
    assert tuple(stage.frame(red_page(), 1.0)[10, 10]) == (0, 90, 0)
    assert tuple(stage.frame(red_page(), 3.0)[10, 10]) == (0, 90, 0)


def test_stage_asserts_background_size():
    geo = layout(at(size="1920x720"), VP, 1)
    with pytest.raises(AssertionError):
        Stage(geo, [(0.0, np.zeros((720, 1280, 3), np.uint8))], OverlayPlan())


def test_stage_draws_the_caption_at_the_canvas_bottom():
    geo = layout(at(size="720p", aspect="9:16"), VP, 1)
    cap = np.zeros((40, 200, 4), np.uint8)
    cap[...] = (0, 255, 0, 255)
    look = Settings(caption=CaptionLook(margin=10))
    tl = Timeline(viewport=VP, start=0.0, end=2.0, steps=[], captions=[], cursor=[], clicks=[],
                  highlights=[])
    plan, rects = scene_plan(tl, None, [(0.0, 2.0, cap)], look, (0, 0, 255), geo)
    assert rects is None
    out = Stage(geo, [(0.0, black(geo))], plan).frame(red_page(), 1.0)
    W, H = geo.canvas
    bottom = H - round(10 * geo.u) + round(24 * geo.u)  # the PNG's bottom edge
    assert tuple(out[bottom - 20, W // 2]) == (0, 255, 0)
    page_bottom = geo.content[1] + geo.content[3]
    assert bottom - 40 > page_bottom  # below the page, on the bar


def test_scene_plan_is_deterministic():
    geo = layout(at(size="1080p"), VP, 1)
    tl = Timeline(viewport=VP, start=0.0, end=2.0, steps=[], captions=[],
                  cursor=[(0.1, 20.0, 10.0)], clicks=[(0.5, 20.0, 10.0)],
                  highlights=[Highlight(boxes=[(0.2, 50.0, 50.0, 40.0, 20.0)], until=1.0)])
    a, _ = scene_plan(tl, None, [], DEFAULT_SETTINGS, (1, 2, 3), geo)
    b, _ = scene_plan(tl, None, [], DEFAULT_SETTINGS, (1, 2, 3), geo)
    for t in (0.3, 0.55, 1.2):
        assert [(x.x, x.y) for x in a.page_blits(t)] == [(x.x, x.y) for x in b.page_blits(t)]


def test_resize_into_matches_one_resize():
    from PIL import Image

    from annai.spotlight import _raw_bytes
    from annai.stage import resize_into
    rng = np.random.default_rng(1)
    page = rng.integers(0, 256, (720, 1280, 3), dtype=np.uint8)
    img = Image.fromarray(page)
    for size, box in [((960, 540), (0.0, 0.0, 1280.0, 720.0)), ((1080, 608), (0.0, 0.0, 1280.0, 720.0)),
                      ((500, 300), (100.5, 50.25, 900.0, 530.0)), ((40, 30), (0.0, 0.0, 1280.0, 720.0))]:
        dst = np.empty((size[1], size[0], 3), np.uint8)
        resize_into(img, box, dst, _raw_bytes)
        ref = np.asarray(img.resize(size, Image.BILINEAR, box=box)).astype(int)
        assert np.abs(dst.astype(int) - ref).max() <= 1  # weights from a shifted origin


def test_resize_into_does_not_depend_on_the_pool_size():
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    from annai.spotlight import _raw_bytes
    from annai.stage import resize_into
    rng = np.random.default_rng(2)
    img = Image.fromarray(rng.integers(0, 256, (720, 1280, 3), dtype=np.uint8))
    for size in [(720, 404), (960, 540), (1920, 1080)]:
        outs = []
        for workers in (1, 2, 8):
            dst = np.empty((size[1], size[0], 3), np.uint8)
            with ThreadPoolExecutor(workers) as pool:
                resize_into(img, (0.0, 0.0, 1280.0, 720.0), dst, _raw_bytes, pool)
            outs.append(dst)
        assert all(np.array_equal(outs[0], o) for o in outs[1:]), size


def test_resize_into_waits_for_every_strip_before_raising():
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    from annai.stage import resize_into
    done = []

    def raw(part):
        done.append(part.height)
        if len(done) == 1:
            raise RuntimeError("boom")
        import time
        time.sleep(0.02)
        return part.tobytes()

    img = Image.new("RGB", (1280, 720))
    dst = np.empty((540, 960, 3), np.uint8)
    with ThreadPoolExecutor(8) as pool:
        with pytest.raises(RuntimeError, match="boom"):
            resize_into(img, (0.0, 0.0, 1280.0, 720.0), dst, raw, pool)
        assert len(done) == 8  # all strips ran to the end before the error surfaced

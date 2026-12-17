import math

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


# --- the browser-window frame (Task 10) ------------------------------------------------------

import html as _html  # noqa: E402

from annai.settings import FrameLook  # noqa: E402
from annai.stage import frame_html, url_segments  # noqa: E402


def framed(**frame):
    return resolve({"output": {"size": "1080p"}, "style.frame": frame})


def test_layout_browser_window_at_ui_scale_1_5():
    geo = layout(framed(window="browser"), VP, 1)
    assert geo.u == 1.5 and geo.canvas == (1920, 1080)
    assert geo.bar == 60 and geo.radius == 18
    # padding 48 * 1.5 = 72: room 1776 x (1080 - 144 - 60 = 876); k = 876 / 720
    assert geo.content == (181, 132, 1558, 876)
    assert geo.window == (181, 72, 1558, 936)
    assert not geo.passthrough


def test_layout_plain_window_has_no_bar_and_padding_alone_is_staged():
    geo = layout(framed(window="plain", padding=0, radius=0), VP, 1)
    assert geo.bar == 0 and geo.radius == 0 and geo.window == geo.content == (0, 0, 1920, 1080)
    pad = layout(resolve({"style.frame": {"padding": 20}}), VP, 1)
    assert pad.canvas == VP and pad.window is None and pad.radius == 0
    assert pad.content == (36, 20, 1208, 680) and not pad.passthrough  # 1240 x 680 room
    assert layout(DEFAULT_SETTINGS, VP, 1).passthrough


def test_layout_padding_without_room_is_an_error():
    with pytest.raises(ValueError, match="padding"):
        layout(resolve({"style.frame": {"padding": 400}}), (640, 360), 1)


def _scenario(tmp_path, scenes, base_url="https://app.example.com/base/", **frame):
    import yaml

    from annai.models import load_scenario
    (tmp_path / "shot.png").write_bytes(b"")
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"base_url": base_url, "scenes": scenes,
                                    **({"style": {"frame": frame}} if frame else {})}))
    return load_scenario(path)


def _tl(steps, start=1.0):
    return Timeline(viewport=VP, start=start, end=9.0, steps=steps, captions=[], cursor=[],
                    clicks=[], highlights=[])


def test_url_segments_follow_go_steps(tmp_path):
    sc = _scenario(tmp_path, {
        "a": {"start": "/home", "steps": [{"click": "#x"}, {"go": "/list?q=1"},
                                          {"go": "http://other.test/p"}]},
        "b": {"steps": [{"click": "#x"}, {"go": "/late"}]},
        "c": {"still": "shot.png"}})
    tl = _tl([(1, 1.2), (2, 2.5), (3, 4.0)])
    assert url_segments(sc, "a", tl) == [(0.0, "app.example.com/base/home"),
                                         (1.5, "app.example.com/base/list?q=1"),
                                         (3.0, "other.test/p")]
    assert url_segments(sc, "b", _tl([(1, 1.0), (2, 3.25)])) == [
        (0.0, None), (2.25, "app.example.com/base/late")]
    assert url_segments(sc, "c", None) == [(0.0, "shot.png")]


def test_url_segments_go_at_the_start_replaces_the_first_entry(tmp_path):
    sc = _scenario(tmp_path, {"a": {"steps": [{"go": "/first"}, {"click": "#x"}]}})
    assert url_segments(sc, "a", _tl([(1, 0.9), (2, 1.5)])) == [
        (0.0, "app.example.com/base/first")]


def test_url_segments_fixed_text_or_hidden(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    scenes = {"a": {"start": "/home", "steps": [{"go": "/b"}]}}
    sc = _scenario(tmp_path / "x", scenes, url="taskboard.app")
    assert url_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, "taskboard.app")]
    sc = _scenario(tmp_path / "y", scenes, url=False)
    assert url_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, None)]


def test_frame_html_escapes_and_loads_nothing_external(tmp_path):
    look = replace_frame(window="browser", title='<b>"T"&</b>', theme="dark")
    geo = layout(framed(window="browser"), VP, 1)
    page = frame_html(geo, look.frame, '<script>alert(1)</script>?a=1&b=2')
    assert "<b>" not in page and "<script>" not in page
    assert _html.escape('<b>"T"&</b>') in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;?a=1&amp;b=2" in page
    for bad in ("http:", "https:", "url(//", "@import"):
        assert bad not in page
    assert "{{" not in page
    # geometry in CSS px (canvas px / u)
    assert "width: 1280px" in page.replace("1280.0000px", "1280px")
    # an image background is inlined
    from PIL import Image
    Image.new("RGB", (4, 4), (10, 20, 30)).save(tmp_path / "bg.png")
    look2 = replace_frame(window="browser", background=tmp_path / "bg.png")
    page2 = frame_html(geo, look2.frame, None)
    assert "data:image/png;base64," in page2 and str(tmp_path) not in page2


def test_frame_html_sanitizes_values_set_in_code():
    geo = layout(framed(window="browser"), VP, 1)
    look = FrameLook(window="browser", background="red;}</style><script>x()</script>",
                     theme="dark")
    page = frame_html(geo, look, None)
    assert "<script>" not in page and "x()" not in page


def test_frame_html_url_false_hides_the_field():
    geo = layout(framed(window="browser"), VP, 1)
    assert 'id="url"' in frame_html(geo, FrameLook(window="browser"), None)
    assert 'id="url"' not in frame_html(geo, FrameLook(window="browser", url=False), None)


def replace_frame(**frame):
    from dataclasses import replace
    return replace(DEFAULT_SETTINGS, frame=FrameLook(**frame))


def test_stage_frame_puts_the_page_in_the_window_and_rounds_its_corners():
    geo = layout(framed(window="browser", radius=20), VP, 1)
    x, y, w, h = geo.content
    r = geo.radius
    assert r == 30
    bg = black(geo)
    bg[...] = (0, 0, 200)
    wx, wy, ww, wh = geo.window
    bg[wy:wy + geo.bar, wx:wx + ww] = (50, 50, 50)  # the title bar
    # (the PNG paints the content rect black inside the rounded window only: its corners
    # outside the radius show the background, as here)
    out = Stage(geo, [(0.0, bg)], OverlayPlan()).frame(red_page(), 0.0)
    assert tuple(out[y + h // 2, x + w // 2]) == (255, 0, 0)  # the page inside the window
    assert tuple(out[y + 1, x + 1]) == (255, 0, 0)  # top corners: under the bar, square
    assert tuple(out[y + h - 1, x]) == (0, 0, 200)  # bottom corners: the background
    assert tuple(out[y + h - 1, x + w - 1]) == (0, 0, 200)
    assert tuple(out[y + h - 1, x + w // 2]) == (255, 0, 0)  # the bottom edge between them
    assert tuple(out[y + h - r, x + r]) == (255, 0, 0)
    assert tuple(out[wy + 5, wx + ww // 2]) == (50, 50, 50)  # the bar
    assert tuple(out[5, 5]) == (0, 0, 200)


def test_stage_plain_window_rounds_all_four_corners():
    geo = layout(framed(window="plain"), VP, 1)
    x, y, w, h = geo.content
    bg = black(geo)
    bg[...] = (0, 200, 0)
    out = Stage(geo, [(0.0, bg)], OverlayPlan()).frame(red_page(), 0.0)
    for cy, cx in ((y, x), (y, x + w - 1), (y + h - 1, x), (y + h - 1, x + w - 1)):
        assert tuple(out[cy, cx]) == (0, 200, 0)
    assert tuple(out[y + h // 2, x]) == (255, 0, 0)


def test_url_segments_hide_credentials(tmp_path):
    sc = _scenario(tmp_path, {"a": {"start": "/", "steps": [
        {"go": "/login?token=abc#top"}, {"go": "https://bob:hunter2@other.test:8443/x?y=1"}]}},
        base_url="https://demo:s3cret@staging.example.com/")
    segs = url_segments(sc, "a", _tl([(1, 2.0), (2, 3.0)]))
    assert segs == [(0.0, "staging.example.com/"),
                    (1.0, "staging.example.com/login?token=abc#top"),
                    (2.0, "other.test:8443/x?y=1")]
    assert not any("s3cret" in t or "hunter2" in t or "@" in t for _, t in segs)


def test_corner_patches_equal_the_full_size_mask():
    from annai.spotlight import box_mask
    for frame in ({"window": "plain"}, {"window": "plain", "radius": 7},
                  {"window": "plain", "radius": 40}):
        geo = layout(framed(**frame), VP, 1)
        x, y, w, h = geo.content
        r = geo.radius
        full = np.asarray(box_mask(w, h, r))
        patches = Stage._corner_patches(geo)
        assert len(patches) == 4
        for ry, rx, by, bx, a, rest in patches:
            assert np.array_equal(a[..., 0], full[ry, rx])
            assert np.array_equal(rest[..., 0], 255 - full[ry, rx].astype(np.uint16))
            assert (by.start, bx.start) == (y + ry.start, x + rx.start)


# --- zoom and pan through the camera (Task 13) -----------------------------------------------

from annai.models import Scene, Step  # noqa: E402
from annai.stage import map_point  # noqa: E402


def gradient_page(size=VP):
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    return np.stack([(xx * 255 // w), (yy * 255 // h), (xx + yy) % 256], axis=2).astype(np.uint8)


def test_map_point_maps_page_px_into_the_content_rect():
    geo = layout(at(size="1920x720"), VP, 1)  # content (320, 0, 1280, 720)
    assert map_point((0.0, 0.0, 1280.0, 720.0), geo, 640, 360) == (960, 360)
    # zoom 2 on the top-left quarter: page (320, 180) is the content's centre
    assert map_point((0.0, 0.0, 640.0, 360.0), geo, 320, 180) == (960, 360)
    x, y = map_point((100.5, 50.25, 640.0, 360.0), geo, 100.5, 50.25)
    assert (x, y) == (320, 0)


def test_stage_crops_the_camera_rect_with_a_float_box(monkeypatch):
    from PIL import Image

    import annai.stage as stage_mod
    geo = layout(at(size="1080p"), VP, 1)
    rect = (100.5, 50.25, 640.0, 360.0)
    rects = np.array([rect] * 10)
    page = gradient_page()
    boxes = []
    real = stage_mod.resize_into
    monkeypatch.setattr(stage_mod, "resize_into",
                        lambda img, box, *a, **k: (boxes.append(box), real(img, box, *a, **k)))
    out = Stage(geo, [(0.0, black(geo))], OverlayPlan(), rects).frame(page, 0.2)
    assert boxes == [(100.5, 50.25, 740.5, 410.25)]  # never rounded
    ref = np.asarray(Image.fromarray(page).resize((1920, 1080), Image.BILINEAR,
                                                  box=boxes[0])).astype(int)
    assert np.abs(out.astype(int) - ref).max() <= 1


def test_stage_picks_the_rect_of_the_nearest_frame():
    geo = layout(at(size="1080p"), VP, 1)
    rects = np.array([(0.0, 0.0, 1280.0, 720.0)] * 5 + [(640.0, 360.0, 640.0, 360.0)] * 5)
    stage = Stage(geo, [(0.0, black(geo))], OverlayPlan(), rects)
    page = red_page()
    page[360:, 640:] = (0, 0, 255)  # the bottom-right quarter is blue
    assert tuple(stage.frame(page, 0.0)[100, 100]) == (255, 0, 0)
    assert tuple(stage.frame(page, 0.3)[100, 100]) == (0, 0, 255)  # frame 8: zoomed in
    assert tuple(stage.frame(page, 99.0)[100, 100]) == (0, 0, 255)  # clamped to the last


def test_stage_full_page_rect_at_page_size_is_a_plain_copy(monkeypatch):
    import annai.stage as stage_mod
    geo = layout(at(scale=2), VP, 2)
    assert geo.passthrough
    monkeypatch.setattr(stage_mod, "resize_into", lambda *a, **k: pytest.fail("resized"))
    page = gradient_page((2560, 1440))
    rects = np.array([(0.0, 0.0, 2560.0, 1440.0)] * 3)
    out = Stage(geo, [(0.0, black(geo))], OverlayPlan(), rects).frame(page, 0.04)
    assert np.array_equal(out, page)


def test_stage_zoom_at_page_size_resizes():
    geo = layout(DEFAULT_SETTINGS, VP, 1)
    rects = np.array([(0.0, 0.0, 640.0, 360.0)])
    page = red_page()
    page[:360, :640] = (0, 255, 0)  # top-left quarter green
    out = Stage(geo, [(0.0, black(geo))], OverlayPlan(), rects).frame(page, 0.0)
    assert out.shape == (720, 1280, 3)
    assert tuple(out[700, 1260]) == (0, 255, 0)  # the quarter fills the frame


def test_scene_plan_returns_camera_rects_for_zoom():
    look = resolve({"style.zoom": {"auto": True}})
    geo = layout(look, VP, 1)
    tl = Timeline(viewport=VP, start=0.0, end=2.0, steps=[(1, 0.2)], captions=[],
                  cursor=[(0.1, 200.0, 100.0)], clicks=[(0.5, 200.0, 100.0)], highlights=[])
    sc = Scene(steps=[Step(verb="click")])
    plan, rects = scene_plan(tl, sc, [], look, (0, 0, 255), geo)
    assert rects is not None and rects.shape == (50, 4)
    assert rects[0, 2] == 1280 and rects[-1, 2] == pytest.approx(1280 / 1.8)
    # no zoom settings, or no scene: no camera
    assert scene_plan(tl, sc, [], DEFAULT_SETTINGS, (0, 0, 255), geo)[1] is None
    assert scene_plan(tl, None, [], look, (0, 0, 255), geo)[1] is None


def test_scene_plan_rects_are_in_page_px_at_scale_two():
    look = resolve({"output": {"scale": 2}, "style.zoom": {"auto": True}})
    geo = layout(look, VP, 2)
    tl = Timeline(viewport=VP, start=0.0, end=2.0, steps=[(1, 0.2)], captions=[], scale=2,
                  cursor=[], clicks=[(0.5, 1200.0, 700.0)], highlights=[])
    sc = Scene(steps=[Step(verb="click")])
    _, rects = scene_plan(tl, sc, [], look, (0, 0, 255), geo)
    x, y, w, h = rects[-1]
    assert (w, h) == pytest.approx((2560 / 1.8, 1440 / 1.8))
    assert (x + w, y + h) == pytest.approx((2560, 1440))  # clamped at the bottom-right corner


# --- device and mail windows (Task 4 of devices) ---------------------------------------------

from annai.stage import BAR, BEZEL, BODY_RADIUS, DEVICE_WINDOWS, MAIL_HEADER, draws_frame  # noqa: E402


def phone_look(size="1080p", aspect=None, window="phone"):
    output = {"size": size} if aspect is None else {"size": size, "aspect": aspect}
    return resolve({"output": output, "style.frame": {"window": window}})


def bezel_of(geo):
    return geo.content[0] - geo.window[0]


def bezel_ratio(geo):
    """The bezel over the screen's short side, and the body radius over the body's short side."""
    x, y, w, h = geo.content
    bw, bh = geo.window[2:]
    screen_h = h + geo.bar
    return bezel_of(geo) / min(w, screen_h), (geo.radius + bezel_of(geo)) / min(bw, bh)


def test_device_constants():
    assert BEZEL == {"phone": 0.025, "tablet": 0.035}
    assert BODY_RADIUS == {"phone": 0.10, "tablet": 0.07}
    assert DEVICE_WINDOWS == ("phone", "tablet") and MAIL_HEADER == 96
    from annai.stage import CAMERA, TOUCH_MAIL_HEADER
    assert CAMERA == 0.4 and TOUCH_MAIL_HEADER == 64


def test_layout_phone_in_a_1080p_canvas():
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "phone"}})
    geo = layout(look, (1280, 720), 1, screen=(390, 844))
    (x, y, w, h), (bx, by, bw, bh) = geo.content, geo.window
    bezel = x - bx
    assert geo.device == "phone" and geo.bar == 0 and geo.page == (390, 844) and geo.u == 1.5
    assert geo.canvas == (1920, 1080) and geo.passthrough is False
    assert w % 2 == h % 2 == 0 and bw == w + 2 * bezel and bh == h + 2 * bezel and y - by == bezel
    assert bh <= 1080 - 2 * 72 and abs(bx - (1920 - bx - bw)) <= 1  # padding 48 * u, centred
    assert abs(w / h - 390 / 844) < 2 / h
    assert geo.radius == round(0.10 * bw) - bezel
    # by hand: room 1776x936, f = 936 / (844 + 19.5) = 1.084 -> a 422x914 screen, bezel
    # round(9.75 * f) = 11, a 444x936 body (the body's height fills the room), radius
    # round(0.10 * 444) - 11 = 33
    assert (bezel, w, h, bw, bh) == (11, 422, 914, 444, 936) and geo.radius == 33


def test_status_bar_clears_the_rounded_screen_corners():
    # the clock's text box (font 0.5 * bar, left pad 0.05 * screen width) and the glyphs' box
    # (0.42 * bar high, same right pad) must lie inside the screen's corner arc
    cases = (("phone", (390, 844), 28), ("tablet", (820, 1180), 24), ("tablet", (1180, 820), 24))
    for device, screen, bar in cases:
        geo = layout(phone_look(window=device), (1280, 720), 1, screen=screen,
                     strips=(("status", bar), ("address", 44)))
        w, r = geo.content[2], geo.radius
        sbar = geo.strips[0][1]  # the status strip in canvas px
        pad = 0.05 * w
        for height in (0.5 * sbar, 0.42 * sbar):
            top = (sbar - height) / 2
            assert math.hypot(max(0, r - pad), max(0, r - top)) <= r, (device, screen, r, pad, top)


def test_layout_device_proportions_ignore_u():
    a = layout(phone_look("1080p"), (1280, 720), 1, screen=(390, 844))
    b = layout(phone_look("1080p"), (1920, 1080), 1, screen=(390, 844))
    assert a.u != b.u
    # padding is 48 * u, so compare the bezel and radius ratios, not the rects
    for ra, rb in zip(bezel_ratio(a), bezel_ratio(b)):
        assert ra == pytest.approx(rb, abs=0.01)
    assert bezel_ratio(a)[0] == pytest.approx(0.025, abs=0.01)
    assert bezel_ratio(a)[1] == pytest.approx(0.10, abs=0.01)


def test_layout_tablet_portrait_and_landscape():
    tall = layout(phone_look(window="tablet"), (1280, 720), 1, screen=(820, 1180))
    wide = layout(phone_look(window="tablet"), (1280, 720), 1, screen=(1180, 820))
    for geo, (sw, sh) in ((tall, (820, 1180)), (wide, (1180, 820))):
        x, y, w, h = geo.content
        assert geo.device == "tablet" and geo.page == (sw, sh)
        assert (h > w) == (sh > sw) and abs(w / h - sw / sh) < 2 / min(w, h)
        assert bezel_of(geo) / min(w, h) == pytest.approx(0.035, abs=0.01)
        bx, by, bw, bh = geo.window
        assert bx >= 72 and by >= 72 and bx + bw <= 1920 - 72 and by + bh <= 1080 - 72
        assert geo.radius == round(0.07 * min(bw, bh)) - bezel_of(geo)


def test_layout_device_in_a_portrait_canvas():
    geo = layout(phone_look("1080p", aspect="9:16"), (1280, 720), 1, screen=(390, 844))
    assert geo.canvas == (1080, 1920)
    pad = round(48 * geo.u)
    bx, by, bw, bh = geo.window
    assert bx >= pad and by >= pad and bx + bw <= 1080 - pad and by + bh <= 1920 - pad
    assert abs(bx - (1080 - bx - bw)) <= 1 and abs(by - (1920 - by - bh)) <= 1
    # the phone is tall: the height is what limits it
    assert bh >= 1920 - 2 * pad - 2


@pytest.mark.parametrize("screen", [(3000, 400), (400, 3000), (2, 2)])
def test_layout_device_extreme_images(screen):
    geo = layout(phone_look("1080p"), (1280, 720), 1, screen=screen)
    x, y, w, h = geo.content
    assert w >= 2 and h >= 2 and w % 2 == h % 2 == 0
    bx, by, bw, bh = geo.window
    assert 0 <= bx and 0 <= by and bx + bw <= 1920 and by + bh <= 1080
    assert geo.radius >= 0


def test_layout_device_scale_two_and_header_strip():
    geo = layout(phone_look("1080p"), (1280, 720), 2, screen=(390, 844), strips=(("mail", 64),))
    x, y, w, h = geo.content
    assert geo.page == (780, 1560) and geo.bar == round(64 * (h + geo.bar) / 844)
    assert y == geo.window[1] + (x - geo.window[0]) + geo.bar
    assert geo.bar > 0 and geo.strips == (("mail", geo.bar),)


@pytest.mark.parametrize("window, screen, status", [("phone", (390, 844), 28),
                                                    ("tablet", (820, 1180), 24),
                                                    ("tablet", (1180, 820), 24)])
@pytest.mark.parametrize("scale", [1, 2])
def test_layout_device_stacks_its_top_strips(window, screen, status, scale):
    look = phone_look("1080p", window=window)
    for strips in ((("status", status), ("address", 44)), (("status", status), ("mail", 64)),
                   (("status", status),)):
        geo = layout(look, (1280, 720), scale, screen=screen, strips=strips)
        x, y, w, h = geo.content
        css = sum(px for _, px in strips)
        assert geo.page == (screen[0] * scale, (screen[1] - css) * scale)
        assert [k for k, _ in geo.strips] == [k for k, _ in strips]
        assert sum(px for _, px in geo.strips) == geo.bar
        screen_h = h + geo.bar
        assert geo.bar == round(css * screen_h / screen[1])
        # each strip's edge is the CSS edge scaled to the screen, rounded
        for (_, c), (_, got) in zip(strips, geo.strips):
            assert abs(got - c * screen_h / screen[1]) <= 1
        assert y == geo.window[1] + (x - geo.window[0]) + geo.bar
        # the screen itself is where it is without strips
        bare = layout(look, (1280, 720), scale, screen=screen)
        assert bare.window == geo.window and bare.content[1] == y - geo.bar
        assert bare.content[3] == screen_h


def test_layout_device_needs_a_screen_and_room():
    with pytest.raises(ValueError):
        layout(phone_look("1080p"), (1280, 720), 1)
    look = resolve({"output": {"size": "1080p"},
                    "style.frame": {"window": "phone", "padding": 400}})
    with pytest.raises(ValueError, match="leaves no room"):
        layout(look, (1280, 720), 1, screen=(390, 844))


def test_layout_ignores_screen_for_desktop_windows():
    for window in ("none", "browser", "plain"):
        look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": window}})
        geo = layout(look, VP, 1)
        assert layout(look, VP, 1, screen=(390, 844), strips=(("mail", 64),)) == geo
        assert geo.device is None


def test_layout_mail_window():
    look = resolve({"style.frame": {"window": "mail"}})
    geo = layout(look, (1280, 720), 1)
    assert geo.bar == BAR + MAIL_HEADER and geo.page == (1280, 720) and geo.radius == 12
    assert geo.device is None and geo.passthrough is False
    browser = layout(resolve({"style.frame": {"window": "browser"}}), (1280, 720), 1)
    assert geo.window[2] <= browser.window[2] and geo.content[3] < browser.content[3]
    x, y, w, h = geo.content
    assert y == geo.window[1] + geo.bar and h + geo.bar == geo.window[3]


def test_mail_header_height_fits_its_lines():
    from annai.stage import MAIL_GAP, MAIL_LINE, MAIL_PAD_BOTTOM, MAIL_PAD_TOP, mail_header_height
    pad = MAIL_PAD_TOP + MAIL_PAD_BOTTOM
    assert mail_header_height({"from": "a", "to": "b", "date": "c", "subject": "s"}) == MAIL_HEADER
    assert mail_header_height({"from": "a", "date": "c"}) == pad + 2 * MAIL_LINE + MAIL_GAP
    assert mail_header_height({"to": "b"}) == pad + MAIL_LINE
    assert mail_header_height({"subject": "s", "from": ""}) == 0
    look = resolve({"style.frame": {"window": "mail"}})
    short = layout(look, (1280, 720), 1, mail_header=44)
    assert short.bar == BAR + 44 and short.content[3] > layout(look, (1280, 720), 1).content[3]


def test_draws_frame_for_device_and_mail_windows(monkeypatch):
    import annai.stage as stage

    def boom(*a, **k):
        raise AssertionError("layout called")

    for window in ("phone", "tablet", "mail"):
        look = resolve({"style.frame": {"window": window}})
        monkeypatch.setattr(stage, "layout", boom)
        assert draws_frame(look, VP) is True
        monkeypatch.undo()
    assert draws_frame(DEFAULT_SETTINGS, VP) is False


def test_stage_rounds_all_four_screen_corners():
    geo = layout(phone_look("1080p"), (1280, 720), 1, screen=(390, 844))
    x, y, w, h = geo.content
    assert geo.radius > 0
    bg = black(geo)
    bg[...] = (255, 0, 0)
    white = np.full((844, 390, 3), 255, np.uint8)
    out = Stage(geo, [(0.0, bg)], OverlayPlan()).frame(white, 0.0)
    for cy, cx in ((y, x), (y, x + w - 1), (y + h - 1, x), (y + h - 1, x + w - 1)):
        assert tuple(out[cy, cx]) == (255, 0, 0)
    assert tuple(out[y + h // 2, x + w // 2]) == (255, 255, 255)
    assert tuple(out[y, x + w // 2]) == (255, 255, 255)


def test_layout_device_body_stays_inside_the_canvas_at_padding_0():
    # the even rounding of the screen plus a rounded bezel used to overshoot by 1 px:
    # screen 2x156 gave a body at (952, -1, 16, 1082)
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "phone", "padding": 0}})
    geo = layout(look, (1280, 720), 1, screen=(2, 156))
    bx, by, bw, bh = geo.window
    assert by >= 0 and by + bh <= 1080
    for window in DEVICE_WINDOWS:
        for aspect in (None, "9:16"):
            output = {"size": "1080p"} if aspect is None else {"size": "1080p", "aspect": aspect}
            for padding in (0, 48):
                look = resolve({"output": output,
                                "style.frame": {"window": window, "padding": padding}})
                pad = round(padding * look_u(look))
                for sw in range(2, 400, 7):
                    for sh in range(2, 1200, 13):
                        geo = layout(look, (1280, 720), 1, screen=(sw, sh))
                        bx, by, bw, bh = geo.window
                        cw, ch = geo.canvas
                        assert pad <= bx and pad <= by, (window, padding, sw, sh, geo.window)
                        assert bx + bw <= cw - pad and by + bh <= ch - pad, \
                            (window, padding, sw, sh, geo.window)


def look_u(look):
    return layout(resolve({"output": {"size": look.output.size, "aspect": look.output.aspect}}),
                  (1280, 720), 1).u


def test_layout_device_strips_must_be_shorter_than_the_screen():
    for strips in ((("mail", 844),), (("status", 800), ("mail", 100)), (("mail", -1),)):
        with pytest.raises(ValueError, match="top bars"):
            layout(phone_look("1080p"), (1280, 720), 1, screen=(390, 844), strips=strips)
    geo = layout(phone_look("1080p"), (1280, 720), 1, screen=(390, 844),
                 strips=(("status", 28), ("mail", 815)))
    assert geo.page == (390, 1) and geo.content[3] >= 1


# --- device and mail frame pages (Task 5 of devices) -----------------------------------------

from annai.stage import (  # noqa: E402
    CAMERA, TOUCH_MAIL_HEADER, _css_px, device_html, frame_asset, mail_html,
)


def header_geo(window="phone"):
    return layout(phone_look("1080p", window=window), (1280, 720), 1, screen=(390, 844),
                  strips=(("mail", TOUCH_MAIL_HEADER),))


def mail_geo():
    return layout(framed(window="mail"), VP, 1)


def _loads_nothing(page):
    assert "{{" not in page and "http" not in page and "src=" not in page
    for bad in ("url(//", "@import", "<script"):
        assert bad not in page


def test_device_html_draws_body_screen_and_camera_and_loads_nothing():
    look = phone_look("1080p")
    geo = layout(look, (1280, 720), 1, screen=(390, 844))
    page = device_html(geo, look.frame)
    _loads_nothing(page)
    u = geo.u
    bx, by, bw, bh = geo.window
    x, y, w, h = geo.content
    bezel = x - bx
    assert f"left: {_css_px(bx / u)}" in page and "#e4e5ea" in page and "#9a9ca5" in page
    assert f"width: {_css_px(bw / u)}; height: {_css_px(bh / u)}" in page
    assert f"border-radius: {_css_px((bezel + geo.radius) / u)}" in page  # the body
    assert f"left: {_css_px(x / u)}; top: {_css_px((y - geo.bar) / u)}" in page  # the screen
    assert f"border-radius: {_css_px(geo.radius / u)}" in page
    dot = max(2, round(CAMERA * bezel))
    assert f"width: {_css_px(dot / u)}; height: {_css_px(dot / u)}" in page
    # centred on the top bezel
    assert f"left: {_css_px((bx + bw / 2 - dot / 2) / u)}" in page
    assert f"top: {_css_px((by + bezel / 2 - dot / 2) / u)}" in page
    assert f"0 {_css_px(0.02 * bh / u)} {_css_px(0.05 * bh / u)} rgba(0,0,0,.45)" in page
    assert 'id="strip"' not in page  # no email header
    assert "box-shadow: 0 0 0 1px rgba(0,0,0,.12)" in page  # the light theme's rim
    assert "background: #64748b" in page  # the window's default background


def test_device_html_status_bar_is_inset_past_the_screens_rounded_corners():
    import re
    for device, screen in (("phone", (390, 844)), ("tablet", (820, 1180))):
        look = phone_look("1080p")
        geo = layout(look, (1280, 720), 1, screen=screen)
        page = device_html(geo, look.frame, {"subject": "s"})
        css = lambda sel: float(re.search(sel + r" \{[^}]*?padding: 0 ([\d.]+)px", page).group(1))
        radius, old = geo.radius / geo.u, 0.05 * geo.content[2] / geo.u
        assert css("#status") >= radius - 0.01, device  # clock and glyphs clear the corner curve
        assert css("#status") >= old - 0.01, device
        assert css("#strip") == pytest.approx(old, abs=0.01), device  # unchanged


def test_device_html_dark_theme_no_shadow_and_safe_values():
    from dataclasses import replace
    look = phone_look("1080p")
    geo = layout(look, (1280, 720), 1, screen=(390, 844))
    page = device_html(geo, replace(look.frame, theme="dark", shadow=False))
    assert "#1b1b1f" in page and "#3a3a40" in page and "#e4e5ea" not in page
    assert "rgba(0,0,0,.45)" not in page and "box-shadow: none" in page
    assert "box-shadow: 0 0 0 1px rgba(255,255,255,.18)" in page  # the dark theme's rim, kept
    bad = FrameLook(window="phone", background="red;}</style><script>x()</script>")
    page = device_html(geo, bad)
    assert "<script>" not in page and "x()" not in page and "background: #000" in page


def test_device_html_email_strip_escapes_and_joins_sender_and_date():
    look = phone_look("1080p").frame
    geo = header_geo()
    page = device_html(geo, look, {"subject": "<b>3 due</b>",
                                   "from": "Taskboard <noreply@t.app>", "date": "Mon 8:02 AM"})
    _loads_nothing(page)
    assert "&lt;b&gt;3 due&lt;/b&gt;" in page and "Taskboard · Mon 8:02 AM" in page
    assert "noreply@t.app" not in page and "<b>3 due" not in page
    assert 'id="strip"' in page and f"height: {_css_px(geo.bar / geo.u)}" in page
    # no display name: the address; a missing key is not shown
    page = device_html(geo, look, {"from": "noreply@t.app"})
    assert "noreply@t.app" in page and " · " not in page and 'id="subject"' not in page
    page = device_html(geo, look, {"date": "Mon & Tue"})
    assert "Mon &amp; Tue" in page and " · " not in page


def test_mail_html_title_and_header_lines():
    look = framed(window="mail").frame
    geo = mail_geo()
    page = mail_html(geo, look, {"subject": "Overdue", "from": "Taskboard <n@t.app>",
                                 "date": "Mon"})
    _loads_nothing(page)
    assert "Overdue" in page and "<b>Taskboard</b>" in page and "&lt;n@t.app&gt;" in page
    assert "Date:" in page and "To:" not in page and "#ff5f57" not in page  # no traffic lights
    assert 'id="url"' not in page
    u = geo.u
    assert f"height: {_css_px(round(40 * u) / u)}" in page  # the title bar
    assert f"height: {_css_px((geo.bar - round(40 * u)) / u)}" in page  # the header block
    assert f"border-radius: {_css_px(geo.radius / u)}" in page
    assert "0 24px 64px rgba(0,0,0,.45)" in page


def test_mail_html_address_only_escapes_and_drops_missing_lines():
    look = framed(window="mail", theme="dark").frame
    page = mail_html(mail_geo(), look, {"from": "n@t.app", "to": "<sam@x.io>",
                                        "subject": "<i>x</i>"})
    assert "<b>n@t.app</b>" in page and "To:" in page and "&lt;sam@x.io&gt;" in page
    assert "&lt;i&gt;x&lt;/i&gt;" in page and "<i>x" not in page
    assert "Date:" not in page and "#24242b" in page
    page = mail_html(mail_geo(), look, {})
    assert "From:" not in page and "To:" not in page and "Date:" not in page
    page = mail_html(mail_geo(), look, {"from": 'Sam "<b>" <s@x.io>'})
    assert '"<b>"' not in page and "&lt;b&gt;" in page and "&lt;s@x.io&gt;" in page


def test_frame_asset_by_window():
    assert frame_asset(phone_look(), VP) == "device.html"
    assert frame_asset(phone_look(window="tablet"), VP) == "device.html"
    assert frame_asset(framed(window="mail"), VP) == "mail.html"
    assert frame_asset(framed(window="browser"), VP) == "frame.html"
    assert frame_asset(framed(window="plain"), VP) == "frame.html"
    assert frame_asset(framed(padding=20, background="#334155"), VP) == "frame.html"
    assert frame_asset(DEFAULT_SETTINGS, VP) is None
    assert frame_asset(resolve({"style.frame": {"padding": 20}}), VP) is None


# --- frame.host ------------------------------------------------------------------------------

from annai.stage import _shown_url  # noqa: E402


@pytest.mark.parametrize("path, expected", [
    ("/tasks.html?x=1#top", "taskboard.app/tasks.html?x=1#top"),
    ("http://LOCALHOST:8765/a", "taskboard.app/a"),
    ("http://localhost:9999/a", "localhost:9999/a"),          # another port: unchanged
    ("https://example.com/b", "example.com/b"),               # another host: unchanged
    ("http://u:p@localhost:8765/c", "taskboard.app/c"),       # credentials still dropped
])
def test_shown_url_replaces_the_base_host(path, expected):
    assert _shown_url("http://localhost:8765", path, "taskboard.app") == expected


@pytest.mark.parametrize("base, path, expected", [
    ("http://localhost", "http://localhost:80/a", "taskboard.app/a"),     # default port
    ("http://localhost:80", "http://localhost/a", "taskboard.app/a"),
    ("http://localhost:80", "/a", "taskboard.app/a"),
    ("https://localhost", "https://localhost:443/a", "taskboard.app/a"),
    ("https://localhost", "http://localhost/a", "localhost/a"),           # 80 is not 443
    ("http://localhost", "http://localhost:8080/a", "localhost:8080/a"),
    ("http://[::1]:8765", "/a", "taskboard.app/a"),                        # IPv6
    ("http://[::1]:8765", "http://[::1]:9999/a", "[::1]:9999/a"),
    ("http://[::1]", "http://[::1]:80/a", "taskboard.app/a"),
    ("http://localhost:8765/app", "/tasks.html", "taskboard.app/app/tasks.html"),  # prefix
    ("http://localhost:8765/app/", "http://localhost:8765/x", "taskboard.app/x"),
])
def test_shown_url_host_alias_default_ports_ipv6_and_prefix(base, path, expected):
    """A missing port is the scheme's default when comparing; only host:port is replaced,
    a base_url path prefix stays in the shown path."""
    assert _shown_url(base, path, "taskboard.app") == expected


def test_shown_url_without_host_is_unchanged():
    assert _shown_url("http://localhost:8765", "/tasks.html") == "localhost:8765/tasks.html"


def test_url_segments_use_frame_host_and_fixed_text_wins(tmp_path):
    scenes = {"a": {"start": "/tasks.html", "steps": [{"go": "/b"}]}}
    kw = dict(base_url="http://localhost:8765", window="browser")
    sc = _scenario(tmp_path, scenes, host="taskboard.app", **kw)
    assert url_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, "taskboard.app/tasks.html"),
                                                      (1.0, "taskboard.app/b")]
    sc = _scenario(tmp_path, scenes, host="taskboard.app", url="Taskboard", **kw)
    assert url_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, "Taskboard")]
    sc = _scenario(tmp_path, scenes, host="taskboard.app", url=False, **kw)
    assert url_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, None)]


def test_frame_host_from_a_base_and_per_language(tmp_path):
    import yaml

    from annai.models import load_scenario
    (tmp_path / "base.yaml").write_text(yaml.safe_dump({
        "base_url": "http://localhost:8765",
        "style": {"frame": {"window": "browser", "host": "taskboard.app"}}}))
    (tmp_path / "s.yaml").write_text(yaml.safe_dump({
        "extends": "base.yaml", "scenes": {"a": {"start": "/t.html", "steps": [{"go": "/x"}]}}}))
    sc = load_scenario(tmp_path / "s.yaml")
    assert url_segments(sc, "a", _tl([]))[0] == (0.0, "taskboard.app/t.html")
    (tmp_path / "l.yaml").write_text(yaml.safe_dump({
        "base_url": "http://localhost:8765", "languages": ["en-us", "es-us"],
        "style": {"frame": {"window": "browser",
                            "host": {"en-us": "taskboard.app", "es-us": "taskboard.es"}}},
        "scenes": {"a": {"start": "/t.html", "steps": [{"go": "/x"}]}}}))
    for lang, host in (("en-us", "taskboard.app"), ("es-us", "taskboard.es")):
        sc = load_scenario(tmp_path / "l.yaml", lang=lang)
        assert url_segments(sc, "a", _tl([]))[0] == (0.0, f"{host}/t.html")


# --- device status and address bars (Task 10) ------------------------------------------------

from annai.stage import address_segments  # noqa: E402

WEB_STRIPS = (("status", 28), ("address", 44))


def bars_geo(strips=WEB_STRIPS, window="phone", screen=(390, 844)):
    return layout(phone_look("1080p", window=window), (1280, 720), 1, screen=screen,
                  strips=strips)


def test_device_html_draws_the_status_bar_and_an_escaped_host():
    look = phone_look("1080p").frame
    geo = bars_geo()
    page = device_html(geo, look, host='<b>"x"&</b>.app')
    _loads_nothing(page)
    assert 'id="status"' in page and ">9:41<" in page and page.count("<svg") == 4  # + lock
    assert 'id="address"' in page and _html.escape('<b>"x"&</b>.app') in page
    assert "<b>" not in page
    status, address = geo.strips
    u = geo.u
    assert f"top: 0px; height: {_css_px(status[1] / u)}" in page
    assert f"top: {_css_px(status[1] / u)}; height: {_css_px(address[1] / u)}" in page
    assert "rgba(127, 127, 127, .2)" in page  # the pill: the desktop URL field's colour
    assert 'id="strip"' not in page


def test_device_html_status_bar_colours_follow_the_theme():
    from dataclasses import replace
    look = phone_look("1080p").frame
    geo = bars_geo()
    light = device_html(geo, look, host="a.app")
    dark = device_html(geo, replace(look, theme="dark"), host="a.app")
    assert "--status-bg: #e9e9ee; --status-fg: #1c1c22" in light  # dark glyphs, bar colour
    assert "--status-bg: #0b0b0e; --status-fg: #fff" in dark  # white glyphs, near-black


def test_device_html_status_colours_can_be_given():
    from dataclasses import replace
    look = phone_look("1080p").frame
    geo = bars_geo(strips=(("status", 28),))
    given = "--status-bg: #0d8564; --status-fg: #fff"
    assert given in device_html(geo, look, status=("#0d8564", "#fff"))
    assert given in device_html(geo, replace(look, theme="dark"), status=("#0d8564", "#fff"))
    unsafe = device_html(geo, look, status=("red;}</style><b>", "#fff"))
    assert "--status-bg: #e9e9ee; --status-fg: #1c1c22" in unsafe and "<b>" not in unsafe
    assert device_html(geo, look, status=None) == device_html(geo, look)


def test_device_html_status_only_and_mail_strip_under_the_status_bar():
    look = phone_look("1080p").frame
    page = device_html(bars_geo((("status", 28),)), look)
    assert 'id="status"' in page and 'id="address"' not in page and 'id="strip"' not in page
    geo = bars_geo((("status", 28), ("mail", 64)))
    page = device_html(geo, look, {"subject": "Hi"})
    status, mail = geo.strips
    assert 'id="status"' in page and 'id="address"' not in page
    assert (f'id="strip" style="top: {_css_px(status[1] / geo.u)}; '
            f'height: {_css_px(mail[1] / geo.u)}"') in page
    # sizes follow the mail strip, not the whole bar
    assert f"font-size: {_css_px(0.27 * mail[1] / geo.u)}" in page


def test_device_html_without_strips_draws_no_bars():
    look = phone_look("1080p").frame
    page = device_html(bars_geo(()), look)
    assert 'id="status"' not in page and 'id="address"' not in page and "9:41" not in page


def test_address_segments_show_the_host_only(tmp_path):
    scenes = {"a": {"start": "/tasks.html?x=1", "steps": [{"go": "/b#c"}, {"go": "http://o.test/p"},
                                                        {"go": "http://o.test/q"}]}}
    sc = _scenario(tmp_path, scenes, base_url="http://localhost:8765", host="taskboard.app")
    tl = _tl([(1, 2.0), (2, 3.0), (3, 4.0)])
    assert address_segments(sc, "a", tl) == [(0.0, "taskboard.app"), (2.0, "o.test")]
    assert address_segments(sc, "a", None) == [(0.0, "taskboard.app")]
    (tmp_path / "p").mkdir()
    plain = _scenario(tmp_path / "p", scenes, base_url="http://localhost:8765")
    assert address_segments(plain, "a", None) == [(0.0, "localhost:8765")]


def test_address_segments_fixed_text_and_no_start(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    sc = _scenario(tmp_path / "x", {"a": {"start": "/t", "steps": [{"go": "/b"}]}},
                   url="Taskboard / home")
    assert address_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, "Taskboard / home")]
    sc = _scenario(tmp_path / "y", {"a": {"steps": [{"click": "#x"}]}})
    assert address_segments(sc, "a", _tl([(1, 2.0)])) == [(0.0, None)]


# --- captions and frames: beside a phone, clear of the band for other frames ---------------

from annai.render import CAPTION_SHADOW, caption_position  # noqa: E402
from annai.stage import SIDE_BUFFER, caption_band, has_caption  # noqa: E402

PHONE_STRIPS = (("status", 28), ("address", 44))
TABLET_STRIPS = (("status", 24), ("address", 44))
BANDED = ["browser", "mail", "tablet"]


def caption_box(look, geo):
    """The one-line caption box's (top, bottom) on the canvas at ``look``'s size, placed the
    way the overlay places the PNG (``caption_position``)."""
    u = geo.u
    box = (2 * 12 + look.caption.size * 1.25) * u  # caption.html: 12 px padding, 1.25 lines
    shadow = round(CAPTION_SHADOW * u)
    png = (400, round(box) + 2 * shadow)
    x, y = caption_position(png, geo.canvas, position=look.caption.position,
                            margin=look.caption.margin, u=u)
    return y + shadow, y + shadow + round(box)


def _replace_window(look, window):
    from dataclasses import replace
    return replace(look, frame=replace(look.frame, window=window))


def framed_kinds(look, captioned=True):
    """A layout per frame kind: browser window, mail window, phone, tablet."""
    return {
        "browser": layout(look, VP, 1, captioned=captioned),
        "mail": layout(_replace_window(look, "mail"), VP, 1, captioned=captioned),
        "phone": layout(_replace_window(look, "phone"), VP, 1, screen=(390, 844),
                        strips=PHONE_STRIPS, captioned=captioned),
        "tablet": layout(_replace_window(look, "tablet"), VP, 1, screen=(820, 1180),
                         strips=TABLET_STRIPS, captioned=captioned),
    }


@pytest.mark.parametrize("size, margin", [(31, 22), (48, 60), (12, 0)])
@pytest.mark.parametrize("kind", BANDED)
def test_captioned_frame_bottom_sits_above_the_caption_box(kind, size, margin):
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "browser"},
                    "style.caption": {"size": size, "margin": margin}})
    geo = framed_kinds(look)[kind]
    top, _ = caption_box(look, geo)
    x, y, w, h = geo.window
    assert y + h <= top - round(16 * geo.u) + 1  # the gap, give or take rounding
    assert y >= round(look.frame.padding * geo.u)  # the far edge keeps its padding
    assert geo.caption_side == 0  # a centred caption


@pytest.mark.parametrize("kind", BANDED)
def test_captioned_frame_top_sits_below_a_top_caption_box(kind):
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "browser"},
                    "style.caption": {"position": "top"}})
    geo = framed_kinds(look)[kind]
    _, bottom = caption_box(look, geo)
    x, y, w, h = geo.window
    assert y >= bottom + round(16 * geo.u) - 1
    assert y + h <= geo.canvas[1] - round(look.frame.padding * geo.u)


@pytest.mark.parametrize("kind", ["browser", "mail", "phone", "tablet"])
def test_captioned_frame_in_a_portrait_canvas_stays_clear(kind):
    """No room beside a phone in a portrait canvas: the phone takes the band as well."""
    look = resolve({"output": {"size": "1080p", "aspect": "9:16"},
                    "style.frame": {"window": "browser"}})
    geo = framed_kinds(look)[kind]
    top, _ = caption_box(look, geo)
    assert geo.window[1] + geo.window[3] <= top
    assert geo.caption_side == 0


@pytest.mark.parametrize("position", ["bottom", "top"])
@pytest.mark.parametrize("size, margin", [(31, 22), (48, 60)])
def test_captioned_phone_keeps_its_size_and_the_caption_sits_left_of_it(position, size, margin):
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "browser"},
                    "style.caption": {"position": position, "size": size, "margin": margin}})
    plain = framed_kinds(look, captioned=False)["phone"]
    geo = framed_kinds(look)["phone"]
    assert geo.window == plain.window and geo.content == plain.content  # full size, in place
    u = geo.u
    left = round(margin * u)
    # the box's widest extent: from the margin, caption_side px wide
    assert geo.caption_side == geo.window[0] - left - round(SIDE_BUFFER * u)
    assert left + geo.caption_side < geo.window[0]  # its right edge is left of the phone
    shadow = round(CAPTION_SHADOW * u)
    x, _ = caption_position((geo.caption_side + 2 * shadow, 100), geo.canvas, position=position,
                            margin=margin, u=u, align="left")
    assert x + shadow == left
    assert x + shadow + geo.caption_side <= geo.window[0] - round(SIDE_BUFFER * u)


def test_captioned_phone_off_centre_uses_the_free_width_to_its_left():
    look = resolve({"output": {"size": "1920x1080"}, "style.frame": {"window": "browser"}})
    phone = _replace_window(look, "phone")
    geo = layout(phone, VP, 1, screen=(390, 844), strips=PHONE_STRIPS, captioned=True)
    assert geo.caption_side == geo.window[0] - round(22 * geo.u) - round(SIDE_BUFFER * geo.u)
    # 1080p: u 1.5, phone 444 wide at x 738: 738 - 33 - 48
    assert geo.window == (738, 72, 444, 936) and geo.caption_side == 657


def test_uncaptioned_frame_geometry_is_unchanged():
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"window": "browser"}})
    assert layout(look, VP, 1) == layout(look, VP, 1, captioned=False)
    assert layout(look, VP, 1).window == (181, 72, 1558, 936)
    phone = _replace_window(look, "phone")
    plain = layout(phone, VP, 1, screen=(390, 844), strips=PHONE_STRIPS)
    assert plain.window == (738, 72, 444, 936) and plain.caption_side == 0


def test_unframed_scene_ignores_the_caption():
    for tree in ({}, {"output": {"size": "1080p"}}, {"style.frame": {"padding": 20}}):
        look = resolve(tree)
        assert layout(look, VP, 1, captioned=True) == layout(look, VP, 1)


def test_caption_band_formula():
    look = resolve({})
    # margin 22 + padding 2 x 12 + one 31 px line at 1.25 + a 16 px gap
    assert caption_band(look.caption) == 22 + 24 + 38.75 + 16
    big = resolve({"style.caption": {"size": 60, "margin": 40}})
    assert caption_band(big.caption) == 40 + 24 + 75 + 16


def test_has_caption():
    from annai.models import Scene, Step
    assert not has_caption(Scene(steps=[Step(verb="go", arg="/")]))
    assert has_caption(Scene(caption="Hi", steps=[Step(verb="go", arg="/")]))
    assert has_caption(Scene(steps=[Step(verb="go", arg="/", caption="Hi")]))
    assert has_caption(Scene(steps=[Step(verb="caption", arg="Hi")]))
    assert not has_caption(Scene(steps=[Step(verb="caption", arg="  "),
                                        Step(verb="go", arg="/", caption="")]))


@pytest.mark.parametrize("padding", [0, 48, 120, 200])
def test_captioned_phone_goes_beside_whatever_the_padding(padding):
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"padding": padding}})
    plain = framed_kinds(look, captioned=False)["phone"]
    geo = framed_kinds(look)["phone"]
    assert geo.window == plain.window  # full size, in place
    assert geo.caption_side == geo.window[0] - round(22 * geo.u) - round(SIDE_BUFFER * geo.u)
    assert geo.caption_side > 0


def test_captioned_tablet_with_padding_over_the_band_keeps_its_layout():
    look = resolve({"output": {"size": "1080p"}, "style.frame": {"padding": 120}})
    assert framed_kinds(look)["tablet"] == framed_kinds(look, captioned=False)["tablet"]


def test_stage_dims_with_the_spotlight_radius_of_the_moment():
    from annai.settings import HighlightLook
    calls = []
    geo = layout(at(size="1080p"), VP, 1)
    on = Settings(highlight=HighlightLook(spotlight=True))
    tl = Timeline(viewport=VP, start=0.0, end=2.0, steps=[], captions=[], cursor=[], clicks=[],
                  highlights=[Highlight(boxes=[(0.2, 50.0, 50.0, 40.0, 20.0)], until=1.0, radius=5.0)])
    plan = plan_overlay(tl, [], on, (1, 2, 3), geo)
    stage = Stage(geo, [(0.0, black(geo))], plan)
    real = stage._apply_spotlight
    stage._apply_spotlight = lambda *a, **k: (calls.append(a[4]), real(*a, **k))[1]
    stage.frame(red_page(), 0.5)
    assert calls == [5 + on.highlight.padding]


# --- the band holds a caption that wraps to several lines ------------------------------------

def _tall_box(look, lines):
    """The caption box's height in CSS px for ``lines`` lines (caption.html: 12 px padding,
    1.25 line height)."""
    return 2 * 12 + lines * look.caption.size * 1.25


def _layouts_with_height(look, canvas_look, height):
    """A layout per frame kind on ``canvas_look`` for a caption box of ``height`` CSS px."""
    def lay(window, **kw):
        return layout(_replace_window(canvas_look, window) if window != "browser" else canvas_look,
                      VP, 1, captioned=True, caption_height=height, **kw)
    return {
        "browser": lay("browser"), "mail": lay("mail"),
        "phone": lay("phone", screen=(390, 844), strips=PHONE_STRIPS),
        "tablet": lay("tablet", screen=(820, 1180), strips=TABLET_STRIPS),
    }


@pytest.mark.parametrize("lines", [2, 3])
@pytest.mark.parametrize("aspect, kinds", [("16:9", BANDED), ("9:16", BANDED + ["phone"])])
def test_wrapped_caption_box_stays_clear_of_the_frame(lines, aspect, kinds):
    look = resolve({"output": {"size": "1080p", "aspect": aspect},
                    "style.frame": {"window": "browser"}, "style.caption": {"size": 44}})
    height = _tall_box(look, lines)
    for kind in kinds:
        geo = _layouts_with_height(look, look, height)[kind]
        assert geo.caption_side == 0  # centred: no room beside it
        u = geo.u
        shadow = round(CAPTION_SHADOW * u)
        png = (400, round(height * u) + 2 * shadow)
        _, y = caption_position(png, geo.canvas, position="bottom",
                                margin=look.caption.margin, u=u)
        box_top = y + shadow
        x, wy, w, h = geo.window
        assert wy + h <= box_top - round(16 * u) + 1, (kind, lines)
        # the frame never grows or drops for a taller caption (width-bound ones just rise)
        one = _layouts_with_height(look, look, None)[kind]
        assert geo.window[3] <= one.window[3] and wy + h <= one.window[1] + one.window[3]


@pytest.mark.parametrize("kind", BANDED + ["phone"])
def test_one_line_caption_height_keeps_the_old_band(kind):
    look = resolve({"output": {"size": "1080p", "aspect": "9:16"},
                    "style.frame": {"window": "browser"}})
    old = framed_kinds(look)[kind]
    assert _layouts_with_height(look, look, _tall_box(look, 1))[kind] == old
    assert _layouts_with_height(look, look, None)[kind] == old


def test_caption_band_grows_with_the_measured_height():
    look = resolve({"style.caption": {"size": 44}})
    one, two = _tall_box(look, 1), _tall_box(look, 2)
    assert caption_band(look.caption) == caption_band(look.caption, one) == 22 + one + 16
    assert caption_band(look.caption, two) == 22 + two + 16
    assert caption_band(look.caption, 1) == caption_band(look.caption)  # never below a line

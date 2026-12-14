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

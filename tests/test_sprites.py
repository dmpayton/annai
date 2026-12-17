import hashlib

import numpy as np
import pytest

from annai import sprites
from annai.sprites import (
    CURSOR_HOTSPOT,
    RING_MARGIN,
    RING_BORDER,
    RING_PAD,
    ripple_sprites,
    tap_sprites,
    RIPPLE_FRAMES,
    parse_color,
    ring_margin,
    ring_sprite,
    cursor_hotspot,
    cursor_sprite,
)


def test_parse_color():
    assert parse_color("#0f9d76") == (15, 157, 118)
    assert parse_color("not-a-color") == (37, 99, 235)
    assert parse_color(None) == (37, 99, 235)
    assert parse_color("bogus", "#ff0000") == (255, 0, 0)


def test_cursor_sprite():
    arr = cursor_sprite()
    assert arr.dtype == np.uint8 and arr.ndim == 3 and arr.shape[2] == 4
    h, w = arr.shape[:2]
    assert 28 <= h <= 40 and 18 <= w <= 30
    hx, hy = CURSOR_HOTSPOT
    assert arr[hy + 2, hx + 1, 3] > 200
    assert arr[h - 1, w - 1, 3] == 0
    assert cursor_sprite() is arr


def test_ring_sprite():
    arr = ring_sprite(100, 40, (255, 0, 0))
    assert arr.shape == (40 + 2 * RING_MARGIN, 100 + 2 * RING_MARGIN, 4)
    assert arr.dtype == np.uint8
    cy, cx = arr.shape[0] // 2, arr.shape[1] // 2
    assert arr[cy, cx, 3] == 0
    px = arr[cy, RING_MARGIN - RING_PAD + 1]
    assert px[3] > 200 and px[0] > 200 and px[1] < 80 and px[2] < 80
    assert ring_sprite(100, 40, (255, 0, 0)) is arr


def test_ripples():
    rs = ripple_sprites((0, 128, 0))
    assert len(rs) == sprites.RIPPLE_FRAMES == 4
    assert len({r.shape for r in rs}) == 1
    assert rs[0][..., 3].max() > rs[-1][..., 3].max()


def test_sprites_read_only_and_tuple():
    assert not cursor_sprite().flags.writeable
    assert not ring_sprite(50, 20, (1, 2, 3)).flags.writeable
    rs = ripple_sprites((1, 2, 3))
    assert isinstance(rs, tuple) and not rs[0].flags.writeable


def test_ripple_radius_and_centering():
    rs = ripple_sprites((255, 0, 0))
    c = rs[0].shape[0] // 2
    assert rs[0].shape[0] == rs[0].shape[1] and rs[0].shape[0] % 2 == 1
    assert rs[0][c, c, 3] == 0  # hollow centre

    def outer(a):
        row = np.nonzero(a[c, :, 3] > 40)[0]
        return row.max() - c, c - row.min()

    radii = [outer(r) for r in rs]
    for right, left in radii:
        assert right == left
    rights = [r for r, _ in radii]
    assert rights == sorted(rights) and rights[-1] - rights[0] >= 15
    assert rs[0][..., 3].max() >= 200


def test_ring_halo_alpha_and_corner_smooth():
    arr = ring_sprite(100, 40, (255, 0, 0))
    cy = arr.shape[0] // 2
    halo = arr[cy, RING_MARGIN - RING_PAD - 2]
    assert 100 < halo[3] < 200 and halo[0] > 200 and halo[1] > 150
    # anti-aliased rounded corner: partial alpha values on the border arc
    corner = arr[RING_MARGIN - RING_PAD : RING_MARGIN - RING_PAD + 10,
                 RING_MARGIN - RING_PAD : RING_MARGIN - RING_PAD + 10, 3]
    assert ((corner > 30) & (corner < 225)).sum() > 6


def test_default_accent_is_single_sourced():
    from annai import render, sprites
    assert render.DEFAULT_ACCENT is sprites.DEFAULT_ACCENT
    assert parse_color(None) == parse_color(sprites.DEFAULT_ACCENT)


ARROW_SHA256 = "d1f6bf647461a7948391b0b3acde3b37435acf2d180eb2b46147e28a2945d975"


def test_default_cursor_sprite_is_byte_identical_to_before():
    arr = cursor_sprite()
    assert hashlib.sha256(arr.tobytes()).hexdigest() == ARROW_SHA256
    assert arr.shape == (32, 22, 4)
    assert np.array_equal(cursor_sprite("arrow", 1.0, 1.0), arr)
    assert cursor_hotspot() == CURSOR_HOTSPOT == (3, 3)


@pytest.mark.parametrize("style", ["arrow", "hand", "dot"])
def test_cursor_styles_hotspot_and_corner(style):
    arr = cursor_sprite(style)
    hx, hy = cursor_hotspot(style)
    h, w = arr.shape[:2]
    assert arr.dtype == np.uint8 and arr.shape[2] == 4 and not arr.flags.writeable
    assert 0 <= hx < w and 0 <= hy < h
    alpha = int(arr[hy, hx, 3])  # the hotspot pixel itself
    if style == "dot":
        assert abs(alpha - 140) <= 5  # the dot's translucent fill
    elif style == "hand":
        assert alpha > 200  # the fingertip
    else:
        # the arrow's tip is the polygon's vertex, so its pixel is only partly covered;
        # the pixel straight below it is inside the outline
        assert alpha > 120 and arr[hy + 1, hx, 3] > 200
        assert arr[hy - 1, hx, 3] < 60 and arr[hy, hx - 1, 3] < 60  # outside the tip
    assert arr[0, w - 1, 3] == 0 and arr[h - 1, w - 1, 3] == 0
    if style == "dot":
        assert all(abs(int(a) - b) <= 2 for a, b in zip(arr[hy, hx], (17, 24, 39, 140)))
    if style == "hand":
        assert arr[hy + 1, hx, 3] > 200  # inside the fingertip
        assert arr[hy - 2, hx, 3] < 100  # above it: transparent or just shadow


@pytest.mark.parametrize("style", ["arrow", "hand", "dot"])
def test_cursor_size_scales_dimensions(style):
    (h1, w1), (h2, w2) = cursor_sprite(style, 1.0).shape[:2], cursor_sprite(style, 2.0).shape[:2]
    assert abs(w2 - 2 * w1) <= 1 and abs(h2 - 2 * h1) <= 1
    assert cursor_sprite(style, 1.0, 2.0).shape == cursor_sprite(style, 2.0, 1.0).shape
    hx, hy = cursor_hotspot(style, 2.0)
    assert hx <= w2 and hy <= h2
    assert abs(hx - 2 * cursor_hotspot(style)[0]) <= 1 and abs(hy - 2 * cursor_hotspot(style)[1]) <= 1
    assert cursor_sprite(style, 0.5).shape[0] < h1


def test_hand_comes_from_the_vendored_licensed_outline():
    from pathlib import Path

    assets = Path(sprites.__file__).parent / "assets" / "cursors"
    assert (assets / "pointer.svg").is_file()
    notice = (assets / "LICENSE").read_text()
    assert "MIT" in notice and "Richard Ferreira" in notice and "gitlab.com" in notice
    pts = sprites._hand_outline()
    assert len(pts) > 40  # the outline's curves, flattened
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert min(xs) == pytest.approx(0, abs=1e-6) and min(ys) == pytest.approx(0, abs=1e-6)
    tip = min(pts, key=lambda p: p[1])
    assert sprites._HAND_TIP[1] == pytest.approx(0, abs=1e-6)
    assert abs(sprites._HAND_TIP[0] - tip[0]) < 0.5  # the hotspot is the index fingertip


def _blobs(mask: np.ndarray) -> int:
    """How many 4-connected regions ``mask`` has."""
    seen = np.zeros_like(mask, dtype=bool)
    count = 0
    for y, x in zip(*np.nonzero(mask)):
        if seen[y, x]:
            continue
        count += 1
        stack = [(y, x)]
        seen[y, x] = True
        while stack:
            cy, cx = stack.pop()
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
    return count


def test_hand_is_one_white_shape_with_a_dark_outline():
    arr = cursor_sprite("hand", 2.0).astype(int)
    solid = arr[..., 3] > 200
    assert _blobs(solid) == 1  # one silhouette, not a collage
    white = solid & (arr[..., :3].min(axis=2) > 230)
    ink = solid & (arr[..., :3].max(axis=2) < 80)
    assert white.sum() > 2 * ink.sum() > 0  # mostly white, outlined in ink
    assert _blobs(white) == 1  # no inner lines cutting the fill apart
    hx, hy = cursor_hotspot("hand", 2.0)
    assert arr[hy, hx, :3].max() < 80  # the fingertip's edge is the outline


@pytest.mark.parametrize("scale", [1.0, 2.0])
@pytest.mark.parametrize("size", [0.5, 0.75, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0])
def test_hand_hotspot_is_the_fingertip_at_every_size(size, scale):
    arr = cursor_sprite("hand", size, scale)
    k = size * scale
    hx, hy = cursor_hotspot("hand", size, scale)
    h, w = arr.shape[:2]
    assert 0 <= hx < w and 2 <= hy < h
    a = arr[..., 3].astype(int)
    assert a[hy, hx] > 150 and a[hy + 1, hx] > 200  # on the fingertip, and inside it below
    assert a[: hy - 1, :].max() < 60  # nothing but faint shadow above the tip
    top = int(np.nonzero(a.max(axis=1) > 150)[0][0])
    assert top == hy  # the topmost solid row is the hotspot's
    cols = np.nonzero(a[hy] > 150)[0]
    assert cols[0] <= hx <= cols[-1]  # across the tip, not beside it
    assert abs(hx - (cols[0] + cols[-1]) / 2) <= max(1.0, k)
    # the same proportions as the arrow's: about as tall as the arrow at the same size
    ah = cursor_sprite("arrow", size, scale).shape[0]
    assert 0.7 * ah <= h <= 1.2 * ah


def test_dot_colours():
    arr = cursor_sprite("dot")
    h, w = arr.shape[:2]
    ring = arr[h // 2, 3]  # on the outline, left edge (radius 10 of 12, 2 px wide)
    assert ring[3] > 200 and min(ring[:3]) > 230


def test_ripple_scale():
    base, big = ripple_sprites((255, 0, 0)), ripple_sprites((255, 0, 0), 2.0)
    assert all(np.array_equal(a, b) for a, b in zip(ripple_sprites((255, 0, 0), 1.0), base))
    assert abs(big[0].shape[0] - (2 * base[0].shape[0] - 1)) <= 9  # radius doubles, margin does not
    c = big[0].shape[0] // 2
    row = big[-1][c]  # last frame: ring at radius 2 * 28
    ring = [x for x in range(len(row)) if row[x, 3] > 30]
    assert max(ring) - c >= 2 * 27 - 2
    # the ring is twice as wide
    assert sum(1 for x in range(c, len(row)) if row[x, 3] > 30) >= 5


RING_SHA256 = "db81eb769e913527613566629a6e67907caadad02cd78a4eb16501eb6cdc8da3"


def test_default_ring_sprite_pinned():
    arr = ring_sprite(100, 40, (255, 0, 0))
    assert hashlib.sha256(arr.tobytes()).hexdigest() == RING_SHA256
    assert np.array_equal(ring_sprite(100, 40, (255, 0, 0), RING_PAD, 1.0), arr)
    assert ring_margin() == RING_MARGIN == 22


def test_ring_padding_grows_the_sprite():
    zero, wide = ring_sprite(100, 40, (255, 0, 0), 0), ring_sprite(100, 40, (255, 0, 0), 12)
    assert wide.shape[0] - zero.shape[0] == 24 and wide.shape[1] - zero.shape[1] == 24  # 12 per side
    m = ring_margin(12)
    assert m == 12 + RING_MARGIN - RING_PAD and wide.shape == (40 + 2 * m, 100 + 2 * m, 4)
    cy = wide.shape[0] // 2
    px = wide[cy, m - 12 + 1]  # the border, 12 px out from the element
    assert px[3] > 200 and px[0] > 200 and px[1] < 80
    assert wide[cy, m - 1, 3] == 0  # inside the padding: transparent
    assert not wide.flags.writeable


def test_ring_scale_multiplies_every_length():
    m = ring_margin(6, 2.0)
    assert m == 2 * RING_MARGIN
    arr = ring_sprite(100, 40, (255, 0, 0), 6, 2.0)
    assert arr.shape == (40 + 2 * m, 100 + 2 * m, 4)
    cy = arr.shape[0] // 2
    border = [x for x in range(m) if arr[cy, x, 3] > 200 and arr[cy, x, 0] > 200 and arr[cy, x, 1] < 80]
    assert len(border) >= 2 * sprites.RING_BORDER - 1  # twice as thick


def _opaque_width(frame):
    cols = np.where((frame[..., 3] > 0).any(axis=0))[0]
    return int(cols.max() - cols.min() + 1)


def test_tap_sprites_press_then_fade():
    frames = tap_sprites()
    assert len(frames) == RIPPLE_FRAMES and len({f.shape for f in frames}) == 1
    assert frames[0].shape[0] % 2 == 1 and frames[0].shape[0] == frames[0].shape[1]
    alpha = [int(f[..., 3].max()) for f in frames]
    assert alpha[0] == alpha[1] > alpha[2] > alpha[3] > 0
    assert _opaque_width(frames[1]) < _opaque_width(frames[0])  # pressed: smaller disc
    assert not frames[0].flags.writeable and tap_sprites() is frames


def test_tap_sprites_scale_with_size_and_scale():
    assert abs(tap_sprites(2.0)[0].shape[0] - 2 * tap_sprites()[0].shape[0]) <= 2
    assert tap_sprites(1.0, 2.0)[0].shape == tap_sprites(2.0, 1.0)[0].shape


def _ring_alpha(w=100, h=40, pad=RING_PAD, scale=1.0, element_radius=None):
    return ring_sprite(w, h, (255, 0, 0), pad, scale, element_radius)[..., 3]


def _corner_geometry(scale, element_radius):
    pad = RING_PAD
    m, p = ring_margin(pad, scale), round(pad * scale)
    bw = max(1, round(RING_BORDER * scale))
    r = round(element_radius * scale) + p
    x0 = y0 = m - p
    return x0, y0, r, bw


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_ring_border_is_as_thick_at_the_corner_as_mid_edge(scale):
    a = _ring_alpha(120, 60, RING_PAD, scale, 6 * scale)
    x0, y0, r, bw = _corner_geometry(scale, 6)
    x0, y0, r, bw = x0, y0, round(6 * scale) + round(RING_PAD * scale), bw
    # mid-edge: the border's rows are opaque
    mid = x0 + 60 + round(RING_PAD * scale)
    assert all(a[y0 + i, mid] >= 240 for i in range(bw))
    # corner: along the diagonal through the arc's centre, every pixel whose distance from the
    # centre lies inside the border (a pixel's margin from either edge) is opaque
    cx = cy = x0 + r - 0.5
    inside_border = []
    for d in range(r + 2):
        yy, xx = y0 + r - 1 - d, x0 + r - 1 - d
        dist = ((yy - cy) ** 2 + (xx - cx) ** 2) ** 0.5
        if r - bw + 1 <= dist <= r - 1:
            inside_border.append(a[yy, xx])
    assert len(inside_border) >= 1 and min(inside_border) >= 240, inside_border
    # and it is as long as the border is thick (a square cut left ~a third of it)
    assert len(inside_border) * 2 ** 0.5 >= bw - 3 - 1


def test_ring_interior_inside_the_corner_arc_is_transparent():
    a = _ring_alpha(120, 60, RING_PAD, 2.0, 12)
    x0, y0, r, bw = _corner_geometry(2.0, 6)
    r = 12 + round(RING_PAD * 2.0)
    cx = cy = x0 + r - 0.5
    for d in range(r):
        yy, xx = y0 + r - 1 - d, x0 + r - 1 - d
        dist = ((yy - cy) ** 2 + (xx - cx) ** 2) ** 0.5
        if dist < r - bw - 1.5:
            assert a[yy, xx] == 0, (d, dist)
    # in the square-cut corner of the old code the pixel just inside the box corner was
    # transparent although the border is there: with the round cut it is not cleared by a box
    ri = r - bw
    yy = xx = y0 + bw + 1
    assert ((yy - cy) ** 2 + (xx - cx) ** 2) ** 0.5 > ri  # outside the inner arc
    # the interior well away from the border is transparent
    assert (a[y0 + bw + ri: a.shape[0] - (y0 + bw + ri), x0 + bw + ri: a.shape[1] - (x0 + bw + ri)] == 0).all()


def test_ring_radius_is_element_radius_plus_padding():
    from annai.sprites import RING_RADIUS, ring_radius
    assert ring_radius(8, 6) == 14
    assert ring_radius(0, 6) == 6  # a square element: the padding alone
    assert ring_radius(8.4, 12) == 20  # the element's radius is already scaled
    assert ring_radius(None, 6) == RING_RADIUS
    assert ring_radius(None, 12, 2.0) == RING_RADIUS * 2  # old behaviour: fixed, times scale


def test_ring_sprite_without_a_radius_keeps_the_fixed_radius():
    from annai.sprites import RING_RADIUS
    assert np.array_equal(_ring_alpha(100, 40, RING_PAD, 1.0, None),
                          _ring_alpha(100, 40, RING_PAD, 1.0, RING_RADIUS - RING_PAD))
    assert not np.array_equal(_ring_alpha(100, 40, RING_PAD, 1.0, 0),
                              _ring_alpha(100, 40, RING_PAD, 1.0, None))

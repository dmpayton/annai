import numpy as np

from annai import sprites
from annai.sprites import (
    CURSOR_HOTSPOT,
    RING_MARGIN,
    RING_PAD,
    ripple_sprites,
    parse_color,
    ring_sprite,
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

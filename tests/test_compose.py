import re
import subprocess

import imageio_ffmpeg
import numpy as np
import pytest
from moviepy import ColorClip
from PIL import Image

from annai import compose
from annai.compose import (
    CAPTION_FADE,
    FADE,
    FPS,
    RIPPLE,
    TICK,
    RingRun,
    caption_spans,
    cursor_at,
    fill_image,
    fit_image,
    image_clip,
    ring_runs,
    scaled,
    scene_clip,
    write_outputs,
    write_video,
)
from annai.models import Scene, Step, Style
from annai.render import caption_position
from annai.settings import CaptionLook, Settings
from annai.sprites import CURSOR_HOTSPOT, cursor_hotspot, cursor_sprite
from annai.timeline import Highlight, Timeline

VP = (64, 48)
GREY = 128


def tl(**kw) -> Timeline:
    base = dict(viewport=VP, start=0.0, end=2.0, steps=[], captions=[], cursor=[], clicks=[], highlights=[])
    base.update(kw)
    return Timeline(**base)


def scene(*steps, caption=None) -> Scene:
    return Scene(steps=[Step.from_raw(s) for s in steps], caption=caption)


# --- constants ---------------------------------------------------------------

def test_constants():
    assert (FPS, FADE, CAPTION_FADE, RIPPLE) == (25, 0.4, 0.15, 0.35)


# --- caption_spans -----------------------------------------------------------

def test_scene_caption_at_zero_until_step_replaces_it():
    sc = scene({"click": "a", "caption": "one"}, {"click": "b", "caption": "two"}, caption="intro")
    t = tl(start=1.0, end=6.0, steps=[(1, 2.0), (2, 4.0)])
    assert caption_spans(t, sc) == [(0.0, 1.0, "intro"), (1.0, 3.0, "one"), (3.0, 5.0, "two")]


def test_step_without_caption_keeps_previous():
    sc = scene({"click": "a", "caption": "one"}, {"click": "b"})
    t = tl(start=0.0, end=5.0, steps=[(1, 1.0), (2, 3.0)])
    assert caption_spans(t, sc) == [(1.0, 5.0, "one")]


def test_empty_caption_hides_and_caption_verb():
    sc = scene({"caption": "verb text"}, {"click": "b", "caption": ""}, {"caption": "back"})
    t = tl(start=0.0, end=6.0, steps=[(1, 1.0), (2, 2.0), (3, 4.0)])
    assert caption_spans(t, sc) == [(1.0, 2.0, "verb text"), (4.0, 6.0, "back")]


def test_hook_captions_merge_by_time():
    sc = scene({"run": "/x/hook.py", "caption": "step"}, {"click": "b"})
    t = tl(start=0.0, end=6.0, steps=[(1, 1.0), (2, 4.0)], captions=[(2.5, "hook"), (3.0, "")])
    assert caption_spans(t, sc) == [(1.0, 2.5, "step"), (2.5, 3.0, "hook")]


def test_hook_caption_at_same_time_as_step_wins():
    sc = scene({"run": "/x/hook.py", "caption": "step"})
    t = tl(start=0.0, end=3.0, steps=[(1, 1.0)], captions=[(1.0, "hook")])
    assert caption_spans(t, sc) == [(1.0, 3.0, "hook")]


def test_events_before_start_clamp_to_zero():
    sc = scene({"click": "a", "caption": "early"}, caption="intro")
    t = tl(start=2.0, end=4.0, steps=[(1, 1.5)])
    assert caption_spans(t, sc) == [(0.0, 2.0, "early")]


def test_unknown_step_index_ignored_and_no_scene():
    sc = scene({"click": "a", "caption": "one"})
    t = tl(start=0.0, end=3.0, steps=[(1, 1.0), (7, 2.0)])
    assert caption_spans(t, sc) == [(1.0, 3.0, "one")]
    assert caption_spans(tl(end=2.0, captions=[(0.5, "h")]), None) == [(0.5, 2.0, "h")]


def test_events_after_end_dropped():
    t = tl(start=0.0, end=2.0, captions=[(1.0, "a"), (2.5, "late")])
    assert caption_spans(t, None) == [(1.0, 2.0, "a")]


# --- cursor_at ---------------------------------------------------------------

def test_cursor_at():
    s = [(1.0, 0.0, 0.0), (2.0, 10.0, 20.0), (3.0, 10.0, 20.0)]
    assert cursor_at(s, 0.5) is None
    assert cursor_at([], 1.0) is None
    assert cursor_at(s, 1.0) == (0.0, 0.0)
    assert cursor_at(s, 1.5) == (5.0, 10.0)
    assert cursor_at(s, 2.5) == (10.0, 20.0)
    assert cursor_at(s, 9.0) == (10.0, 20.0)


def test_cursor_at_holds_across_long_gap():
    s = [(1.0, 0.0, 0.0), (3.0, 10.0, 20.0), (3.04, 12.0, 20.0)]
    assert cursor_at(s, 2.0) == (5.0, 10.0)  # ring boxes still interpolate
    assert cursor_at(s, 2.0, hold_gap=2 * TICK) == (0.0, 0.0)
    assert cursor_at(s, 2.99, hold_gap=2 * TICK) == (0.0, 0.0)
    assert cursor_at(s, 3.0, hold_gap=2 * TICK) == (10.0, 20.0)


def test_cursor_at_short_gap_interpolates():
    s = [(1.0, 0.0, 0.0), (1.08, 8.0, 0.0)]  # exactly 2 ticks
    x, y = cursor_at(s, 1.04, hold_gap=2 * TICK)
    assert x == pytest.approx(4.0) and y == 0.0


def test_cursor_at_duplicate_times():
    s = [(0.0, 1.0, 1.0), (0.0, 5.0, 5.0), (1.0, 5.0, 5.0)]
    assert cursor_at(s, 0.0) == (5.0, 5.0)


# --- ring_runs ---------------------------------------------------------------

def test_ring_runs_split_on_size_change():
    h = Highlight(boxes=[(1.0, 0, 0, 20, 10), (1.5, 10, 0, 20.2, 10), (2.0, 20, 0, 30, 10)], until=3.0)
    runs = ring_runs(h, offset=0.5, length=10.0)
    assert runs == [
        RingRun(start=0.5, end=1.5, w=20, h=10, points=[(0.5, 0, 0), (1.0, 10, 0)]),
        RingRun(start=1.5, end=2.5, w=30, h=10, points=[(1.5, 20, 0)]),
    ]
    # Position interpolates between points within a run.
    assert cursor_at(runs[0].points, 0.75) == (5.0, 0.0)


def test_ring_runs_skip_hidden_boxes():
    h = Highlight(boxes=[(0.0, 0, 0, 20, 10), (1.0, 0, 0, 0, 0), (2.0, 0, 0, 20, 0.2), (3.0, 0, 0, 20, 10)],
                  until=4.0)
    assert [(r.start, r.end, r.w, r.h) for r in ring_runs(h, 0.0, 10.0)] == [(0.0, 1.0, 20, 10), (3.0, 4.0, 20, 10)]


def test_ring_runs_clipped():
    h = Highlight(boxes=[(1.0, 0, 0, 20, 10)], until=9.0)
    assert [(r.start, r.end) for r in ring_runs(h, offset=0.0, length=4.0)] == [(1.0, 4.0)]
    assert ring_runs(h, offset=0.0, length=0.5) == []
    h0 = Highlight(boxes=[(2.0, 0, 0, 20, 10)], until=2.0)
    assert ring_runs(h0, offset=0.0, length=4.0) == []


# --- rendering fixtures ------------------------------------------------------

@pytest.fixture(scope="module")
def grey_mp4(tmp_path_factory):
    from moviepy import ColorClip

    path = tmp_path_factory.mktemp("compose") / "grey.mp4"
    ColorClip(VP, color=(GREY, GREY, GREY), duration=2.0).write_videofile(
        str(path), fps=25, codec="libx264", audio=False, logger=None,
        ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "1"],
    )
    return path


@pytest.fixture
def red_png(tmp_path):
    path = tmp_path / "cap.png"
    Image.new("RGBA", (40, 40), (255, 0, 0, 255)).save(path)
    return path


def is_grey(px, tol=12):
    return all(abs(int(c) - GREY) <= tol for c in px)


def test_fade_from_black(grey_mp4):
    clip = scene_clip(grey_mp4, tl(), [], Style())
    try:
        assert clip.get_frame(0).max() < 10
        assert is_grey(clip.get_frame(1.0)[24, 32])
        assert clip.duration == pytest.approx(2.0, abs=0.05)
    finally:
        compose.close_clip(clip)


def test_caption_shown_in_span(grey_mp4, red_png):
    clip = scene_clip(grey_mp4, tl(), [(0.5, 1.5, red_png)], Style())
    x, y = caption_position((40, 40), VP)
    cx, cy = x + 20, min(y + 20, VP[1] - 1)
    try:
        r, g, b = (int(v) for v in clip.get_frame(1.0)[cy, cx])
        assert r > 200 and g < 50 and b < 50
        assert is_grey(clip.get_frame(0.45)[cy, cx])
        assert is_grey(clip.get_frame(1.6)[cy, cx])
    finally:
        compose.close_clip(clip)


def test_top_caption_is_drawn_at_the_top_edge(grey_mp4, red_png):
    look = Settings(caption=CaptionLook(position="top", margin=4))
    clip = scene_clip(grey_mp4, tl(), [(0.5, 1.5, red_png)], Style(), look)
    x, y = caption_position((40, 40), VP, position="top", margin=4)
    cx, cy = x + 20, max(y + 20, 0)
    try:
        r, g, b = (int(v) for v in clip.get_frame(1.0)[cy, cx])
        assert r > 200 and g < 50 and b < 50
        assert is_grey(clip.get_frame(1.0)[VP[1] - 3, cx])  # nothing at the bottom
    finally:
        compose.close_clip(clip)


def test_image_clip_places_captions_with_the_look(red_png):
    look = Settings(caption=CaptionLook(position="top", margin=4))
    clip = image_clip(np.full((48, 64, 3), 128, np.uint8), 2.0, [(0.0, 2.0, red_png)], VP, look)
    x, y = caption_position((40, 40), VP, position="top", margin=4)
    try:
        r, g, b = (int(v) for v in clip.get_frame(1.0)[max(y + 20, 0), x + 20])
        assert r > 200 and g < 50
    finally:
        compose.close_clip(clip)


def test_cutting_and_cursor(grey_mp4):
    # The pre-start sample is the initial position; the hotspot sits on it.
    t = tl(start=0.5, end=1.8, cursor=[(0.1, 20.0, 10.0), (1.2, 40.0, 10.0)])
    clip = scene_clip(grey_mp4, t, [], Style())
    sprite = cursor_sprite()
    hx, hy = CURSOR_HOTSPOT
    dx, dy = 2, 7  # an interior (white) pixel of the arrow, relative to the tip
    assert sprite[hy + dy, hx + dx, 3] > 250 and sprite[hy + dy, hx + dx, 0] > 240
    try:
        assert clip.duration == pytest.approx(1.3, abs=0.05)
        f = clip.get_frame(0.6)  # idle gap from the pre-start point: holds, no drift
        assert min(f[10 + dy, 20 + dx]) > 230
        f = clip.get_frame(0.7)  # = timeline 1.2: moved to x=40
        assert min(f[10 + dy, 40 + dx]) > 230
        assert is_grey(f[10 + dy, 20 + dx])
    finally:
        compose.close_clip(clip)


def test_cursor_hidden_before_first_sample(grey_mp4):
    clip = scene_clip(grey_mp4, tl(cursor=[(1.0, 20.0, 10.0)]), [], Style())
    try:
        assert is_grey(clip.get_frame(0.6)[17, 22])
        assert min(clip.get_frame(1.2)[17, 22]) > 230
    finally:
        compose.close_clip(clip)


def test_ring_border_and_interior(grey_mp4):
    h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0)
    clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"))
    try:
        f = clip.get_frame(1.0)
        r, g, b = (int(v) for v in f[24, 17])  # left border: x = 22 - RING_PAD + 1
        assert b > 200 and r < 80 and g < 80
        assert is_grey(f[24, 32])  # interior
    finally:
        compose.close_clip(clip)


def test_click_ripple(grey_mp4):
    t = tl(clicks=[(0.9, 32.0, 24.0), (0.05, 1.0, 1.0)], start=0.1)
    clip = scene_clip(grey_mp4, t, [], Style(accent="#0000ff"))
    try:
        frames = [clip.get_frame(0.8 + i * RIPPLE / 4 + 0.01) for i in range(4)]
        assert any(not is_grey(f[24, 32 + 8], tol=30) for f in frames[:2])
        assert is_grey(clip.get_frame(0.8 + RIPPLE + 0.05)[24, 40])
    finally:
        compose.close_clip(clip)


def test_image_clip_grayscale():
    clip = image_clip(np.full((48, 64), 90, np.uint8), 1.0, [], VP)
    try:
        assert tuple(int(v) for v in clip.get_frame(0.5)[10, 10]) == (90, 90, 90)
    finally:
        compose.close_clip(clip)


def test_write_video_closes_inputs_when_concat_fails(monkeypatch, tmp_path):
    closed = []
    clip = image_clip(np.zeros((48, 64, 3), np.uint8), 0.4, [], VP)
    monkeypatch.setattr(compose, "close_clip", lambda c: closed.append(c))

    def bad_concat(*a, **kw):
        raise RuntimeError("concat failed")

    monkeypatch.setattr(compose, "concatenate_videoclips", bad_concat)
    with pytest.raises(RuntimeError):
        write_video([clip], tmp_path / "x.mp4", bitrate=None)
    assert closed == [clip]


def test_fit_image(tmp_path):
    path = tmp_path / "wide.png"
    Image.new("RGBA", (128, 32), (0, 255, 0, 255)).save(path)
    arr = fit_image(path, VP)
    assert arr.shape == (48, 64, 3) and arr.dtype == np.uint8
    assert tuple(arr[24, 32]) == (0, 255, 0)
    assert tuple(arr[2, 32]) == (0, 0, 0)  # letterbox


def test_fill_image_resizes_exactly(tmp_path):
    Image.new("RGB", (100, 220), (0, 200, 0)).save(tmp_path / "s.png")
    arr = fill_image(tmp_path / "s.png", (46, 100))
    assert arr.shape == (100, 46, 3) and tuple(arr[50, 23]) == (0, 200, 0)
    assert arr.dtype == np.uint8


def test_fill_image_puts_transparency_over_black(tmp_path):
    Image.new("RGBA", (20, 40), (255, 0, 0, 0)).save(tmp_path / "t.png")
    arr = fill_image(tmp_path / "t.png", (10, 20))
    assert arr.shape == (20, 10, 3) and arr.max() == 0


def test_image_clip_caption_and_fades(red_png):
    still = np.full((48, 64, 3), 200, np.uint8)
    clip = image_clip(still, 2.0, [(0.0, 2.0, red_png)], VP)
    x, y = caption_position((40, 40), VP)
    try:
        assert clip.duration == pytest.approx(2.0)
        assert clip.get_frame(0).max() < 10
        assert tuple(int(v) for v in clip.get_frame(1.0)[2, 2]) == (200, 200, 200)
        assert clip.get_frame(1.0)[y + 5, x + 20][0] > 200
    finally:
        compose.close_clip(clip)


def probe(path):
    proc = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                          capture_output=True, text=True)
    return proc.stderr


def test_write_video(grey_mp4, tmp_path):
    clips = [scene_clip(grey_mp4, tl(end=1.0), [], Style()),
             image_clip(np.zeros((48, 64, 3), np.uint8), 0.6, [], VP)]
    out = tmp_path / "out" / "demo.mp4"
    write_video(clips, out, bitrate=None)
    info = probe(out)
    assert "25 fps" in info and "yuv420p" in info and "h264" in info
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info).groups()
    assert int(h) * 3600 + int(m) * 60 + float(s) == pytest.approx(1.6, abs=0.05)
    assert sorted(p.name for p in out.parent.iterdir()) == ["demo.mp4"]


def test_write_video_title_is_container_metadata(grey_mp4, tmp_path):
    clips = [scene_clip(grey_mp4, tl(end=1.0), [], Style())]
    out = tmp_path / "titled.mp4"
    write_video(clips, out, bitrate=None, title="My Tour")
    assert re.search(r"title\s*:\s*My Tour", probe(out))


@pytest.mark.parametrize("title", ["Ünï — 日本語 🎬", "-leading dash", "it's a \"quote\" = x"])
def test_write_video_title_odd_characters(grey_mp4, tmp_path, title):
    out = tmp_path / "odd.mp4"
    write_video([scene_clip(grey_mp4, tl(end=1.0), [], Style())], out, bitrate=None, title=title)
    assert title in probe(out)


def test_write_video_without_title_has_none(grey_mp4, tmp_path):
    clips = [scene_clip(grey_mp4, tl(end=1.0), [], Style())]
    out = tmp_path / "plain.mp4"
    write_video(clips, out, bitrate=None)
    assert not re.search(r"^\s*title\s*:", probe(out), re.M)


def test_write_video_failure_leaves_nothing(grey_mp4, tmp_path, monkeypatch):
    from moviepy import VideoClip

    def boom(self, *a, **kw):
        (out.parent / ".demo.part.mp4").write_bytes(b"partial")
        raise RuntimeError("encode failed")

    monkeypatch.setattr(VideoClip, "write_videofile", boom)
    out = tmp_path / "demo.mp4"
    with pytest.raises(RuntimeError):
        write_video([image_clip(np.zeros((48, 64, 3), np.uint8), 0.4, [], VP)], out, bitrate=500_000)
    assert list(tmp_path.iterdir()) == []


def test_scene_clip_closes_source_on_any_failure(monkeypatch):
    closed = []

    class Source:
        duration = 5.0

        def subclipped(self, *a):
            raise RuntimeError("decode failed")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(compose, "VideoFileClip", lambda *a, **kw: Source())
    with pytest.raises(RuntimeError, match="decode failed"):
        scene_clip("x.webm", Timeline(viewport=VP, start=0.0, end=2.0, steps=[], captions=[],
                                       cursor=[], clicks=[], highlights=[]), [], Style())
    assert closed == [True]


def test_write_video_rejects_mixed_frame_sizes(tmp_path):
    """Mixed sizes would reach one raw-video writer and give a short, garbled mp4."""
    big = image_clip(np.zeros((48, 64, 3), np.uint8), 0.4, [], VP)
    small = image_clip(np.zeros((24, 32, 3), np.uint8), 0.4, [], (32, 24))
    out = tmp_path / "demo.mp4"
    with pytest.raises(ValueError, match=r"frame sizes differ: 64x48 and 32x24"):
        write_video([big, small], out, bitrate=None)
    assert list(tmp_path.iterdir()) == []


# --- the timing block -----------------------------------------------------------

def look(**timing):
    from annai.settings import Settings, Timing
    return Settings(timing=Timing(**timing))


def test_constants_alias_the_defaults():
    from annai.settings import DEFAULT_SETTINGS
    t = DEFAULT_SETTINGS.timing
    assert (FADE, CAPTION_FADE, RIPPLE) == (t.fade, t.caption_fade, t.ripple)
    assert (compose.DEFAULT_HOLD, compose.CARD_HOLD) == (t.still_hold, t.card_hold)


def test_stage_inputs_defaults():
    s = compose.StageInputs()
    assert (s.geo, s.backgrounds, s.force_staged, s.plan, s.rects) == (None, (), False, None, None)


def test_fade_zero_is_a_hard_cut(grey_mp4):
    from moviepy import VideoFileClip
    source = VideoFileClip(str(grey_mp4), audio=False)
    clip = scene_clip(grey_mp4, tl(), [], Style(), look(fade=0), compose.StageInputs())
    try:
        assert np.array_equal(clip.get_frame(0), source.get_frame(0))
        assert np.array_equal(clip.get_frame(1.96), source.get_frame(1.96))
    finally:
        compose.close_clip(clip)
        source.close()


def test_fade_length_from_timing(grey_mp4):
    clip = scene_clip(grey_mp4, tl(), [], Style(), look(fade=1.0))
    try:
        assert abs(float(clip.get_frame(0.5)[24, 32].mean()) - GREY / 2) < 12
        assert is_grey(clip.get_frame(1.0)[24, 32])
    finally:
        compose.close_clip(clip)


def test_image_clip_fade_and_caption_fade_from_timing(red_png):
    still = np.full((48, 64, 3), 200, np.uint8)
    x, y = caption_position((40, 40), VP)
    clip = image_clip(still, 2.0, [(0.5, 2.0, red_png)], VP, look(fade=0, caption_fade=0))
    try:
        assert tuple(int(v) for v in clip.get_frame(0)[2, 2]) == (200, 200, 200)
        assert tuple(int(v) for v in clip.get_frame(0.5)[y + 5, x + 20]) == (255, 0, 0)  # no fade-in
    finally:
        compose.close_clip(clip)
    clip = image_clip(still, 2.0, [(0.5, 2.0, red_png)], VP, look(fade=0, caption_fade=0.5))
    try:
        assert 70 < clip.get_frame(0.75)[y + 5, x + 20][1] < 130  # half way through its fade-in
    finally:
        compose.close_clip(clip)


def test_ripple_frames_span_timing_ripple(grey_mp4, monkeypatch):
    colours = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    sprites = tuple(np.dstack([np.full((5, 5, 3), c, np.uint8), np.full((5, 5), 255, np.uint8)])
                    for c in colours)
    monkeypatch.setattr(compose, "ripple_sprites", lambda accent, scale=1.0: sprites)
    t = tl(clicks=[(0.2, 32.0, 24.0)])
    clip = scene_clip(grey_mp4, t, [], Style(), look(fade=0, ripple=1.2))
    try:
        for i, colour in enumerate(colours):  # each frame lasts 1.2 / 4 = 0.3 s
            px = clip.get_frame(0.2 + 0.3 * i + 0.15)[24, 32]
            assert tuple(int(v) for v in px) == colour, i
        assert is_grey(clip.get_frame(0.2 + 1.2 + 0.05)[24, 32])
    finally:
        compose.close_clip(clip)


# --- the cursor block -------------------------------------------------------------

def cursor_look(**kw):
    from annai.settings import CursorLook
    return Settings(timing=look(fade=0).timing, cursor=CursorLook(**kw))


def white_pixels(frame):
    return int(((frame[..., 0] > 240) & (frame[..., 1] > 240) & (frame[..., 2] > 240)).sum())


def test_cursor_none_draws_no_cursor(grey_mp4):
    t = tl(cursor=[(0.1, 20.0, 10.0), (1.2, 40.0, 10.0)])
    shown = scene_clip(grey_mp4, t, [], Style(), cursor_look())
    hidden = scene_clip(grey_mp4, t, [], Style(), cursor_look(style="none"))
    try:
        assert white_pixels(shown.get_frame(1.5)) > 20
        assert white_pixels(hidden.get_frame(1.5)) == 0
        assert (hidden.get_frame(1.5) == GREY).all()
    finally:
        compose.close_clip(shown)
        compose.close_clip(hidden)


@pytest.mark.parametrize("style", ["hand", "dot"])
def test_cursor_style_hotspot_sits_on_the_pointer(grey_mp4, style):
    t = tl(cursor=[(0.1, 30.0, 20.0)])
    clip = scene_clip(grey_mp4, t, [], Style(), cursor_look(style=style, size=1.0))
    try:
        f = clip.get_frame(1.0).astype(int)
        # the pointer's own pixel is covered by the sprite; just above the sprite's top
        # (the fingertip, or the dot's rim, radius 10) the page is untouched
        above = {"hand": 6, "dot": 14}[style]
        assert (abs(f[20, 30] - GREY) > 30).any()
        assert is_grey(f[20 - above, 30], tol=4)
        if style == "dot":
            assert f[20 - 10, 30].min() > 200  # the white rim, 10 px above the centre
    finally:
        compose.close_clip(clip)


def test_cursor_none_still_draws_the_ripple(grey_mp4):
    t = tl(cursor=[(0.1, 32.0, 24.0)], clicks=[(0.5, 32.0, 24.0)])
    clicked = scene_clip(grey_mp4, t, [], Style(accent="#0000ff"), cursor_look(style="none"))
    plain = scene_clip(grey_mp4, tl(cursor=[(0.1, 32.0, 24.0)]), [], Style(accent="#0000ff"),
                       cursor_look(style="none"))
    try:
        f = clicked.get_frame(0.5 + 0.01)
        assert not (f == plain.get_frame(0.5 + 0.01)).all()  # the ripple is drawn
        assert white_pixels(f) == 0  # and no cursor
    finally:
        compose.close_clip(clicked)
        compose.close_clip(plain)


def test_cursor_size_changes_the_footprint(grey_mp4):
    t = tl(cursor=[(0.1, 10.0, 5.0)])
    small = scene_clip(grey_mp4, t, [], Style(), cursor_look(size=0.5))
    big = scene_clip(grey_mp4, t, [], Style(), cursor_look(size=1.5))
    try:
        assert white_pixels(big.get_frame(1.0)) > 2 * white_pixels(small.get_frame(1.0)) > 0
    finally:
        compose.close_clip(small)
        compose.close_clip(big)


def test_ripple_off_equals_no_clicks(grey_mp4):
    with_click = tl(clicks=[(0.5, 32.0, 24.0)])
    none = tl()
    a = scene_clip(grey_mp4, with_click, [], Style(), cursor_look(ripple=False))
    b = scene_clip(grey_mp4, none, [], Style(), cursor_look())
    c = scene_clip(grey_mp4, with_click, [], Style(), cursor_look())
    try:
        assert (a.get_frame(0.6) == b.get_frame(0.6)).all()
        assert not (c.get_frame(0.6) == b.get_frame(0.6)).all()  # the switch is what matters
    finally:
        for clip in (a, b, c):
            compose.close_clip(clip)


def test_ripple_color_overrides_the_accent(grey_mp4):
    t = tl(clicks=[(0.5, 32.0, 24.0)])
    clip = scene_clip(grey_mp4, t, [], Style(accent="#0000ff"), cursor_look(ripple_color="#00ff00"))
    plain = scene_clip(grey_mp4, t, [], Style(accent="#0000ff"), cursor_look())
    try:
        f = clip.get_frame(0.5 + 0.01).astype(int)
        diff = f - GREY
        assert diff[..., 1].max() > 40 and diff[..., 2].max() < 10  # green ring, no blue
        g = plain.get_frame(0.5 + 0.01).astype(int) - GREY
        assert g[..., 2].max() > 40 and g[..., 1].max() < 10  # the accent without the override
    finally:
        compose.close_clip(clip)
        compose.close_clip(plain)


def test_scene_override_hides_the_cursor_in_that_scene_only(tmp_path, grey_mp4):
    from annai.models import load_scenario
    from annai.settings import effective_settings
    import yaml
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", "scenes": {
        "a": {"steps": [{"go": "/"}], "style": {"cursor": {"style": "none"}}},
        "b": {"steps": [{"go": "/"}]}}}))
    sc = load_scenario(path)
    t = tl(cursor=[(0.1, 20.0, 10.0)])
    a = scene_clip(grey_mp4, t, [], Style(), effective_settings(sc, "a"))
    b = scene_clip(grey_mp4, t, [], Style(), effective_settings(sc, "b"))
    try:
        assert white_pixels(a.get_frame(1.5)) == 0
        assert white_pixels(b.get_frame(1.5)) > 20
    finally:
        compose.close_clip(a)
        compose.close_clip(b)


# --- the highlight block ----------------------------------------------------------

def hl_look(**kw):
    from annai.settings import HighlightLook
    return Settings(timing=look(fade=0).timing, highlight=HighlightLook(**kw))


def blue_pixels(frame):
    f = frame.astype(int)
    return int(((f[..., 2] - f[..., 0] > 60) & (f[..., 2] - f[..., 1] > 60)).sum())


def test_ring_colour_is_separate_from_the_ripple(grey_mp4):
    h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0)
    t = tl(highlights=[h], clicks=[(1.0, 32.0, 40.0)])
    clip = scene_clip(grey_mp4, t, [], Style(accent="#0000ff"), hl_look(color="#ff0000"))
    try:
        f = clip.get_frame(1.01)
        r, g, b = (int(v) for v in f[24, 17])  # the ring's left border
        assert r > 200 and g < 80 and b < 80
        assert blue_pixels(f) > 5  # the ripple keeps the accent
    finally:
        compose.close_clip(clip)


def test_ring_padding(grey_mp4):
    h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0)
    clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"), hl_look(padding=4))
    plain = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"), hl_look())
    try:
        # the border is 4 px wide from x = 22 - padding: 16..19 by default, 18..21 at padding 4
        r, g, b = (int(v) for v in clip.get_frame(1.0)[24, 21])
        assert b > 200 and r < 80
        assert is_grey(plain.get_frame(1.0)[24, 21])  # inside the default ring
    finally:
        compose.close_clip(clip)
        compose.close_clip(plain)


def test_spotlight_without_ring(grey_mp4):
    h = Highlight(boxes=[(0.5, 22, 19, 20, 10)], until=1.5)
    clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"),
                      hl_look(ring=False, spotlight=True, dim=0.5))
    try:
        assert is_grey(clip.get_frame(0.3)[2, 2])  # before the highlight
        f = clip.get_frame(1.0)
        assert abs(int(f[2, 2, 0]) - GREY // 2) <= 4  # outside: dimmed
        assert is_grey(f[24, 32])  # inside the box
        assert blue_pixels(f) == 0  # no ring
        assert is_grey(clip.get_frame(1.7)[2, 2])  # after it
    finally:
        compose.close_clip(clip)


def test_spotlight_is_drawn_under_the_ring(grey_mp4):
    h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0)
    clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"),
                      hl_look(spotlight=True, dim=0.5))
    try:
        f = clip.get_frame(1.0)
        r, g, b = (int(v) for v in f[24, 17])
        assert b > 200 and r < 80  # the ring is not dimmed
        assert abs(int(f[2, 2, 0]) - GREY // 2) <= 4
    finally:
        compose.close_clip(clip)


def test_ring_and_spotlight_off_draw_nothing(grey_mp4):
    h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0)
    clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"), hl_look(ring=False))
    plain = scene_clip(grey_mp4, tl(), [], Style(accent="#0000ff"), hl_look())
    try:
        assert (clip.get_frame(1.0) == plain.get_frame(1.0)).all()
    finally:
        compose.close_clip(clip)
        compose.close_clip(plain)


# --- scale (output.scale) ------------------------------------------------------

def test_scaled_is_the_identity_at_scale_one():
    t = tl(cursor=[(0.1, 20.0, 10.0)])
    assert scaled(t) is t


def test_scaled_doubles_coordinates_and_the_viewport():
    t = tl(scale=2, cursor=[(0.1, 20.0, 10.5)], clicks=[(0.5, 3.0, 4.0)],
           highlights=[Highlight(boxes=[(0.2, 1.0, 2.0, 30.0, 10.0)], until=1.0)])
    s = scaled(t)
    assert s.viewport == (128, 96) and s.scale == 2
    assert s.cursor == [(0.1, 40.0, 21.0)]
    assert s.clicks == [(0.5, 6.0, 8.0)]
    assert s.highlights == [Highlight(boxes=[(0.2, 2.0, 4.0, 60.0, 20.0)], until=1.0)]
    assert (s.start, s.end, s.steps, s.captions) == (t.start, t.end, t.steps, t.captions)
    assert t.cursor == [(0.1, 20.0, 10.5)]  # the input is untouched


VP2 = (128, 96)  # VP recorded at scale 2


@pytest.fixture(scope="module")
def grey_mp4_2x(tmp_path_factory):
    from moviepy import ColorClip

    path = tmp_path_factory.mktemp("compose2x") / "grey.mp4"
    ColorClip(VP2, color=(GREY, GREY, GREY), duration=2.0).write_videofile(
        str(path), fps=25, codec="libx264", audio=False, logger=None,
        ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "1"],
    )
    return path


def test_scale_two_draws_the_cursor_at_twice_the_logged_point(grey_mp4_2x):
    t = tl(scale=2, cursor=[(0.1, 20.0, 10.0)])
    clip = scene_clip(grey_mp4_2x, t, [], Style())
    sprite = cursor_sprite(scale=2.0)
    hx, hy = cursor_hotspot(scale=2.0)
    dx, dy = 4, 14  # an interior (white) pixel of the 2x arrow, relative to the tip
    assert sprite[hy + dy, hx + dx, 3] > 250 and sprite[hy + dy, hx + dx, 0] > 240
    try:
        assert tuple(clip.size) == VP2
        f = clip.get_frame(1.0)
        assert min(f[20 + dy, 40 + dx]) > 230
        assert is_grey(f[10 + 7, 20 + 2])  # where the 1x cursor would be: untouched
        assert is_grey(f[20 - 3, 40 - 3])  # just outside the tip
    finally:
        compose.close_clip(clip)


def test_scale_two_caption_sits_at_the_bottom_of_the_2x_frame(grey_mp4_2x, tmp_path):
    # A caption PNG rendered at device scale 2: a 64x24 box inside 2x shadow padding (48 px).
    png = tmp_path / "cap2x.png"
    img = Image.new("RGBA", (160, 120), (0, 0, 0, 0))
    img.paste((255, 0, 0, 255), (48, 48, 112, 72))
    img.save(png)
    look = Settings(caption=CaptionLook(margin=4))
    clip = scene_clip(grey_mp4_2x, tl(scale=2), [(0.5, 1.5, png)], Style(), look)
    try:
        f = clip.get_frame(1.0).astype(int)
        # the box's bottom edge is margin * 2 = 8 px above the frame's bottom (96 - 8 = 88)
        r, g, b = f[86, 64]
        assert r > 200 and g < 50 and b < 50
        assert is_grey(f[90, 64])
        assert is_grey(f[60, 64])
    finally:
        compose.close_clip(clip)


# --- staged path ---------------------------------------------------------------------------

VP_EQ = (160, 120)


@pytest.fixture(scope="module")
def pattern_mp4(tmp_path_factory):
    """A 160x120 clip with texture and motion, near-lossless."""
    from moviepy import VideoClip

    yy, xx = np.mgrid[0:VP_EQ[1], 0:VP_EQ[0]]

    def frame(t):
        r = (xx * 1.5 + t * 40) % 256
        g = (yy * 2.0) % 256
        b = ((xx + yy) * 0.8 + 60) % 256
        return np.stack([r, g, b], axis=2).astype(np.uint8)

    path = tmp_path_factory.mktemp("staged") / "pattern.mp4"
    VideoClip(frame_function=frame, duration=2.0).write_videofile(
        str(path), fps=25, codec="libx264", audio=False, logger=None,
        ffmpeg_params=["-pix_fmt", "yuv444p", "-crf", "0"])
    return path


def caption_rgba(path):
    img = Image.new("RGBA", (100, 40), (0, 0, 0, 0))
    img.paste((20, 16, 24, 220), (24, 10, 76, 30))
    img.paste((255, 255, 255, 255), (30, 18, 70, 21))
    img.save(path)
    return path


def equivalence_timeline():
    # The cursor stays in the top half; the caption sits at the bottom (D10 stacking differs).
    cursor = [(round(0.1 + 0.04 * i, 3), 10.0 + 3.0 * i, 6.0 + 0.6 * i) for i in range(35)]
    return tl(viewport=VP_EQ, start=0.0, end=2.0, cursor=cursor, clicks=[(0.7, 70.0, 20.0)],
              highlights=[Highlight(boxes=[(0.3, 60.0, 30.0, 40.0, 20.0),
                                           (1.0, 64.0, 32.0, 40.0, 20.0)], until=1.8)])


def test_staged_identity_matches_pass_through(pattern_mp4, tmp_path):
    from annai.settings import HighlightLook
    from annai.stage import layout

    look = Settings(highlight=HighlightLook(spotlight=True))
    caps = [(0.1, 1.9, caption_rgba(tmp_path / "cap.png"))]
    geo = layout(look, VP_EQ, 1)
    assert geo.passthrough
    plain = scene_clip(pattern_mp4, equivalence_timeline(), caps, Style(), look)
    staged = scene_clip(pattern_mp4, equivalence_timeline(), caps, Style(), look,
                        compose.StageInputs(geo=geo, force_staged=True))
    try:
        assert isinstance(plain, compose.CompositeVideoClip)
        assert not isinstance(staged, compose.CompositeVideoClip)  # one numpy frame path
        assert tuple(staged.size) == tuple(plain.size) == VP_EQ
        assert staged.duration == pytest.approx(plain.duration)
        for t in (0.2, 0.8, 1.6):
            a = plain.get_frame(t).astype(int)
            b = staged.get_frame(t).astype(int)
            mae = np.abs(a - b).mean()
            assert mae <= 1, (t, mae)
            assert np.abs(a - b).max() <= 3, (t, np.abs(a - b).max())
    finally:
        compose.close_clip(plain)
        compose.close_clip(staged)


def test_pass_through_when_geo_is_pass_through(grey_mp4):
    from annai.stage import layout
    from annai.settings import DEFAULT_SETTINGS
    clip = scene_clip(grey_mp4, tl(), [], Style(), DEFAULT_SETTINGS,
                      compose.StageInputs(geo=layout(DEFAULT_SETTINGS, VP, 1)))
    try:
        assert isinstance(clip, compose.CompositeVideoClip)  # the old graph
        assert tuple(clip.size) == VP
    finally:
        compose.close_clip(clip)


def test_staged_scene_in_a_wider_canvas(grey_mp4):
    from annai.settings import resolve
    from annai.stage import layout
    look = resolve({"output": {"size": "128x48"}})
    geo = layout(look, VP, 1)
    clip = scene_clip(grey_mp4, tl(), [], Style(), look, compose.StageInputs(geo=geo))
    try:
        assert tuple(clip.size) == (128, 48)
        f = clip.get_frame(1.0)
        assert f[24, 5].max() < 5 and f[24, 122].max() < 5  # pillars
        assert is_grey(f[24, 64])
        assert clip.get_frame(0).max() < 10  # faded in from black
    finally:
        compose.close_clip(clip)


def test_staged_scene_rejects_frames_of_another_size(grey_mp4):
    from annai.settings import resolve
    from annai.stage import layout
    look = resolve({"output": {"size": "256x96"}})
    geo = layout(look, (128, 96), 1)  # the clip is 64x48
    with pytest.raises(compose.FrameSizeError) as err:
        scene_clip(grey_mp4, tl(viewport=(128, 96)), [], Style(), look, compose.StageInputs(geo=geo))
    assert err.value.size == VP


def test_staged_still_in_a_square_canvas(red_png):
    from annai.settings import resolve
    from annai.stage import layout
    look = resolve({"output": {"size": "64x64"}})
    geo = layout(look, VP, 1)
    page = np.full((VP[1], VP[0], 3), 200, np.uint8)
    clip = image_clip(page, 2.0, [(0.0, 2.0, red_png)], VP, look, compose.StageInputs(geo=geo))
    try:
        assert tuple(clip.size) == (64, 64)
        f = clip.get_frame(1.0)
        assert f[2, 32].max() < 5  # the bar above the page
        assert is_grey(f[20, 5], tol=80) and f[20, 5, 0] == f[20, 5, 1]
        x, y = caption_position((40, 40), (64, 64))
        r, g, b = (int(v) for v in f[min(y + 20, 63), x + 20])
        assert r > 200 and g < 40 and b < 40  # the caption on the canvas
    finally:
        compose.close_clip(clip)


def test_staged_plan_ends_with_a_recording_shorter_than_its_timeline(grey_mp4, red_png):
    """The clip is 2 s, the timeline says 3 s: the caption fades out by the clip's end."""
    from annai.settings import resolve
    from annai.stage import layout
    look = resolve({"output": {"size": "128x48"}, "timing": {"fade": 0}})
    geo = layout(look, VP, 1)
    clip = scene_clip(grey_mp4, tl(end=3.0), [(0.5, 3.0, red_png)], Style(), look,
                      compose.StageInputs(geo=geo))
    try:
        x, y = caption_position((40, 40), geo.canvas)
        cx, cy = x + 20, min(y + 20, 47)
        assert clip.get_frame(1.0)[cy, cx, 0] > 240  # fully shown mid-clip
        r, g, _ = (int(v) for v in clip.get_frame(1.96)[cy, cx])
        assert r < 200 and g > 60  # fading out: grey shows through before the clip ends
    finally:
        compose.close_clip(clip)


# --- zoom and pan (Task 13) ------------------------------------------------------------------

def zoom_look(**kw):
    from annai.settings import resolve
    tree = {"output": {"size": "128x96"}, "timing": {"fade": 0},
            "style.zoom": {"auto": True}}
    for block, values in kw.items():
        tree[block] = values
    return resolve(tree)


def staged_zoom_clip(video, t, captions, look, scene_):
    """``scene_clip`` with the plan and camera rects precomputed, as the builder does."""
    from annai.sprites import parse_color
    from annai.render import safe_accent
    from annai.stage import layout, scene_plan
    geo = layout(look, VP, 1)
    arrays = [(s, e, compose.caption_array(png)) for s, e, png in captions]
    plan, rects = scene_plan(t, scene_, arrays, look, parse_color(safe_accent(Style())), geo)
    clip = scene_clip(video, t, captions, Style(), look,
                      compose.StageInputs(geo=geo, plan=plan, rects=rects))
    return clip, geo, rects


def click_timeline():
    # The click step starts at 0.2 s; the auto move (0.6 s) is done by 0.8 s; the click is
    # logged at 1.0 s, so its ripple plays while zoomed.
    glide = [(round(0.1 + 0.04 * i, 3), 10.0 + 38.0 * i / 20, 40.0 - 28.0 * i / 20)
             for i in range(21)]
    return tl(steps=[(1, 0.2)], cursor=glide, clicks=[(1.0, 48.0, 12.0)])


def changed(frame, tol=12):
    return np.argwhere(np.abs(frame.astype(int) - GREY).max(axis=2) > tol)


def test_zoomed_ripple_and_cursor_hotspot_stay_on_the_click(grey_mp4):
    from annai.camera import rect_at
    from annai.stage import map_point

    # The ripple's first frame (1.0 to 1.0875 s) is a small ring around the click, not cut
    # by the page edge: its centre is the mean of its pixels. Sprites are placed on the
    # clicked pixel, so the expected point is that pixel's centre.
    t = 1.0
    look = zoom_look(**{"style.cursor": {"style": "none"}})
    clip, geo, rects = staged_zoom_clip(grey_mp4, click_timeline(), [], look,
                                        scene({"click": "#a"}))
    try:
        assert rects is not None
        rect = rect_at(rects, t)
        assert geo.page[0] / rect[2] == pytest.approx(1.8)
        ex, ey = map_point(rect, geo, 48.5, 12.5)
        ys, xs = changed(clip.get_frame(t)).T  # the ripple alone
        assert len(xs) > 20
        assert 0 < xs.min() and xs.max() < geo.canvas[0] - 1 and 0 < ys.min()  # whole ring
        assert abs(xs.mean() + 0.5 - ex) <= 2 and abs(ys.mean() + 0.5 - ey) <= 2
    finally:
        compose.close_clip(clip)

    t = 1.1
    look = zoom_look(**{"style.cursor": {"ripple": False}})
    clip, geo, rects = staged_zoom_clip(grey_mp4, click_timeline(), [], look,
                                        scene({"click": "#a"}))
    try:
        rect = rect_at(rects, t)
        hx, hy = CURSOR_HOTSPOT
        sy, sx = np.argwhere(cursor_sprite()[..., 3] > 128).min(axis=0)
        assert (sx, sy) == (hx, hy)  # the hotspot is the arrow's tip: its top-left pixel
        ex, ey = map_point(rect, geo, 48.0, 12.0)  # the hotspot pixel's top-left corner
        ys, xs = changed(clip.get_frame(t)).T  # the cursor alone
        assert abs(xs.min() - ex) <= 2 and abs(ys.min() - ey) <= 2
    finally:
        compose.close_clip(clip)


def test_caption_stays_put_under_zoom(grey_mp4, red_png):
    from annai.stage import layout
    caps = [(0.0, 2.0, red_png)]
    zoomed, geo, rects = staged_zoom_clip(grey_mp4, click_timeline(), caps, zoom_look(),
                                          scene({"click": "#a"}))
    flat = scene_clip(grey_mp4, click_timeline(), caps, Style(), zoom_look(),
                      compose.StageInputs(geo=layout(zoom_look(), VP, 1)))
    try:
        assert rects is not None
        x, y = caption_position((40, 40), geo.canvas, u=geo.u)
        box = (slice(max(y, 0) + 26, y + 40), slice(x + 2, x + 38))  # below the cursor
        a = zoomed.get_frame(1.1)[box].copy()
        b = flat.get_frame(1.1)[box]
        assert (a[..., 0] > 240).all() and (a[..., 1] < 20).all()
        assert np.array_equal(a, b)
    finally:
        compose.close_clip(zoomed)
        compose.close_clip(flat)


def test_ring_stays_on_the_box_edges_under_zoom(grey_mp4):
    from annai.camera import rect_at
    from annai.overlay import blend
    from annai.stage import map_point

    green = (0, 255, 0)
    look = zoom_look(**{"style.highlight": {"color": "#00ff00"},
                        "style.cursor": {"style": "none"}})
    ring = Highlight(boxes=[(0.2, 20.0, 16.0, 24.0, 16.0)], until=2.0)
    t_ = tl(steps=[(1, 0.2)], highlights=[ring])
    clip, geo, rects = staged_zoom_clip(grey_mp4, t_, [], look,
                                        scene({"highlight": ".box", "zoom": 1.5}))
    try:
        t = 1.2
        rect = rect_at(rects, t)
        assert geo.page[0] / rect[2] == pytest.approx(1.5)
        # where the ring is on the page, unzoomed: draw the plan's blits on a grey page
        page = np.full((VP[1], VP[0], 3), GREY, np.uint8)
        for b in clip_plan(t_, look, geo).page_blits(t):
            blend(page, b)
        is_green = lambda px: px[1] > 200 and px[0] < 80  # noqa: E731
        row, col = 24, 32  # through the box's centre
        xs = [x for x in range(VP[0]) if is_green(page[row, x])]
        ys = [y for y in range(VP[1]) if is_green(page[y, col])]
        edges = [(xs[0], row), (xs[-1], row), (col, ys[0]), (col, ys[-1])]
        frame = clip.get_frame(t)
        for px, py in edges:
            ox, oy = map_point(rect, geo, px + 0.5, py + 0.5)
            win = frame[int(oy) - 2:int(oy) + 3, int(ox) - 2:int(ox) + 3].reshape(-1, 3)
            assert any(is_green(p) for p in win), (px, py, ox, oy)
    finally:
        compose.close_clip(clip)


def clip_plan(t_, look, geo):
    from annai.render import safe_accent
    from annai.sprites import parse_color
    from annai.stage import scene_plan
    return scene_plan(t_, None, [], look, parse_color(safe_accent(Style())), geo)[0]


def test_camera_rects_stage_a_pass_through_geometry(grey_mp4):
    from annai.settings import DEFAULT_SETTINGS
    from annai.stage import layout
    geo = layout(DEFAULT_SETTINGS, VP, 1)
    assert geo.passthrough
    rects = np.array([(16.0, 12.0, 32.0, 24.0)] * 50)
    assert compose._passthrough(compose.StageInputs(geo=geo))
    assert not compose._passthrough(compose.StageInputs(geo=geo, rects=rects))
    clip = scene_clip(grey_mp4, tl(), [], Style(), DEFAULT_SETTINGS,
                      compose.StageInputs(geo=geo, rects=rects, plan=clip_plan(tl(), DEFAULT_SETTINGS, geo)))
    try:
        assert not isinstance(clip, compose.CompositeVideoClip)
        assert tuple(clip.size) == VP
    finally:
        compose.close_clip(clip)


def two_clips():
    return [ColorClip(VP, color=(200, 30, 30), duration=1.0), ColorClip(VP, color=(30, 30, 200), duration=1.0)]


def duration_of(path):
    h, m, sec = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe(path)).groups()
    return int(h) * 3600 + int(m) * 60 + float(sec)


def test_write_outputs_mp4_webm_gif(tmp_path):
    outs = {f: tmp_path / "out" / f"demo.{f}" for f in ("mp4", "webm", "gif")}
    write_outputs(two_clips(), outs, bitrate=None, gif_width=32, gif_fps=10)
    assert sorted(p.name for p in outs["mp4"].parent.iterdir()) == ["demo.gif", "demo.mp4", "demo.webm"]
    mp4, webm, gif = (probe(outs[f]) for f in ("mp4", "webm", "gif"))
    assert "h264" in mp4 and "25 fps" in mp4 and "64x48" in mp4
    assert "vp9" in webm and "64x48" in webm and "Audio" not in webm
    assert "gif" in gif and "32x24" in gif and "10 fps" in gif
    for f in ("mp4", "webm", "gif"):
        assert duration_of(outs[f]) == pytest.approx(2.0, abs=0.15)


def test_write_outputs_gif_loops_and_has_no_audio(tmp_path):
    outs = {"mp4": tmp_path / "d.mp4", "gif": tmp_path / "d.gif"}
    write_outputs(two_clips(), outs, bitrate=None, gif_width=32, gif_fps=5)
    assert outs["gif"].read_bytes()[:6] == b"GIF89a"
    assert b"NETSCAPE2.0" in outs["gif"].read_bytes()  # the loop extension: loops forever


def test_write_outputs_failed_transcode_keeps_previous_outputs(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    (out / "demo.mp4").write_bytes(b"old mp4")
    (out / "demo.json").write_bytes(b"old json")
    real = compose.transcode

    def flaky(src, dst, fmt, **kw):
        if fmt == "gif":
            dst.write_bytes(b"half")
            raise RuntimeError("ffmpeg failed writing demo.gif: boom")
        real(src, dst, fmt, **kw)

    monkeypatch.setattr(compose, "transcode", flaky)
    outs = {f: out / f"demo.{f}" for f in ("mp4", "webm", "gif")}
    with pytest.raises(RuntimeError, match="boom"):
        write_outputs(two_clips(), outs, bitrate=None, gif_width=32, gif_fps=10)
    assert sorted(p.name for p in out.iterdir()) == ["demo.json", "demo.mp4"]
    assert (out / "demo.mp4").read_bytes() == b"old mp4"
    assert (out / "demo.json").read_bytes() == b"old json"


def test_transcode_failure_carries_ffmpeg_stderr(tmp_path):
    bad = tmp_path / "not.mp4"
    bad.write_bytes(b"nope")
    with pytest.raises(RuntimeError, match="ffmpeg failed writing x.gif"):
        compose.transcode(bad, tmp_path / "x.gif", "gif", gif_width=32, gif_fps=10, has_audio=False)


def test_webm_without_vp9_encoder_is_a_build_error(tmp_path, monkeypatch):
    from annai.builder import BuildError
    monkeypatch.setattr(compose, "_has_encoder", lambda name: False)
    outs = {"mp4": tmp_path / "d.mp4", "webm": tmp_path / "d.webm"}
    with pytest.raises(BuildError, match="this ffmpeg has no libvpx-vp9 encoder; drop webm from output.formats"):
        write_outputs(two_clips(), outs, bitrate=None, gif_width=32, gif_fps=10)
    assert list(tmp_path.iterdir()) == []


def test_transcode_is_an_argv_list_without_a_shell(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(compose.subprocess, "run", fake_run)
    src, dst = tmp_path / "a b; rm -rf.mp4", tmp_path / "x y.webm"
    compose.transcode(src, dst, "webm", gif_width=0, gif_fps=0, has_audio=True)
    assert isinstance(seen["cmd"], list) and not seen["kw"].get("shell")
    assert str(src) in seen["cmd"] and str(dst) == seen["cmd"][-1]
    assert "libopus" in seen["cmd"] and "libvpx-vp9" in seen["cmd"]


# --- voice freezes ----------------------------------------------------------------------------

def cursor_x(frame, y=17):
    """The leftmost white column of the cursor's body on row ``y`` (None: not there)."""
    cols = np.flatnonzero(frame[y, :, :].min(axis=1) > 230)
    return int(cols[0]) if len(cols) else None


@pytest.mark.parametrize("staged", [False, True])
def test_freeze_holds_the_frame_and_the_cursor_resumes(grey_mp4, staged):
    from annai.settings import DEFAULT_SETTINGS
    from annai.stage import layout
    stage = (compose.StageInputs(geo=layout(DEFAULT_SETTINGS, VP, 1), force_staged=True)
             if staged else None)
    glide = [(round(0.2 + i * TICK, 3), 10.0 + i, 10.0) for i in range(36)]  # x 10 -> 45
    t = tl(cursor=glide)
    plain = scene_clip(grey_mp4, t, [], Style(), stage=stage)
    frozen = scene_clip(grey_mp4, t, [], Style(), stage=stage, freezes=[(0.8, 0.5)])
    try:
        assert frozen.duration == pytest.approx(plain.duration + 0.5, abs=0.05)
        held = plain.get_frame(0.8).copy()
        for out in (0.8, 0.96, 1.12, 1.28):  # the freeze: the same frame throughout
            assert np.array_equal(frozen.get_frame(out), held)
        x_hold = cursor_x(held)
        assert x_hold is not None
        after = frozen.get_frame(1.5)  # source 1.0: the glide goes on from where it stopped
        assert np.array_equal(after, plain.get_frame(1.0))
        assert cursor_x(after) > x_hold
        # the fade-out is at the new end, not at the old one
        assert frozen.get_frame(frozen.duration - 0.01).max() < 40
        assert is_grey(frozen.get_frame(plain.duration - 0.01)[2, 2])
    finally:
        compose.close_clip(plain), compose.close_clip(frozen)


def test_image_clip_freeze_extends_it(red_png):
    clip = image_clip(np.full((48, 64, 3), 128, np.uint8), 2.0, [(0.0, 2.0, red_png)], VP,
                      freezes=[(1.0, 1.0)])
    try:
        assert clip.duration == pytest.approx(3.0)
        assert np.array_equal(clip.get_frame(1.5), clip.get_frame(1.0))
    finally:
        compose.close_clip(clip)


def test_no_freezes_is_the_same_clip_graph(grey_mp4):
    a = scene_clip(grey_mp4, tl(), [], Style())
    b = scene_clip(grey_mp4, tl(), [], Style(), freezes=[])
    try:
        assert a.duration == b.duration
        assert np.array_equal(a.get_frame(1.0), b.get_frame(1.0))
    finally:
        compose.close_clip(a), compose.close_clip(b)


def test_ring_runs_carry_the_element_radius_and_scaled_multiplies_it():
    h = Highlight(boxes=[(1.0, 0, 0, 20, 10), (1.5, 10, 0, 30, 10)], until=3.0, radius=4.0)
    assert [r.radius for r in ring_runs(h, 0.0, 10.0)] == [4.0, 4.0]  # per element, every run
    old = Highlight(boxes=[(1.0, 0, 0, 20, 10)], until=3.0)  # a timeline from before the radius
    assert old.radius is None and ring_runs(old, 0.0, 10.0)[0].radius is None
    tl = Timeline(viewport=(100, 50), start=0.0, end=3.0, steps=[], captions=[], cursor=[],
                  clicks=[], highlights=[h, old], scale=2)
    got = scaled(tl).highlights
    assert [g.radius for g in got] == [8.0, None]


def test_the_recorded_radius_reaches_the_ring(grey_mp4):
    frames = {}
    for radius in (0.0, 9.0, None):
        h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0, radius=radius)
        clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(accent="#0000ff"))
        try:
            frames[radius] = clip.get_frame(1.0)
        finally:
            compose.close_clip(clip)
    # a square ring (radius 0) and a rounded one paint the top-left corner differently
    cx, cy = 22 - 6, 19 - 6
    corner = lambda f: f[cy - 2:cy + 3, cx - 2:cx + 3].astype(int)  # noqa: E731
    assert np.abs(corner(frames[0.0]) - corner(frames[9.0])).max() > 20
    assert not (frames[9.0] == frames[None]).all()


def test_the_recorded_radius_reaches_the_spotlight(grey_mp4, monkeypatch):
    from annai import spotlight
    from annai.settings import HighlightLook
    look = Settings(highlight=HighlightLook(spotlight=True))
    seen = []
    real = spotlight.apply_spotlight
    monkeypatch.setattr(spotlight, "apply_spotlight",
                        lambda *a, **k: (seen.append(a[4]), real(*a, **k))[1])
    for radius in (0.0, 9.0, None):
        h = Highlight(boxes=[(0.0, 22, 19, 20, 10)], until=2.0, radius=radius)
        clip = scene_clip(grey_mp4, tl(highlights=[h]), [], Style(), look)
        try:
            clip.get_frame(1.0)
        finally:
            compose.close_clip(clip)
    pad = look.highlight.padding
    assert seen == [pad, 9 + pad, 10]  # the element's radius plus padding, or the fixed one

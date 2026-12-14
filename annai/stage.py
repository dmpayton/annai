"""Canvas geometry: the output size and where the recorded page sits on it (pure functions).

The canvas is ``output.size`` / ``output.aspect`` (spec 5.2), else the recording itself
(``viewport x scale``). The page is contained in the canvas, never cropped, and centred."""

from dataclasses import dataclass

from annai.settings import SIZE_PRESETS, OutputLook, Settings

_SHORT_SIDE = {"720p": 720, "1080p": 1080, "1440p": 1440, "4k": 2160}
assert set(_SHORT_SIDE) == set(SIZE_PRESETS)
_RATIOS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}


def _even(x: float) -> int:
    """The nearest even integer (at least 2)."""
    return max(2, 2 * round(x / 2))


def canvas_size(output: OutputLook, viewport: tuple[int, int], scale: int) -> tuple[int, int]:
    """The output ``(width, height)`` in px, both even.

    A preset sets the short side, ``aspect`` the other (default ``16:9``); ``aspect`` without a
    size keeps the recorded short side; ``WxH`` is taken as is; nothing set is the recording."""
    recorded = (viewport[0] * scale, viewport[1] * scale)
    if output.size is not None and output.size not in _SHORT_SIDE:
        width, height = output.size.lower().split("x")
        return int(width), int(height)
    if output.size is None and output.aspect is None:
        return recorded
    short = _SHORT_SIDE[output.size] if output.size else min(recorded)
    rw, rh = _RATIOS[output.aspect or "16:9"]
    if rw >= rh:  # landscape or square: height is the short side
        return _even(short * rw / rh), _even(short)
    return _even(short), _even(short * rh / rw)


@dataclass(frozen=True)
class Geometry:
    """Where the page goes. ``canvas`` and ``content`` are in output px; ``page`` is the recorded
    size (``viewport x scale``); ``u`` is the UI scale (``min(canvas) / min(viewport)``);
    ``content`` is ``(x, y, w, h)`` of the page on the canvas; ``window`` (the chrome around the
    content, ``(x, y, w, h)``), ``bar`` and ``radius`` come with the frame. ``passthrough``: the
    canvas is the recording and nothing is drawn around it."""
    canvas: tuple[int, int]
    page: tuple[int, int]
    u: float
    content: tuple[int, int, int, int]
    window: tuple[int, int, int, int] | None
    bar: int
    radius: int
    passthrough: bool


def layout(settings: Settings, viewport: tuple[int, int], scale: int) -> Geometry:
    """Contain the page in the canvas (no window and no padding yet), centred."""
    width, height = canvas_size(settings.output, viewport, scale)
    page = (viewport[0] * scale, viewport[1] * scale)
    k = min(width / page[0], height / page[1])
    cw, ch = _even(page[0] * k), _even(page[1] * k)
    return Geometry(
        canvas=(width, height), page=page, u=min(width, height) / min(viewport),
        content=((width - cw) // 2, (height - ch) // 2, cw, ch),
        window=None, bar=0, radius=0, passthrough=(width, height) == page)

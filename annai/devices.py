"""Devices: which device a scene is filmed on, and the viewport that gives it."""

from annai.models import Scenario, Scene

TOUCH = ("phone", "tablet")
DEFAULT_VIEWPORTS = {"phone": (390, 844), "tablet": (820, 1180)}
PHONE_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Mobile Safari/537.36")
TABLET_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Safari/537.36")
_EMAIL_SUFFIXES = (".eml",)
# Stills Chromium renders (the blur selectors apply to them); anything else is a raster.
MARKUP_STILLS = (".html", ".htm", ".svg")
# The bars at the top of a device's screen, in CSS px of the screen: the status bar (clock,
# signal, Wi-Fi, battery) on every touch scene but a raster still, then a web scene's
# address bar or an email scene's header strip. The page gets the rest of the screen.
STATUS_BAR = {"phone": 28, "tablet": 24}
ADDRESS_BAR = 44
TOUCH_MAIL_HEADER = 64


def scene_device(sc: Scenario, scene: str) -> str:
    """The device a scene is filmed on: the scene's own, else the scenario's, else desktop.
    Cards are always desktop."""
    if scene in ("_intro", "_outro"):
        return "desktop"
    return sc.scenes[scene].device or sc.device or "desktop"


def is_touch(device: str) -> bool:
    return device in TOUCH


def device_viewport(sc: Scenario, scene: str) -> tuple[int, int]:
    """The scenario's viewport for a desktop scene; a touch scene's device screen size
    (``devices.<name>.viewport``), bars included."""
    device = scene_device(sc, scene)
    if not is_touch(device):
        return sc.viewport
    return sc.devices.get(device, DEFAULT_VIEWPORTS[device])


def top_strips(sc: Scenario, scene: str) -> tuple[tuple[str, int], ...]:
    """The bars over a touch scene's page, top down, as ``(kind, CSS px)``: ``status``, then
    ``address`` for a web scene (not with ``url: false``) or ``mail`` for an email scene. An
    HTML or SVG still has the status bar only, a raster still (a full-screen screenshot with
    its own status bar) none; a desktop scene none."""
    device = scene_device(sc, scene)
    if not is_touch(device):
        return ()
    s = sc.scenes[scene]
    status = ("status", STATUS_BAR[device])
    if is_email(s):
        return (status, ("mail", TOUCH_MAIL_HEADER))
    if s.sms is not None:
        return (status,)
    if s.still is not None:
        return (status,) if s.still.suffix.lower() in MARKUP_STILLS else ()
    from annai.settings import effective_settings  # settings imports this module
    if effective_settings(sc).frame.url is False:  # video-wide, like the desktop URL field
        return (status,)
    return (status, ("address", ADDRESS_BAR))


def page_viewport(sc: Scenario, scene: str) -> tuple[int, int]:
    """The CSS viewport a scene's page is filmed or rendered at: the scenario's for desktop,
    the device screen less its ``top_strips`` for a touch scene."""
    width, height = device_viewport(sc, scene)
    if not is_touch(scene_device(sc, scene)):
        return width, height
    return width, height - sum(px for _, px in top_strips(sc, scene))


def min_screen_height(device: str) -> int:
    """The shortest screen a device may have: its tallest bars plus a 2 px page."""
    return STATUS_BAR[device] + max(ADDRESS_BAR, TOUCH_MAIL_HEADER) + 2


def context_options(device: str, viewport: tuple[int, int], scale: int,
                    screen: tuple[int, int] | None = None) -> dict:
    """The ``browser.new_context`` options for filming on ``device`` at ``viewport`` (CSS px,
    the page) and ``output.scale``. Desktop gets exactly the options it always had; a touch
    device adds mobile emulation, touch events, its user agent and its ``screen`` size (the
    page's when not given)."""
    width, height = viewport
    options: dict = {
        "viewport": {"width": width, "height": height},
        "device_scale_factor": scale,
        "record_video_size": {"width": width * scale, "height": height * scale},
    }
    if is_touch(device):
        sw, sh = screen or viewport
        options.update(is_mobile=True, has_touch=True,
                       user_agent=PHONE_UA if device == "phone" else TABLET_UA,
                       screen={"width": sw, "height": sh})
    return options


def is_email(scene: Scene) -> bool:
    """An email scene: an ``email:`` header, or an ``.eml`` still."""
    return scene.email is not None or (
        scene.still is not None and scene.still.suffix.lower() in _EMAIL_SUFFIXES)


def scene_window(sc: Scenario, scene: str | None) -> str | None:
    """The frame window a scene is drawn in when it is not the video's: its device for a touch
    scene, ``mail`` for a desktop email scene, else None (cards and ``None`` too). These are
    internal ``style.frame.window`` values: a scenario cannot write them."""
    if scene is None or scene not in sc.scenes:
        return None
    device = scene_device(sc, scene)
    if is_touch(device):
        return device
    return "mail" if is_email(sc.scenes[scene]) else None

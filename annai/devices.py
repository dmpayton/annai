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


def scene_device(sc: Scenario, scene: str) -> str:
    """The device a scene is filmed on: the scene's own, else the scenario's, else desktop.
    Cards are always desktop."""
    if scene in ("_intro", "_outro"):
        return "desktop"
    return sc.scenes[scene].device or sc.device or "desktop"


def is_touch(device: str) -> bool:
    return device in TOUCH


def device_viewport(sc: Scenario, scene: str) -> tuple[int, int]:
    """The CSS viewport a scene is filmed at: the scenario's for desktop, the device's else."""
    device = scene_device(sc, scene)
    if not is_touch(device):
        return sc.viewport
    return sc.devices.get(device, DEFAULT_VIEWPORTS[device])


def context_options(device: str, viewport: tuple[int, int], scale: int) -> dict:
    """The ``browser.new_context`` options for filming on ``device`` at ``viewport`` (CSS px)
    and ``output.scale``. Desktop gets exactly the options it always had; a touch device adds
    mobile emulation, touch events and its user agent."""
    width, height = viewport
    options: dict = {
        "viewport": {"width": width, "height": height},
        "device_scale_factor": scale,
        "record_video_size": {"width": width * scale, "height": height * scale},
    }
    if is_touch(device):
        options.update(is_mobile=True, has_touch=True,
                       user_agent=PHONE_UA if device == "phone" else TABLET_UA)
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

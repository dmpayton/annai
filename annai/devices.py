"""Devices: which device a scene is filmed on, and the viewport that gives it."""

from annai.models import Scenario, Scene

TOUCH = ("phone", "tablet")
DEFAULT_VIEWPORTS = {"phone": (390, 844), "tablet": (820, 1180)}
PHONE_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Mobile Safari/537.36")
TABLET_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Safari/537.36")
_EMAIL_SUFFIXES = (".eml",)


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


def is_email(scene: Scene) -> bool:
    """An email scene: an ``email:`` header, or an ``.eml`` still."""
    return scene.email is not None or (
        scene.still is not None and scene.still.suffix.lower() in _EMAIL_SUFFIXES)

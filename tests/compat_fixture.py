"""The compat fixture project and its golden values, shared by the compatibility guards.

The GOLDEN_* values were computed on the code before any customization work. A task that
changes one of them is wrong: new features must leave the default path byte for byte alone.
See tests/test_compat.py for how the frame goldens are checked and regenerated."""

import shutil
from pathlib import Path

# The state/ files are force-added (git add -f): clips/ and out/ are git-ignored.
FIXTURE = Path(__file__).parent / "fixtures" / "compat"
VP = (64, 48)
NAMES = ["_intro", "inbox", "compose", "email", "_outro"]
TIMES = (0.2, 0.8, 1.6)

GOLDEN_RECORD: dict[str, str | None] = {'_intro': None,
 'inbox': '47c27ef59db3fd1547c71d55c3d292f857303e684c7fa7167d51b6d4411446be',
 'compose': '780e749808bda7726c2b744e13e21d4ec4f7faadbbada3f0d3f5e1e22aff0112',
 'email': None,
 '_outro': None}
GOLDEN_COMPOSE: dict[str, str] = {'_intro': '7e8e8d61ef6dbb624a729adad1d6b1c0a2bcf33f6189682ae1450d07cdcd5ea2',
 'inbox': '747f916d9028c27043a6a51244e71f882828d5139977a3b906aca50f30981fea',
 'compose': '6f22e82376b096d9c3833de8e835d0a90e013173d4fc7a823caad4393d75d34f',
 'email': '836917b7c2e962c2770ff345c7245d5b90c443d9e89b920196567a0e2bf44f09',
 '_outro': 'bc3acbf3bc6df6bed5fead62962142cbaca29f5fb0aad556c04908775d11e3d8'}
GOLDEN_RENDER: dict[str, str] = {'caption': '5cc981883166f8a230281b49eebb88b0ed12dd88a98518e8fcaf4747428c6d99',
 'intro': '8f1c8dc14b873fe276e8b8b0c4f3e23b70527150584833d140ad614a85d730f2'}
GOLDEN_FRAMES: dict[str, list[str]] = {'scene': ['8732b21349ac1022ef33ff5b9639ea6af9977e8fdb81ff31f33c676018d88a92',
           '2aaab1fea1c3d20d0325b708908bb1dd10b292ba0429bc529f16eccaa9a5fdc8',
           '3f33b4deb76082df7025f747280e47be9173be5b4ba6058e77a64fb06dfad324'],
 'card': ['7756182b59fbbaed42faaee214b872e3586195ef37c273f650d1210e387b90fb',
          '9ffae0011b5828959cd7500f23f9b1ebc6645a63eb223e5e7d7019cd064977e7',
          '8c3560e60a9097e2d3cbbd356b96181cba9787ee3930580886358d7ac7900ffb'],
 'still': ['ee82bcf8a62d1279a94c4a62e66fed8fd409b6e117bdabc8fd6c140ff0196f36',
           '2a8f3534de9f5ac7921ba6cdcd86c76aaf14472f32f6072ae06e80dfee3b7c2b',
           '081d5ff1cb6eee91a4fb143f0789e3bf412ca5bb657df48ad9590f5e4ccf3676']}
GOLDEN_WRITE_KWARGS: dict = {'default': {'args': [],
             'kwargs': {'fps': 25,
                        'codec': 'libx264',
                        'audio': False,
                        'preset': 'medium',
                        'bitrate': None,
                        'ffmpeg_params': ['-crf',
                                          '23',
                                          '-pix_fmt',
                                          'yuv420p',
                                          '-movflags',
                                          '+faststart'],
                        'logger': None}},
 'bitrate': {'args': [],
             'kwargs': {'fps': 25,
                        'codec': 'libx264',
                        'audio': False,
                        'preset': 'medium',
                        'bitrate': '123456',
                        'ffmpeg_params': ['-pix_fmt', 'yuv420p', '-movflags', '+faststart'],
                        'logger': None}}}


def project(tmp_path: Path, *, state: bool = False) -> Path:
    """A copy of the fixture scenario (without or with the built state); returns its yaml."""
    root = tmp_path / "proj"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("state", "clip.mp4"))
    if state:
        shutil.copytree(FIXTURE / "state", root, dirs_exist_ok=True)
    return root / "compat.yaml"

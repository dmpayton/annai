"""Browser executable resolution."""

import os
import shutil
from pathlib import Path

from annai.models import ScenarioError, Site


def executable(site: Site, scenario: Path | None = None) -> str | None:
    """``site.browser_executable``, else ``$ANNAI_CHROMIUM``, else None (Playwright's own)."""
    exe = site.browser_executable
    if exe:
        if not exe.is_absolute() and len(exe.parts) == 1:  # a bare name: search PATH
            found = shutil.which(exe.name)
            if found is None:
                head = f"scenario {scenario}: " if scenario else ""
                raise ScenarioError(
                    f"{head}key 'browser.executable': {exe.name!r} was not found on PATH")
            return found
        return str(exe)
    return os.environ.get("ANNAI_CHROMIUM") or None

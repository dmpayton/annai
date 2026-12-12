"""Browser executable resolution."""

import os

from annai.models import Site


def executable(site: Site) -> str | None:
    """``site.browser_executable``, else ``$ANNAI_CHROMIUM``, else None (Playwright's own)."""
    if site.browser_executable:
        return str(site.browser_executable)
    return os.environ.get("ANNAI_CHROMIUM") or None

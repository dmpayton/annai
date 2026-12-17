"""Turn scenario locators into Playwright locators."""

import math

from playwright.sync_api import Locator as PwLocator
from playwright.sync_api import Page

from annai.models import Locator


def nth_index(nth: int | str | None, count: int) -> int:
    """Index into ``count`` matches. ``None`` = first; negative ints count from the end;
    ``"NN%"`` = floor(NN% of count), clamped to the last match."""
    if count <= 0:
        raise IndexError(f"locator matched 0 elements (nth={nth!r})")
    if nth is None:
        return 0
    if isinstance(nth, str):
        index = min(math.floor(int(nth.rstrip("%")) * count / 100), count - 1)
    else:
        index = nth + count if nth < 0 else nth
    if not 0 <= index < count:
        raise IndexError(f"nth={nth!r} is out of range: locator matched {count} elements")
    return index


def base_locator(page: Page, loc: Locator) -> PwLocator:
    if loc.text is not None:
        return page.get_by_text(loc.text)
    if loc.role is not None:
        return page.get_by_role(loc.role, name=loc.name) if loc.name else page.get_by_role(loc.role)
    return page.locator(loc.css)


def resolve(page: Page, loc: Locator) -> PwLocator:
    """A single-element Playwright locator. An index needs a count to fail fast when it is
    out of range, so wait for the first match, then index (``IndexError`` past the end)."""
    base = base_locator(page, loc)
    if loc.nth is None:
        return base.first
    base.first.wait_for(state="attached")
    return base.nth(nth_index(loc.nth, base.count()))

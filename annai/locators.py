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


def describe(loc: Locator) -> str:
    for key in ("css", "text", "role"):
        value = getattr(loc, key)
        if value is not None:
            return f"{key} {value!r}"
    return "locator"


def resolve(page: Page, loc: Locator) -> PwLocator:
    """A single-element Playwright locator. Plain indexes stay lazy (Playwright
    auto-waits, so a list that fills in late works); percentages need a count, so wait
    for the first match first."""
    base = base_locator(page, loc)
    if loc.nth is None:
        return base.first
    if isinstance(loc.nth, int):
        return base.nth(loc.nth)
    base.first.wait_for(state="attached")
    return base.nth(nth_index(loc.nth, base.count()))


def nth_timeout_message(page: Page, locators: list[Locator]) -> str | None:
    """After a timeout: a clear message when an integer ``nth`` is out of range, else None."""
    for loc in locators:
        if isinstance(loc.nth, int):
            count = base_locator(page, loc).count()
            if not -count <= loc.nth < count:
                return f"nth: {loc.nth} but only {count} elements match {describe(loc)}"
    return None

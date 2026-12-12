"""The blur init script: the only thing annai adds to a recorded page.

Blur hides private data, so it must be in the pixels before they are recorded.
One ``<style id="annai-blur">`` holds a ``filter: blur(9px)`` rule per selector.
It carries no state, so navigation, other origins and top-layer dialogs need no
special handling.
"""

import json

from annai.render import BLUR_PX

_SCRIPT = """(() => {
  const SELECTORS = %(selectors)s;
  const ID = 'annai-blur';
  // One rule per selector so an invalid one cannot void the others.
  const TEXT = SELECTORS
    .filter((s) => typeof s === 'string' && s.trim())
    .map((s) => `${s}{filter:blur(%(px)dpx) !important}`)
    .join('\\n');
  let observed = null;
  const rootObserver = new MutationObserver(ensure);
  // Runs before <html> exists, and pages may replace documentElement:
  // re-insert the style whenever it is missing.
  function ensure() {
    const root = document.documentElement;
    if (!root) return;
    if (root !== observed) {
      observed = root;
      rootObserver.observe(root, { childList: true });
    }
    if (document.getElementById(ID)) return;
    const el = document.createElement('style');
    el.id = ID;
    el.textContent = TEXT;
    root.appendChild(el);
  }
  new MutationObserver(ensure).observe(document, { childList: true });
  document.addEventListener('DOMContentLoaded', ensure);
  ensure();
})();
"""


def blur_script(selectors: list[str]) -> str:
    """Init script inserting ``<style id="annai-blur">`` into every document."""
    # ensure_ascii escapes U+2028/2029; escaping "</" keeps it inert if ever inlined in HTML.
    data = json.dumps(list(selectors)).replace("</", "<\\/")
    return _SCRIPT % {"selectors": data, "px": BLUR_PX}

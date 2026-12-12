// annai in-page overlay. Injected with context.add_init_script, so it runs in
// every document before any page script -- and before <html> exists. Config
// arrives on the line above as window.__annai = {caption_font, accent, blur}.
//
// API (window.annai): caption(text), highlight(selector) -> bool,
// clearHighlight(), fadeIn() -> Promise, fadeOut() -> Promise.
(() => {
  // A reused Window (initial about:blank -> same-origin doc) keeps window.annai
  // but gets a fresh document: just make sure the elements exist again.
  if (window.annai && window.annai.__installed) {
    window.annai.__ensure();
    return;
  }

  const cfg = window.__annai || {};
  const ACCENT = cfg.accent || '#2563eb';
  // Python passes the sanitized, complete font stack (default appended).
  const FONT = cfg.caption_font || '"Inter", "Helvetica Neue", Arial, sans-serif';
  const BLUR = Array.isArray(cfg.blur) ? cfg.blur : [];
  const FADE_MS = 400;
  const Z = 2147483647;
  const KEY_CAP = 'annai-cap', KEY_COVER = 'annai-cover', KEY_CURSOR = 'annai-cursor';
  const IDS = ['annai-style', 'annai-ring', 'annai-caption', 'annai-cursor', 'annai-cover'];

  // sessionStorage throws on opaque origins (about:blank, data:): degrade to memory.
  const mem = {};
  const store = {
    get(k) { try { return sessionStorage.getItem(k); } catch (e) { return k in mem ? mem[k] : null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch (e) { mem[k] = v; } },
  };

  const cursorPos = (() => {
    try { const p = JSON.parse(store.get(KEY_CURSOR)); if (p && isFinite(p.x)) return p; } catch (e) {}
    return { x: -100, y: -100 };
  })();
  let hlTarget = null, hlSelector = null, rafId = 0;

  const css = (s) => s.replace(/\s+/g, ' ').trim();
  const BASE = 'position:fixed !important;pointer-events:none !important;margin:0;box-sizing:border-box;';

  function styleText() {
    let t = 'body{padding-bottom:130px !important}\n';
    // One rule per selector so an invalid one cannot void the others.
    for (const sel of BLUR) {
      if (typeof sel === 'string' && sel.trim()) t += `${sel}{filter:blur(9px) !important}\n`;
    }
    return t;
  }

  const builders = {
    'annai-style'(el) { el.textContent = styleText(); },
    'annai-ring'(el) {
      el.style.cssText = css(BASE + `left:0;top:0;width:0;height:0;display:none;z-index:${Z - 3};
        border:4px solid ${ACCENT};border-radius:10px;
        box-shadow:0 0 0 4px rgba(255,255,255,.55),0 0 24px 6px ${ACCENT};`);
    },
    'annai-caption'(el) {
      el.style.cssText = css(BASE + `left:50%;bottom:22px;transform:translateX(-50%);
        max-width:min(1500px,90vw);padding:12px 30px;border-radius:14px;
        background:rgba(20,16,24,.86);color:#fff;font-weight:600;font-size:31px;line-height:1.25;
        text-align:center;z-index:${Z - 2};box-shadow:0 8px 30px rgba(0,0,0,.4);display:none;`);
      el.style.fontFamily = FONT;
      const t = store.get(KEY_CAP) || '';
      el.textContent = t;
      el.style.display = t ? 'block' : 'none';
    },
    'annai-cursor'(el) {
      el.style.cssText = css(BASE + `left:0;top:0;width:26px;height:26px;margin:-13px 0 0 -13px;
        border-radius:50%;background:rgba(255,200,0,.55);border:3px solid #fff;
        box-shadow:0 0 0 2px rgba(0,0,0,.6);z-index:${Z - 1};transition:transform .05s;`);
      el.style.transform = `translate(${cursorPos.x}px,${cursorPos.y}px)`;
    },
    'annai-cover'(el) {
      // Black unless a fadeIn already happened in this tab (persists across navigations).
      const shown = store.get(KEY_COVER) !== '0';
      el.style.cssText = css(BASE + `inset:0;background:#000;z-index:${Z};
        opacity:${shown ? 1 : 0};transition:opacity ${FADE_MS}ms ease;`);
    },
  };

  let observedRoot = null;
  const rootObserver = new MutationObserver(ensure);

  function ensure() {
    const root = document.documentElement;
    if (!root) return;
    if (root !== observedRoot) {
      observedRoot = root;
      rootObserver.observe(root, { childList: true });
    }
    for (const id of IDS) {
      if (document.getElementById(id)) continue;
      const el = document.createElement(id === 'annai-style' ? 'style' : 'div');
      el.id = id;
      el.setAttribute('aria-hidden', 'true');
      builders[id](el);
      root.appendChild(el);
    }
  }

  const $ = (id) => { ensure(); return document.getElementById(id); };

  function placeRing() {
    const ring = document.getElementById('annai-ring');
    if (!ring || !hlSelector) return;
    if (!hlTarget || !hlTarget.isConnected) {
      try { hlTarget = document.querySelector(hlSelector); } catch (e) { hlTarget = null; }
    }
    if (!hlTarget) { ring.style.display = 'none'; return; }
    const r = hlTarget.getBoundingClientRect(), pad = 6;
    ring.style.left = `${r.left - pad}px`;
    ring.style.top = `${r.top - pad}px`;
    ring.style.width = `${r.width + pad * 2}px`;
    ring.style.height = `${r.height + pad * 2}px`;
    ring.style.display = 'block';
  }

  function tick() { placeRing(); rafId = hlSelector ? requestAnimationFrame(tick) : 0; }

  function fade(opacity) {
    const cover = $('annai-cover');
    store.set(KEY_COVER, opacity ? '1' : '0');
    void cover.offsetWidth;  // flush styles so a just-created cover still transitions
    const changing = getComputedStyle(cover).opacity !== String(opacity);
    cover.style.opacity = String(opacity);
    if (!changing) return Promise.resolve();
    // Resolve when the transition ends; the timer covers a missed/cancelled event.
    return new Promise((resolve) => {
      const done = () => { cover.removeEventListener('transitionend', done); clearTimeout(timer); resolve(); };
      const timer = setTimeout(done, FADE_MS + 250);
      cover.addEventListener('transitionend', done);
    });
  }

  function followPointer(e) {
    cursorPos.x = e.clientX; cursorPos.y = e.clientY;
    store.set(KEY_CURSOR, JSON.stringify(cursorPos));
    const c = document.getElementById('annai-cursor');
    if (c) c.style.transform = `translate(${e.clientX}px,${e.clientY}px)`;
  }
  // pointermove too: a page that cancels pointerdown (common in drag code)
  // suppresses mousemove until pointerup, which would freeze the cursor.
  window.addEventListener('pointermove', followPointer, true);
  window.addEventListener('mousemove', followPointer, true);
  window.addEventListener('scroll', placeRing, true);
  window.addEventListener('resize', placeRing);
  document.addEventListener('DOMContentLoaded', ensure);
  new MutationObserver(ensure).observe(document, { childList: true });
  ensure();

  Object.defineProperty(window, 'annai', {
    configurable: true,
    value: Object.freeze({
      __installed: true,
      __ensure: ensure,
      caption(text) {
        const t = text == null ? '' : String(text);
        store.set(KEY_CAP, t);
        const el = $('annai-caption');
        el.textContent = t;
        el.style.display = t ? 'block' : 'none';
      },
      highlight(selector) {
        let el = null;
        try { el = document.querySelector(selector); } catch (e) { return false; }
        if (!el) return false;
        hlSelector = selector;
        hlTarget = el;
        ensure();
        placeRing();
        if (!rafId) rafId = requestAnimationFrame(tick);
        return true;
      },
      clearHighlight() {
        hlSelector = null;
        hlTarget = null;
        if (rafId) cancelAnimationFrame(rafId);
        rafId = 0;
        const ring = document.getElementById('annai-ring');
        if (ring) ring.style.display = 'none';
      },
      fadeIn() { return fade(0); },
      fadeOut() { return fade(1); },
    }),
  });
})();

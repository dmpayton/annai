const { chromium } = require('playwright');
const SESSION = process.env.KH_SESSION;
const BASE = 'http://localhost:8003';
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function start(videoDir) {
  const browser = await chromium.launch({
    executablePath: process.env.HOME + '/.cache/ms-playwright/chromium-1228/chrome-linux64/chrome',
    headless: true, slowMo: 150,
  });
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1,
    recordVideo: videoDir ? { dir: videoDir, size: { width: 1920, height: 1080 } } : undefined,
  });
  await context.addCookies([{ name: 'sessionid', value: SESSION, domain: 'localhost', path: '/' }]);
  await context.addInitScript(() => {
    const mk = () => {
      if (!document.documentElement || document.getElementById('demo-cursor')) return;
      const c = document.createElement('div'); c.id = 'demo-cursor';
      c.style.cssText = 'position:fixed;left:0;top:0;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;background:rgba(255,200,0,.55);border:3px solid #fff;box-shadow:0 0 0 2px rgba(0,0,0,.6);z-index:2147483647;pointer-events:none;transition:transform .05s';
      c.style.transform = `translate(${window.__mx||-100}px,${window.__my||-100}px)`;
      const b = document.createElement('div'); b.id = 'demo-caption';
      b.style.cssText = 'position:fixed;left:50%;bottom:22px;transform:translateX(-50%);max-width:1500px;padding:12px 30px;border-radius:14px;background:rgba(20,16,24,.86);color:#fff;font:600 31px/1.25 "Inter","Helvetica Neue",Arial,sans-serif;text-align:center;z-index:2147483646;pointer-events:none;display:none;box-shadow:0 8px 30px rgba(0,0,0,.4)';
      const st=document.createElement('style'); st.textContent='body{padding-bottom:130px !important} input[readonly][value*="/calendar/"]{filter:blur(9px)}'; document.documentElement.append(c, b, st);
      const t = sessionStorage.getItem('demo-cap'); if (t) { b.textContent = t; b.style.display = 'block'; }
    };
    window.addEventListener('mousemove', e => { window.__mx = e.clientX; window.__my = e.clientY; const c = document.getElementById('demo-cursor'); if (c) c.style.transform = `translate(${e.clientX}px,${e.clientY}px)`; }, true);
    document.addEventListener('DOMContentLoaded', mk); new MutationObserver(mk).observe(document, {childList:true}); mk();
  });
  const page = await context.newPage();
  let mx = 960, my = 540;
  const api = {
    browser, context, page, sleep,
    async cap(text) {
      await page.evaluate(t => { sessionStorage.setItem('demo-cap', t || ''); const b = document.getElementById('demo-caption'); if (!b) return; b.textContent = t || ''; b.style.display = t ? 'block' : 'none'; }, text);
    },
    async goto(path) { await page.goto(BASE + path, { waitUntil: 'load' }); await sleep(600); },
    async move(loc) {
      await loc.scrollIntoViewIfNeeded();
      const bb = await loc.boundingBox();
      const x = bb.x + bb.width / 2, y = bb.y + bb.height / 2;
      await page.mouse.move(x, y, { steps: 25 });
      mx = x; my = y;
    },
    async click(loc) { await api.move(loc); await sleep(400); await loc.click(); },
    async hover(loc) { await api.move(loc); },
    async scrollTo(y) { await page.evaluate(y => window.scrollTo({ top: y, behavior: 'smooth' }), y); await sleep(1200); },
    async shot(name) { await page.screenshot({ path: `/tmp/claude-1000/s/601058223470/scratchpad/kh-demo/probe-${name}.png` }); },
  };
  return api;
}
module.exports = { start, sleep, BASE };

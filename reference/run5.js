const { start, sleep } = require('./lib');
const DIR = '/tmp/claude-1000/s/601058223470/scratchpad/kh-demo/video5'; const OUT = '/tmp/claude-1000/s/601058223470/scratchpad/kh-demo';
(async () => {
  const d = await start(DIR); const p = d.page;
  const t0 = Date.now(); const log = m => console.log(((Date.now()-t0)/1000).toFixed(0)+'s', m);
  p.on('pageerror', e => console.log('PAGEERR', e.message));
  const pause = (s) => sleep(s * 1000);
  try {
    // ---- 1 Overview
    log('overview');
    await d.goto('/account/keyholders/');
    await d.cap('Keyholder schedules — a quick tour'); await pause(4);
    await d.cap("The overview shows who's covering the space, hour by hour, for the next 10 days"); await pause(3);
    await d.scrollTo(470); 
    await d.cap('Green means two or more keyholders, amber means one, and red means nobody yet'); await pause(2); await p.screenshot({ path: OUT + '/v5-frame-overview-colors.png' }); await pause(1.5);
    await d.cap("The ideal baseline is what we're aiming for: a few keyholders on hand while we're open"); 
    await d.scrollTo(0); await pause(3.5);
    await d.scrollTo(470);
    await d.cap('Hover any hour to see who is on');
    const cells = p.locator('.coverage-grid td.has-tip');
    const n = await cells.count();
    for (const i of [Math.floor(n*0.15), Math.floor(n*0.4), Math.floor(n*0.62), Math.floor(n*0.8)]) {
      await d.hover(cells.nth(i)); await pause(2);
    }
    await d.cap('Your own shifts get a blue outline');
    await pause(2.5); await p.mouse.move(1800, 300, {steps: 5}); await pause(0.5); await p.screenshot({ path: OUT + '/v5-frame-overview-outline.png' });
    await d.scrollTo(1100);
    await d.cap("Scroll down for your next shifts, with what's on during each one");
    await pause(4);

    // ---- 2 Calendar
    log('calendar');
    await d.goto('/account/keyholders/calendar/'); await sleep(1500);
    await d.cap('Open "Calendar" to see every keyholder shift. Yours are in blue.'); await pause(4);
    await d.cap('To add a shift, press "Add shift"');
    await d.click(p.getByRole('button', { name: 'Add shift' })); await pause(2);
    await d.cap('Pick a date. The strip shows who else is on that day.');
    const date = p.locator('#shift-form #id_date'); await d.move(date); await date.fill('2026-12-13'); await pause(3.5);
    await d.cap('Then pick your start time...');
    const st = p.locator('#id_start_time_picker'); await d.move(st); await st.fill('15:00'); await pause(2.5);
    await d.cap('...and an end time, or use a shortcut like "2 hr" or "Until close"');
    await d.click(p.locator('#shift-form .length-shortcuts button', { hasText: /^2 hr$/i })); await pause(3.5);
    await d.cap('Save, and it lands on the calendar');
    await d.click(p.locator('#shift-form-modal .modal-card-foot .button.is-primary')); await p.waitForSelector('#shift-form-modal.is-active', {state:'detached', timeout:15000}).catch(async()=>{await d.shot('v4-save-stuck');throw new Error('save stuck')}); await p.waitForLoadState('load'); await pause(3);
    // drag-select
    await d.cap("Or drag across the calendar to pick the times");
    await d.click(p.locator('.fc-next-button')); await pause(2);
    { const col = p.locator('.fc-timegrid-col[data-date="2026-12-16"]').first();
      const a = p.locator('.fc-timegrid-slot-lane[data-time="14:00:00"]').first();
      const b = p.locator('.fc-timegrid-slot-lane[data-time="16:00:00"]').first();
      await a.scrollIntoViewIfNeeded();
      const cb = await col.boundingBox(), ab = await a.boundingBox(), bb = await b.boundingBox();
      const x = cb.x + cb.width/2, y1 = ab.y + 4, y2 = bb.y + 4;
      await p.mouse.move(x, y1, {steps: 25}); await pause(0.6);
      await p.mouse.down();
      await p.mouse.move(x, y1 + (y2-y1)*0.5, {steps: 20}); await pause(0.5);
      await p.mouse.move(x, y2, {steps: 20}); await pause(1.2);
      await p.screenshot({ path: OUT + '/v5-frame-drag.png' });
      await p.mouse.up(); }
    await p.waitForSelector('#shift-form-modal.is-active'); await pause(3);
    console.log('dragvals', await p.locator('#shift-form input, #shift-form select').evaluateAll(is=>is.filter(i=>i.type!=='hidden'&&i.offsetParent).map(i=>i.name+'='+i.value).join(' ')));
    await p.screenshot({ path: OUT + '/v5-frame-dragdialog.png' });
    await d.cap('The date and times are already filled in. Save it as usual.'); await pause(2.5);
    await d.click(p.locator('#shift-form-modal .modal-card-foot .button.is-primary')); await p.waitForSelector('#shift-form-modal.is-active', {state:'detached', timeout:15000}); await p.waitForLoadState('load'); await pause(3);
    // overlap
    await d.cap("Let's try a shift that overlaps one of yours");
    await d.click(p.getByRole('button', { name: 'Add shift' })); await pause(1.5);
    await d.move(date); await date.fill('2026-12-13'); await pause(1);
    await d.move(st); await st.fill('16:00'); await pause(1);
    await d.click(p.locator('#shift-form .length-shortcuts button', { hasText: /^1 hr$/i })); await pause(1.5);
    await d.click(p.locator('#shift-form-modal .modal-card-foot .button.is-primary')); await pause(1);
    await p.locator('#shift-form p.help.is-danger:not(.is-hidden)').first().waitFor({ timeout: 8000 });
    await d.cap('You get a friendly heads-up, with a link to edit the shift you already have');
    await d.hover(p.locator('#shift-form a', { hasText: 'Edit that one' })); await pause(5);
    await d.click(p.locator('#shift-form .shift-cancel')); await pause(1.5);
    // open mine, delete flow
    await d.cap('Open one of your shifts to change it or take it off');
    await d.goto('/account/keyholders/calendar/');
    await d.click(p.locator('.fc-next-button')); await pause(2);
    const mine = p.locator('.fc-event.is-mine', { hasText: '3pm' }).first();
    await d.click(mine); await pause(2.5);
    await d.cap('Delete asks first, so nothing disappears by accident');
    await d.click(p.locator('#shift-form .is-delete')); await pause(2.5);
    await d.cap('"Keep it" puts everything back');
    await d.click(p.locator('#shift-form-modal .inline-confirm button', { hasText: 'Keep it' })); await pause(2.5);
    await d.cap("This one was just for the demo, so we'll remove it");
    await d.click(p.locator('#shift-form .is-delete')); await pause(2);
    await d.click(p.locator('#shift-form-modal .inline-confirm button.is-danger')); await p.waitForLoadState('load'); await pause(3);

    await d.cap("The shift from the drag was just for the demo too, so it goes as well");
    await d.click(p.locator('.fc-next-button')); await pause(2);
    await d.click(p.locator('.fc-event.is-mine', { hasText: '2pm' }).first()); await pause(2);
    await d.click(p.locator('#shift-form .is-delete')); await pause(2);
    await d.click(p.locator('#shift-form-modal .inline-confirm button.is-danger')); await p.waitForLoadState('load'); await pause(3);

    // ---- 3 Schedule
    log('schedule');
    await d.goto('/account/keyholders/schedule/');
    await d.cap('Your schedule is for regular shifts: you set it once, and your shifts appear for you'); await pause(4.5);
    await d.cap('Each day shows its open hours, and your regular shifts sit in the day they repeat'); await pause(4);
    await d.click(p.getByRole('link', { name: 'Add a regular shift' }).first()); await pause(2);
    await pause(1.5);
    { const sat = p.locator('#entry-modal .is-weekdays button', { hasText: /^sat$/i }); await d.move(sat); await sat.click(); await d.cap('Pick one day or several: each becomes its own regular shift'); await pause(0.8); await p.screenshot({ path: OUT + '/v5-frame-weekdays.png' }); await pause(1); }
    await d.click(p.locator('#entry-modal .is-weekdays button', { hasText: /^sun$/i })); await pause(3);
    await d.cap('Choose which weeks. Say, the 1st and 3rd of the month');
    await d.click(p.locator('#entry-modal .is-weeks button', { hasText: /^1st$/i })); await pause(1.2);
    await d.click(p.locator('#entry-modal .is-weeks button', { hasText: /^3rd$/i })); await pause(1.5);
    console.log('weeks', await p.locator('#entry-modal .is-weeks button').evaluateAll(bs=>bs.map(b=>b.innerText+'='+b.getAttribute('aria-pressed')).join(' ')));
    await pause(2);
    await d.cap('Pick a start time');
    const est = p.locator('#entry-modal #id_start_time_picker'); await d.move(est); await est.fill('10:00'); await pause(2);
    await d.cap('"Until close" ends your shift when the space closes');
    await d.click(p.locator('#entry-modal button[data-until-close]')); await pause(3);
    console.log('endvals', await p.locator('#entry-modal input').evaluateAll(is=>is.map(i=>i.name+'='+i.value).join(' ')));
    await d.cap('Save it, and watch the month preview below');
    await d.click(p.locator('#entry-modal .modal-card-foot .button.is-primary')); await p.waitForLoadState('load'); await pause(2);
    await d.scrollTo(700);
    await d.cap('The preview shows the shifts it makes, month by month'); await pause(5);
    await d.scrollTo(0);
    await d.cap("Now we'll take it off again");
    for (let k = 0; k < 2; k++) {
      const chips = p.locator('.schedule-chip.is-shift a', { hasText: /10am/i });
      await d.click(chips.filter({ hasText: /1st|3rd/i }).first()); await pause(k ? 1.5 : 2.5);
      await d.click(p.locator('#entry-modal .is-delete')); await pause(k ? 1.2 : 2.5);
      await d.click(p.locator('#entry-modal .inline-confirm button.is-danger')); await p.waitForLoadState('load'); await pause(k ? 2 : 3);
      if (!k) await d.cap('Each day was its own row, so the other one goes too');
    }

    // ---- 4 Availability
    log('availability');
    await d.goto('/account/keyholders/availability/');
    await d.cap('Your availability is for the times you might be available to watch the space'); await pause(2.5); await p.screenshot({ path: OUT + '/v5-frame-availability.png' }); await pause(2);
    await d.cap("It's not a commitment, just a heads-up so we know who to ask when the space needs a keyholder"); await pause(6);
    await d.scrollTo(600); await pause(3);
    await d.scrollTo(0);

    // ---- 5 Account calendar
    log('account calendar');
    await d.goto('/account/calendar/');
    await d.scrollTo(560);
    await d.cap("Shifts, classes, and reservations all land on your calendar, ready to subscribe to."); await pause(4);
    await p.screenshot({ path: OUT + '/v5-frame-account-calendar.png' }); await pause(2.5);
    await d.cap(null);

    // ---- 5b Emails
    log('emails');
    const EM = 'file:///tmp/claude-1000/s/601058223470/scratchpad/kh-email/';
    await p.goto(EM + 'shifts.html', { waitUntil: 'load' }); await pause(1);
    const eh = await p.evaluate(() => document.documentElement.scrollHeight); console.log('shifts height', eh);
    await d.cap("Every Sunday at 6pm, you'll get an email with your shifts for the next two weeks"); await pause(2.5);
    await p.screenshot({ path: OUT + '/v5-frame-shifts-email.png' });
    await d.scrollTo(Math.max(0, Math.min(eh - 1080, 500))); await pause(1);
    await d.cap('Need to change something? The link takes you to your schedule'); await pause(3);
    await p.goto(EM + 'gap.html', { waitUntil: 'load' }); await pause(1);
    const gh = await p.evaluate(() => document.documentElement.scrollHeight); console.log('gap height', gh);
    await d.cap('If open hours two days out still need a keyholder, we\'ll email the folks whose availability covers them'); await pause(3);
    await p.screenshot({ path: OUT + '/v5-frame-gap-email.png' });
    await d.cap('It goes out at 9am, at most once a day, with a link to grab each stretch');
    await d.scrollTo(Math.max(0, Math.min(gh - 1080, 400))); await pause(3);
    await d.cap(null);

    // ---- 6 End card
    log('end');
    await p.evaluate(() => { const o = document.createElement('div'); o.style.cssText='position:fixed;inset:0;background:#4d1a44;color:#fff;z-index:2147483645;display:flex;align-items:center;justify-content:center;font:700 72px/1.25 Inter,Arial,sans-serif;text-align:center;padding:80px'; o.textContent = "What's confusing? What's missing? Tell us!"; document.documentElement.append(o); sessionStorage.setItem('demo-cap',''); });
    await pause(2); await p.screenshot({ path: OUT + '/v5-frame-end.png' }); await pause(4);
    log('done');
  } catch (e) { console.log('FAIL', e.message); await d.shot('fail'); }
  await d.context.close(); await d.browser.close();
})();

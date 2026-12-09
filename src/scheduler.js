/** 16:45 (South Africa) weekday scheduler. Switched on with ENABLE_SCHEDULE=true. RUN_ON_START=true does one test run at boot. */
import { spawn } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';

const STATE_DIR = join(process.env.TOKEN_DIR || '/tmp', 'state');
const LAST = join(STATE_DIR, 'last_run.json');

function sast() {
  const p = new Intl.DateTimeFormat('en-GB', { timeZone: 'Africa/Johannesburg', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', weekday: 'short', hour12: false }).formatToParts(new Date());
  const g = (t) => p.find((x) => x.type === t).value;
  return { date: `${g('year')}-${g('month')}-${g('day')}`, minutes: Number(g('hour')) * 60 + Number(g('minute')), weekday: g('weekday') };
}

export function run(testOnly) {
  const child = spawn('python3', ['reports/run_daily.py'], { env: { ...process.env, TEST_ONLY: testOnly ? 'true' : 'false' } });
  child.stdout.on('data', (d) => process.stdout.write(`[report] ${d}`));
  child.stderr.on('data', (d) => process.stdout.write(`[report!] ${d}`));
  child.on('close', (c) => console.log(`[report] finished with code ${c}`));
}

export function runFixes(testOnly) {
  const env = testOnly ? { ...process.env, FIXES_TEST_ONLY: 'true' } : process.env;
  const child = spawn('python3', ['reports/run_fixes.py'], { env });
  child.stdout.on('data', (d) => process.stdout.write(`[fixes] ${d}`));
  child.stderr.on('data', (d) => process.stdout.write(`[fixes!] ${d}`));
  child.on('close', (c) => console.log(`[fixes] finished with code ${c}`));
}

function startFixesSchedule() {
  if (process.env.FIXES_RUN_ON_START === 'true') {
    console.log('FIXES_RUN_ON_START: one fixes run now (to the owner only unless FIXES_TEST_ONLY=false)');
    setTimeout(() => runFixes(false), 20000);
  }
  if (process.env.FIXES_SCHEDULE !== 'true') { console.log('fixes schedule: OFF (set FIXES_SCHEDULE=true to switch on)'); return; }
  const LASTF = join(STATE_DIR, 'last_fixes_run.json');
  console.log('fixes schedule: ON, weekdays 07:30 South Africa time');
  setInterval(() => {
    const n = sast();
    if (['Sat', 'Sun'].includes(n.weekday) || n.minutes < 7 * 60 + 30 || n.minutes > 8 * 60 + 30) return;
    let last = {};
    try { if (existsSync(LASTF)) last = JSON.parse(readFileSync(LASTF, 'utf8')); } catch {}
    if (last.date === n.date) return;
    writeFileSync(LASTF, JSON.stringify({ date: n.date, started: new Date().toISOString() }));
    console.log(`fixes schedule: starting run for ${n.date}`);
    runFixes(false);
  }, 30000);
}

function runFm(mode) {
  const child = spawn('python3', ['reports/run_fm.py'], { env: { ...process.env, FM_MODE: mode } });
  child.stdout.on('data', (d) => process.stdout.write(`[fm-${mode}] ${d}`));
  child.stderr.on('data', (d) => process.stdout.write(`[fm-${mode}!] ${d}`));
  child.on('close', (c) => console.log(`[fm-${mode}] finished with code ${c}`));
}

/** FM report: draft to the COO about 16:15, release to the CEO about 16:45 only on his APPROVE. Controlled from data/config.json (fm_schedule, fm_boot_test). */
function startFmSchedule() {
  const cfg = () => { try { return JSON.parse(readFileSync(join(process.cwd(), 'data', 'config.json'), 'utf8')); } catch { return {}; } };
  const mark = (name, date) => { const f = join(STATE_DIR, name); let l = {}; try { if (existsSync(f)) l = JSON.parse(readFileSync(f, 'utf8')); } catch {} if (l.date === date) return false; writeFileSync(f, JSON.stringify({ date })); return true; };
  const c0 = cfg(); const t = sast();
  if (String(c0.fm_boot_test || '').startsWith(t.date) && mark('fm_boot_test.json', String(c0.fm_boot_test))) { console.log('fm: boot test draft to the COO only'); setTimeout(() => runFm('draft'), 25000); }
  // Re-issue of an earlier day's report: config fm_rerun = {"date": "2026-12-03", "token": "2026-12-04-a"}. Draft to the COO only on boot,
  // then release checks every 3 minutes for 3 hours, honouring the COO's APPROVE sent after that draft. A new token is needed for each re-issue.
  const rr = c0.fm_rerun;
  if (rr && rr.date && rr.token && mark('fm_rerun.json', String(rr.token))) {
    console.log(`fm: re-issue of ${rr.date}, draft to the COO only`);
    const env = { ...process.env, FM_MODE: 'draft', FM_RERUN: '1', REPORT_DATE: rr.date };
    setTimeout(() => {
      const child = spawn('python3', ['reports/run_fm.py'], { env });
      child.stdout.on('data', (d) => process.stdout.write(`[fm-rerun] ${d}`));
      child.stderr.on('data', (d) => process.stdout.write(`[fm-rerun!] ${d}`));
      child.on('close', (c) => console.log(`[fm-rerun] finished with code ${c}`));
    }, 30000);
    const until = Date.now() + 3 * 3600 * 1000; let lastRr = 0;
    setInterval(() => {
      if (Date.now() > until || Date.now() - lastRr < 180000 || Date.now() < until - 3 * 3600 * 1000 + 120000) return;
      try { if (JSON.parse(readFileSync(join(STATE_DIR, `fm_draft_${rr.date}.json`), 'utf8')).released) return; } catch { return; }
      lastRr = Date.now();
      const child = spawn('python3', ['reports/run_fm.py'], { env: { ...process.env, FM_MODE: 'release', FM_RERUN: '1', REPORT_DATE: rr.date } });
      child.stdout.on('data', (d) => process.stdout.write(`[fm-rerun-rel] ${d}`));
      child.stderr.on('data', (d) => process.stdout.write(`[fm-rerun-rel!] ${d}`));
    }, 30000);
  }
  let lastRelease = 0;
  const released = (date) => { try { return !!JSON.parse(readFileSync(join(STATE_DIR, `fm_draft_${date}.json`), 'utf8')).released; } catch { return false; } };
  const drafted = (date) => existsSync(join(STATE_DIR, `fm_draft_${date}.json`));
  setInterval(() => {
    const c = cfg(); const n = sast();
    if (!c.fm_schedule || ['Sat', 'Sun'].includes(n.weekday)) return;
    // draft: 16:15, and a late catch-up until 17:15 if the service was down at 16:15 (the marker is only set when a run starts)
    if (n.minutes >= 16 * 60 + 15 && n.minutes < 17 * 60 + 15 && !drafted(n.date) && mark('fm_draft.json', n.date)) { console.log('fm: draft'); runFm('draft'); }
    // alert to the COO if there is still no draft at 16:30 (once a day)
    if (n.minutes >= 16 * 60 + 30 && n.minutes < 17 * 60 + 30 && !drafted(n.date) && mark('fm_alert.json', n.date)) { console.log('fm: no draft yet, alerting the COO'); runFm('alert'); }
    // release: from 16:45 to 20:00, retried every 3 minutes until it is released, so an APPROVE sent any time up to 20:00 is still honoured
    if (n.minutes >= 16 * 60 + 45 && n.minutes <= 20 * 60 && !released(n.date) && Date.now() - lastRelease > 180000) { lastRelease = Date.now(); console.log('fm: release check'); runFm('release'); }
  }, 30000);
}

export function startScheduler() {
  mkdirSync(STATE_DIR, { recursive: true });
  startFixesSchedule();
  startFmSchedule();
  if (process.env.RUN_ON_START === 'true') {
    console.log('RUN_ON_START: one test run to the first recipient only');
    setTimeout(() => run(true), 15000);
  }
  if (process.env.ENABLE_SCHEDULE !== 'true') { console.log('schedule: OFF (set ENABLE_SCHEDULE=true to switch on)'); return; }
  console.log('schedule: ON, weekdays 16:45 South Africa time');
  setInterval(() => {
    const n = sast();
    if (['Sat', 'Sun'].includes(n.weekday) || n.minutes < 16 * 60 + 45 || n.minutes > 17 * 60 + 30) return;
    let last = {};
    try { if (existsSync(LAST)) last = JSON.parse(readFileSync(LAST, 'utf8')); } catch {}
    if (last.date === n.date) return;
    writeFileSync(LAST, JSON.stringify({ date: n.date, started: new Date().toISOString() }));
    console.log(`schedule: starting run for ${n.date}`);
    run(process.env.TEST_ONLY === 'true');
  }, 30000);
}

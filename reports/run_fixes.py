"""Daily fixes report: read Xero, apply fixed rules, build per-person PDFs, WhatsApp them.
Environment: FIXES_TEST_ONLY=true (default) sends everything to the owner only. FIXES_LIZ and FIXES_BERENICE hold their WhatsApp numbers (only used when FIXES_TEST_ONLY=false).
HOLD notices always go to the owner only."""
import os, sys, json, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, 'fixes'))
from common import CONFIG, today, xero, is_trading_day
import bird, checks, render

STATE = os.path.join(os.environ.get('TOKEN_DIR', '/tmp/state'), 'state'); os.makedirs(STATE, exist_ok=True)
OUT_DIR = os.path.join(STATE, 'out'); os.makedirs(OUT_DIR, exist_ok=True)
D = today()
RUN = dt.datetime.now().strftime('%H%M%S')
TEST = os.environ.get('FIXES_TEST_ONLY', 'true').lower() == 'true'
OWNER = CONFIG['recipients'][0]
NAME = 'AGL Daily Accounting Fixes and Debtors Management'


def hold(reason):
    print('HOLD:', reason)
    bird.send_template(OWNER, 'agl_daily_report', {'report_name': NAME, 'report_date': D.strftime('%d %b %Y'),
        'headline': 'NOT SENT. ' + reason, 'report_link': 'No report today'}, f'hold-fixes-{D.isoformat()}')
    sys.exit(1)


def bdays(a, b):
    n, d = 0, a
    while d <= b:
        n += is_trading_day(d); d += dt.timedelta(days=1)
    return max(n, 1)


LOCK = os.path.join(STATE, 'fixes.lock')
if os.path.exists(LOCK) and (dt.datetime.now().timestamp() - os.path.getmtime(LOCK)) < 1800:
    print('another fixes run is already in progress, stopping'); sys.exit(0)
open(LOCK, 'w').write(RUN)
import atexit; atexit.register(lambda: os.path.exists(LOCK) and os.remove(LOCK))
if not is_trading_day(D):
    print('not a trading day, nothing to send'); sys.exit(0)
import traceback
def guarded(fn):
    try:
        return fn()
    except SystemExit:
        raise
    except Exception as e:
        traceback.print_exc()
        hold('the fixes report crashed: ' + (type(e).__name__ + ' ' + str(e))[:200])
print('fixes run started', D.isoformat(), 'test' if TEST else 'live', flush=True)
items, errors, latest = guarded(lambda: checks.run_checks(xero, D))
core_bad = [e for e in errors if e[1] in ('payments', 'bills') ]
if len(core_bad) >= 4 or (errors and len(errors) >= 8):
    hold('Xero could not be read (' + errors[0][2][:90] + ')')
dm = guarded(lambda: checks.debtors_mgmt(xero, D, errors))
render.EXP = checks.debtors_expected(checks.LAST_ROWS, D)
cp = os.path.join(HERE, '..', 'data', 'commitments.json')
commit = json.load(open(cp)) if os.path.exists(cp) else {}
import replies
try:
    render.REPLIES = replies.load(bird, CONFIG.get('staff', {}), D)
    _c, render.UNREAD = replies.commitments(render.REPLIES.get('Liz', []), [o['customer'] for o in (dm or [])], D)
    commit.update(_c)   # a dated reply from Liz overrides the file
    print('replies read:', {k: len(v) for k, v in render.REPLIES.items()}, 'commitments recorded:', list(_c))
except Exception as e:
    render.REPLIES = None; render.REPLY_ERR = str(e)[:80]; print('replies NOT read:', e)
print('items:', len(items), 'overdue customers:', None if dm is None else len(dm), 'unreadable:', errors, flush=True)

sp = os.path.join(STATE, 'fixes_seen.json')
seen = json.load(open(sp)) if os.path.exists(sp) else {}
seen.setdefault('ids', {}); seen.setdefault('pages', {})  # carried across months so the day counter keeps running
day = {i['id']: bdays(dt.date.fromisoformat(seen['ids'].get(i['id'], D.isoformat())), D) for i in items}
cleared = {}
now_ids = {i['id']: i['page'] for i in items}
for k, pg in seen.get('pages', {}).items():
    if k not in now_ids:
        cleared[pg] = cleared.get(pg, 0) + 1

stamp = D.isoformat()
files = {}
for who, kinds in (('Liz', ['debt']), ('Berenice', ['cred', 'bank']), ('Johannes', ['debt', 'cred', 'bank'])):
    path = os.path.join(OUT_DIR, f'AGL_Daily_Fixes_{who}_{stamp}.pdf')
    guarded(lambda: render.build(path, kinds, items, errors, day, D, cleared, TEST, dm, commit))
    files[who] = path
old = sum(1 for v in day.values() if v >= 2)
print('built', files, 'open:', len(items), 'open 2+ days:', old)

to = {'Johannes': OWNER, 'Liz': os.environ.get('FIXES_LIZ', '').strip(), 'Berenice': os.environ.get('FIXES_BERENICE', '').strip()}
sent = 0
# the full three-page report (Johannes's copy) also goes to every other configured recipient, live mode only
COPIES = [n for n in CONFIG['recipients'][1:] if n]
for who, path in files.items():
    dests = [OWNER] if TEST else [to[who]]
    if who == 'Johannes' and not TEST:
        dests += [c for c in COPIES if c not in dests]
    url = None
    for dest in dests:
        if not dest:
            print('no number set for', who, ', skipped'); continue
        url = url or bird.public_link(path) or bird.upload_pdf(path)
        nm = f'{NAME} ({who}{", TEST" if TEST else ""})' + (f', {old} open 2+ days' if who == 'Johannes' and old else '')
        code, js = bird.send_template(dest, 'agl_report_pdf', {'header_url': url, 'header_filename': os.path.basename(path), 'report_name': nm, 'report_date': D.strftime('%d %b %Y')}, f'fixes-{stamp}-{RUN}-{who}-{dest}')
        print('sent', who, 'to', dest[-4:], 'HTTP', code); sent += code < 300
if sent:
    json.dump({'ids': {**seen['ids'], **{k: seen['ids'].get(k, D.isoformat()) for k in now_ids}}, 'pages': now_ids}, open(sp, 'w'))
    # forget items that are no longer open so a re-opened item starts at day 1
    st = json.load(open(sp)); st['ids'] = {k: v for k, v in st['ids'].items() if k in now_ids}; json.dump(st, open(sp, 'w'))
if not TEST and to.get('Liz'):
    try:
        code, _ = bird.send_template(to['Liz'], 'agl_daily_report', {'report_name': 'ABSA balance request', 'report_date': D.strftime('%d %b %Y'),
            'headline': 'Good morning Liz. Please reply with the available balance in ABSA, for example: ABSA 123456.78. If you can, also list the money received and paid yesterday.', 'report_link': 'Reply here'}, f'absa-ask-{stamp}')
        print('ABSA request to Liz HTTP', code)
    except Exception as e: print('ABSA request failed', e)
print('done, delivered:', sent)

"""AGL BCS Daily FM Report (7 sections). FM_MODE=draft: build, gate, send DRAFT to the COO only (about 16:15).
FM_MODE=release: send the saved draft to the held recipients only if the COO has replied APPROVE today after the draft (about 16:45).
Advisory only. Reads Xero and WhatsApp replies; changes nothing."""
import os, sys, json, re, csv, subprocess, datetime as dt, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, 'fixes'))
from common import CONFIG, today, xero, SAST
import bird, checks, render, replies, barbara
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.lib import colors
from pypdf import PdfWriter, PdfReader

STATE = os.path.join(os.environ.get('TOKEN_DIR', '/tmp/state'), 'state'); os.makedirs(STATE, exist_ok=True)
OUT = os.path.join(STATE, 'out'); os.makedirs(OUT, exist_ok=True)
D = today(); MODE = os.environ.get('FM_MODE', 'draft')
RERUN = os.environ.get('FM_RERUN') == '1'          # a re-issue of an earlier day's report: labelled as such, replies after that day ignored
KX = '-rr' if RERUN else ''
LATE = D < dt.datetime.now(SAST).date()
CUT_UTC = (dt.datetime.combine(D, dt.time(22, 0))).strftime('%Y-%m-%dT%H:%M')   # midnight at the end of day D in South Africa
OWNER = CONFIG['recipients'][0]; HELD = CONFIG.get('held_recipients', [])
NAME = 'BCS Daily FM Report'
NAME_MSG = NAME + (' RE-ISSUE' if os.environ.get('FM_RERUN') == '1' else '')
R = lambda v: ('-' if v < 0 else '') + 'R{:,.0f}'.format(abs(v))
DRAFT = os.path.join(STATE, f'fm_draft_{D.isoformat()}.json')
mm = 2.8346456693
BUILD = (os.environ.get('RAILWAY_GIT_COMMIT_SHA') or 'unknown')[:7]
BUILT_AT = dt.datetime.now().strftime('%H:%M')


def tell(msg, key):
    msg = msg + ' [build ' + BUILD + ']'
    code, _ = bird.send_template(OWNER, 'agl_daily_report', {'report_name': NAME_MSG, 'report_date': D.strftime('%d %b %Y'), 'headline': msg, 'report_link': 'See your WhatsApp'}, key)
    print('notice to COO HTTP', code)


def digits(n): return re.sub(r'\D', '', n or '')[-9:]


def inbound_today(number, cut=False):
    since = f'{D.isoformat()}T00:00:00+02:00'
    out = []
    for m in bird.inbound(since):
        if cut and LATE and (m.get('created_at', '')[:16] > CUT_UTC): continue   # only for Liz's balance: the COO's APPROVE must still be read after the cut-off
        if digits((m.get('from') or {}).get('phone_number')) == digits(number):
            out.append((m.get('created_at', ''), replies._text(m).strip()))
    return sorted(out)

# ---------------- ALERT ----------------
if MODE == 'alert':
    if os.path.exists(DRAFT): sys.exit(0)
    tell('ALERT: it is past 16:30 and today\'s draft FM report has not been produced. It will not reach the CEO unless it is fixed. Tell me in this chat.', f'fm-alert-{D}{KX}'); sys.exit(0)

# ---------------- RELEASE ----------------
if MODE == 'release':
    if not os.path.exists(DRAFT):
        tell('NOT SENT to the CEO: no draft report exists for today.', f'fm-rel-nodraft-{D}{KX}'); sys.exit(1)
    dr = json.load(open(DRAFT))
    if dr.get('released'):
        print('already released'); sys.exit(0)
    if RERUN and dr['built_utc'][:10] != dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d'):
        print('re-issue draft not built yet today, nothing to release'); sys.exit(0)
    msgs = [(w, t) for w, t in inbound_today(OWNER) if w > dr['built_utc']]
    verdicts = [re.match(r'\s*(approved?|hold)\b', t, re.I) for _, t in msgs]
    verdicts = [('approve' if v.group(1).lower().startswith('approve') else 'hold') for v in verdicts if v]
    if not verdicts or verdicts[-1] != 'approve':
        tell('NOT SENT to the CEO: no APPROVE from you after the draft (' + ('you replied HOLD' if verdicts else 'no reply') + '). Tell me what to correct in this chat and reply APPROVE when ready.', f'fm-rel-no-{D}{KX}')
        sys.exit(1)
    if dr['problems']:
        tell('NOT SENT to the CEO: the draft still has open data problems: ' + '; '.join(dr['problems'])[:300], f'fm-rel-prob-{D}{KX}'); sys.exit(1)
    url = bird.public_link(dr['pdf']) or bird.upload_pdf(dr['pdf'])
    ok = 0
    for to in HELD:
        code, _ = bird.send_template(to, 'agl_report_pdf', {'header_url': url, 'header_filename': f'BCS_Daily_FM_Report_{D}.pdf', 'report_name': NAME_MSG, 'report_date': D.strftime('%d %b %Y')}, f'fm-rel-{D}{KX}-{to}')
        print('released to', to[-4:], 'HTTP', code); ok += code < 300
    if ok:
        dr['released'] = True; json.dump(dr, open(DRAFT, 'w'))
        tell(f'Released to the CEO at your approval ({ok} recipient).', f'fm-rel-ok-{D}{KX}')
    sys.exit(0)

# ---------------- DRAFT ----------------
problems, gaps, warns = [], [], []
env = dict(os.environ, OUT_DIR=OUT, REPORT_DATE=D.isoformat())
p = subprocess.run([sys.executable, os.path.join(HERE, 'bcs', 'bcs_mk2.py')], env=env, capture_output=True, text=True)
S = None
if p.returncode == 0:
    S = json.load(open(os.path.join(OUT, 'bcs_summary.json')))
    problems += list(S['issues'])
    lo, hi = CONFIG.get('gp_band', [33, 45])
    if S['basket'] and S['gp_pct'] < lo:
        warns.append(f"weighted GP is {S['gp_pct']}%, below {lo}%: your approval is needed to share it")
else:
    problems.append('section 1 dashboard builder crashed: ' + (p.stderr.strip().splitlines() or ['unknown'])[-1][:120]); print(p.stderr[-1200:])

errors = []
RECV_NOTES = []; HELD_RECV = {}
try:   # Liz's morning list of money received that is not yet applied in Xero: those invoices are paid, so they leave the due list and ageing
    _rin = xero('bcs', '/Invoices', where='Type=="ACCREC"&&Status=="AUTHORISED"')
    _got = []
    for _w, _t in inbound_today(CONFIG['staff']['Liz'], cut=True): _got += checks.parse_received(_t)
    checks.RECV_NUMS, RECV_NOTES = checks.match_received(_rin, _got)
    for _i in _rin:
        if _i['invoiceNumber'] in checks.RECV_NUMS: HELD_RECV[(_i.get('contact') or {}).get('name') or '?'] = HELD_RECV.get((_i.get('contact') or {}).get('name') or '?', 0.0) + _i['amountDue']
    if RECV_NOTES: gaps.append('Liz receipts not matched: ' + '; '.join(RECV_NOTES)[:200])
except Exception as e: gaps.append('Liz receipts unreadable: ' + str(e)[:60])
try:
    items, errs, latest = checks.run_checks(xero, D); errors += errs
    dm = checks.debtors_mgmt(xero, D, errors)
except Exception as e:
    traceback.print_exc(); items, dm = [], None; problems.append('section 2/3 Xero read failed: ' + str(e)[:100])
if errors: gaps.append('Xero could not read: ' + '; '.join(str(e[2])[:50] for e in errors[:3]))

# ---- WhatsApp replies from Liz and Berenice, read now (not the 07:30 copy), and Liz's commitments ----
REPL = None; COMMIT = {}; UNREAD = []; PAID = {}
try:
    REPL = replies.load(bird, CONFIG.get('staff', {}), D)
    if LATE: REPL = {k: [(w, t) for w, t in v if w.replace(' ', 'T')[:16] <= CUT_UTC] for k, v in REPL.items()}
    _labels = [o['customer'] for o in (dm or [])]
    COMMIT, UNREAD = replies.commitments(REPL.get('Liz', []), _labels, D)
    for _w, _t in REPL.get('Liz', []):
        PAID.update(replies.freeform(_t, _labels, D)[1])
    _cp = os.path.join(HERE, '..', 'data', 'commitments.json')
    if os.path.exists(_cp):
        for _k, _v in json.load(open(_cp)).items(): COMMIT.setdefault(_k, _v)
except Exception as e:
    gaps.append('Liz/Berenice replies unreadable: ' + str(e)[:60]); render.REPLY_ERR = str(e)[:60]
render.REPLIES = REPL; render.UNREAD = UNREAD; render.PAID = PAID

def pull(path, where):
    try: return xero('bcs', path, where=where)
    except Exception as e: gaps.append(f'{path} unreadable: {str(e)[:60]}'); return None

def d_of(x): return dt.date.fromisoformat(str(x)[:10])
inv = pull('/Invoices', 'Type=="ACCREC"&&Status=="AUTHORISED"')
bills = pull('/Invoices', 'Type=="ACCPAY"&&Status=="AUTHORISED"')

# ---- section 3: debtors ----
BK = ['Current', '30', '60', '90', '120+']   # statement-month ageing (COO, 3 Dec): Current = this month's invoices, 30 = last month, 60 = two months back and now due on statement terms
def moff(x):
    d = d_of(x); return max(0, min(4, (D.year * 12 + D.month) - (d.year * 12 + d.month)))
deb_d = {}; cred_d = {}
def bucket(days): return 0 if days <= 0 else 1 if days <= 30 else 2 if days <= 60 else 3 if days <= 90 else 4 if days <= 120 else 5
deb = {}; HELD_PAID = {}
for i in inv or []:
    if (i.get('amountDue') or 0) <= 0: continue
    raw = (i.get('contact') or {}).get('name') or 'unknown'
    if checks.terms_of(raw) == 'INTERCO': continue
    if i['invoiceNumber'] in checks.RECV_NUMS: continue   # received per Liz, not yet applied in Xero
    if checks.paid_hold(raw): HELD_PAID[raw] = HELD_PAID.get(raw, 0.0) + i['amountDue']; continue   # COO: paid, not yet in Xero
    o = deb.setdefault(checks.group_of(raw), [0.0] * 6)
    o[bucket((D - checks.due_by_terms(d_of(i['date']), checks.terms_of(raw))).days)] += i['amountDue']
    deb_d.setdefault(checks.group_of(raw), [0.0] * 5)[moff(i['date'])] += i['amountDue']   # due by the customer's own terms (COD = invoice date)
deb_tot = sum(sum(v) for v in deb.values())
qage = {}   # open accepted quotes, VAT inclusive like the invoices, aged by their own quote date into Current/30/60/90/120+ (COO, 4 Dec)
try:
    for q in xero('bcs', '/Quotes', Status='ACCEPTED'):
        if q['status'] != 'ACCEPTED': continue
        raw = (q.get('contact') or {}).get('name') or 'unknown'
        if checks.terms_of(raw) == 'INTERCO': continue
        amt = q.get('totalIncludingTax')
        amt = float(amt) if amt is not None else sum(float(l.get('lineAmount') or 0) + float(l.get('taxAmount') or 0) for l in q['lineItems'])
        qage.setdefault(checks.group_of(raw), [0.0] * 5)[moff(q['date'])] += amt
except Exception as e: gaps.append('accepted quotes unreadable: ' + str(e)[:60])

# ---- section 4: creditors (on-account list only, 0-119 days overdue, credit card payments excluded) ----
OK = [x.lower() for x in CONFIG.get('onaccount_suppliers', [])]
MAXD = CONFIG.get('creditor_max_days', 119)
cred = {}; excl_n = 0; excl_v = 0.0; MAKRO_OUT = [0.0]
for b in bills or []:
    if (b.get('amountDue') or 0) == 0: continue
    nm = (b.get('contact') or {}).get('name') or 'unknown'
    if not any(k in nm.lower() for k in OK + ['makro']):
        excl_n += 1; excl_v += b['amountDue']; continue
    if nm.lower().startswith('makro') and b['amountDue'] < 0:   # Makro credits are left out of creditors (COO, 7 Dec; this replaces the 2 Dec ruling that kept them in)
        MAKRO_OUT[0] += b['amountDue']; continue
    late = (D - d_of(b['dueDate'])).days
    if late > MAXD: continue
    late = min(late, MAXD)
    o = cred.setdefault(nm, [0.0] * 5); o[bucket(late)] += b['amountDue']
    cred_d.setdefault(nm, [0.0] * 5)[moff(b['date'])] += b['amountDue']
# credit notes, overpayments and prepayments (Xero ageing nets them in; the invoice list alone does not)
def credits(path, extra=''):
    try: return xero('bcs', path, where='Status=="AUTHORISED"' + extra) or []
    except Exception as e: gaps.append(f'{path} unreadable: {str(e)[:50]}'); return []
for kind, path in (('cn', '/CreditNotes'), ('ovp', '/Overpayments'), ('prp', '/Prepayments')):
    for c in credits(path):
        rem = float(c.get('RemainingCredit') or 0)
        if rem <= 0: continue
        t = str(c.get('Type', '')); nm = (c.get('Contact') or {}).get('Name') or 'unknown'
        age = (D - d_of(c.get('DateString') or c.get('Date'))).days
        if (t.startswith('ACCPAY') or t.startswith('SPEND')) and nm.lower().startswith('makro'):
            MAKRO_OUT[0] -= rem; continue   # Makro credits left out of creditors (COO, 7 Dec)
        if t.startswith('ACCPAY') or t.startswith('SPEND'):
            if any(k in nm.lower() for k in OK + ['makro']):
                o = cred.setdefault(nm, [0.0] * 5); o[bucket(min(age, MAXD)) if not nm.lower().startswith('makro') else 4] -= rem
                cred_d.setdefault(nm, [0.0] * 5)[moff(c.get('DateString') or c.get('Date')) if not nm.lower().startswith('makro') else 4] -= rem
        elif t.startswith('ACCREC') or t.startswith('RECEIVE'):
            if checks.terms_of(nm) != 'INTERCO':
                o = deb.setdefault(checks.group_of(nm), [0.0] * 6); o[bucket(age)] -= rem
                deb_d.setdefault(checks.group_of(nm), [0.0] * 5)[moff(c.get('DateString') or c.get('Date'))] -= rem
cred_tot = sum(sum(v) for v in cred.values())
deb_tot = sum(sum(v) for v in deb.values())

# ---- section 7: plan V1 vs Liz's confirmed ABSA balance ----
plan = {r['date']: r for r in csv.DictReader(open(os.path.join(HERE, '..', 'data', 'plan_v1.csv')))}
pr = plan.get(D.isoformat())
absa = None
try:
    for w, t in reversed(inbound_today(CONFIG['staff']['Liz'], cut=True)):
        m = re.search(r'absa\s+(?:\w+\s+){0,2}?balance\D{0,8}?(-?\d[\d\s,]*(?:\.\d{1,2})?)', t, re.I) or re.search(r'absa\D{0,12}?(-?\d[\d\s,]*(?:\.\d{1,2})?)', t, re.I)   # a digit is required: the old pattern also matched blanks, so Liz's list of payments ("ABSA BANK On The Run...") hid her balance message
        if m:
            try: absa = (float(re.sub(r'[\s,]', '', m.group(1))), w); break
            except ValueError: continue
except Exception as e: gaps.append('Liz replies unreadable: ' + str(e)[:50])
if not absa: gaps.append('ABSA available balance not yet confirmed by Liz today')
if not inv: problems.append('debtors unreadable')
if not bills: problems.append('creditors unreadable')

# ---- Barbara's calls today (ElevenLabs, read-only) ----
BARB = None
try:
    if not barbara.KEY: raise RuntimeError('ELEVENLABS_API_KEY not set')
    BARB = barbara.fetch_day(D, include_tests=os.environ.get('BARBARA_INCLUDE_TESTS') == '1')
except Exception as e: gaps.append('Barbara calls unreadable: ' + str(e)[:60])

# ---- build sections 3 to 7 PDF ----
from reportlab.lib.styles import ParagraphStyle
B = render.base; H2 = render.h2; C = render.cell
def tab(rows, widths, hdr=True):
    t = Table([[Paragraph(str(c), render.hdr if (hdr and r == 0) else C) for c in row] for r, row in enumerate(rows)], colWidths=[w * mm for w in widths], repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), render.NAVY), ('LINEBELOW', (0, 0), (-1, -1), .25, colors.HexColor('#cfd6df')), ('VALIGN', (0, 0), (-1, -1), 'TOP')])); return t
E = [Paragraph(f'{NAME}, sections 3 to 7', render.h1), Paragraph(f'{D:%A %-d %B %Y}', render.small), Spacer(1, 6)]
E += [Paragraph('3. Debtors', H2)]
rows = [['Customer'] + BK + ['Total', 'of which open accepted quotes']]
age = {k: [deb_d.get(k, [0.0] * 5)[i] + qage.get(k, [0.0] * 5)[i] for i in range(5)] for k in set(deb_d) | set(qage)}
for k, v in sorted(age.items(), key=lambda kv: -sum(kv[1])):
    rows.append([k] + [R(x) if x else '' for x in v] + [R(sum(v)), R(sum(qage[k])) if k in qage and sum(qage[k]) else ''])
rows.append(['Total'] + [R(sum(v[i] for v in age.values())) for i in range(5)] + [R(sum(sum(v) for v in age.values())), R(sum(sum(v) for v in qage.values()))])
E += [tab(rows, [44, 20, 20, 20, 20, 20, 22, 24])]


# ---- Barbara's debtor calls (part of debtors management) ----
E += [Paragraph('Barbara, debtor calls today', H2)]
if BARB is None:
    E += [Paragraph('Barbara call data could not be read today, so this section is not available. See the data check page.', render.small)]
elif not BARB:
    E += [Paragraph(f'No real Barbara calls were made on {D:%-d %B}. Web test calls are not counted.', render.small)]
else:
    _t = barbara.totals(BARB); _all = sum(v['calls'] for v in _t.values()); _ok = sum(v['confirmed'] for v in _t.values())
    _ex = sum(v['exceptions'] for v in _t.values()); _nr = sum(v['not_reached'] for v in _t.values()); _es = sum(v['escalated'] for v in _t.values())
    E += [Paragraph(f'<b>{_all} calls made, {_ok} confirmed, {_ex} exceptions, {_nr} not reached; {_es} escalated to Liz.</b>', B)]
    E += [tab([['Call type', 'Calls', 'Confirmed', 'Exceptions', 'Not reached', 'Escalated to Liz']] + [[barbara.LABEL[k], str(v['calls']), str(v['confirmed']), str(v['exceptions']), str(v['not_reached']), str(v['escalated'])] for k, v in _t.items() if v['calls']], [40, 22, 26, 26, 28, 40])]
    _exr = [r for r in BARB if r['class'] != 'confirmed']
    if _exr:
        E += [Spacer(1, 3), Paragraph('<b>Exceptions and customers not reached</b>', B),
              tab([['Time', 'Call', 'Customer', 'Outcome', 'Detail', 'To Liz', 'Email']] + [[r['time'], barbara.LABEL[r['kind']], r['customer'], r['outcome'], (r['issue'] + ((' Date given: ' + r['date']) if r['date'] else '')).strip() or '-', 'yes' if r['escalated'] else 'no', 'not verified'] for r in _exr], [12, 22, 30, 38, 48, 10, 22])]
    _okr = [r for r in BARB if r['class'] == 'confirmed']
    if _okr:
        E += [Spacer(1, 3), Paragraph('<b>Confirmed</b>', B),
              tab([['Time', 'Call', 'Customer', 'Spoke to', 'Date confirmed', 'Email']] + [[r['time'], barbara.LABEL[r['kind']], r['customer'], r['contact'] or '-', r['date'] or 'no date given', 'not verified'] for r in _okr], [12, 24, 36, 40, 40, 30])]
    E += [Paragraph('Source: the ElevenLabs call records, read at report time. "To Liz" means the call was handed to Liz du Preez, not that she has acted. "Email: not verified": whether the confirmation email was drafted or sent sits in Liz\'s Outlook, which this report cannot read yet. Advisory only.', render.small)]

E += [Paragraph('4. Creditors', H2)]
rows = [['Supplier'] + BK + ['Total']]
for k, v in sorted(cred_d.items(), key=lambda kv: -sum(kv[1])):
    rows.append([k] + [R(x) if x else '' for x in v] + [R(sum(v))])
rows.append(['Total'] + [R(sum(v[i] for v in cred_d.values())) for i in range(5)] + [R(cred_tot)])
E += [tab(rows, [58, 22, 18, 18, 18, 20, 24])]
E += [Paragraph('5. Actions', H2)]
act = []
for o in (dm or []):
    if o['late'] >= 15: act.append(('IMPORTANT', f'{o["customer"]}: {R(o["amount"])} is {o["late"]} days past terms. Obtain a payment date and escalate.', 'Sales / Liz'))
if S and S.get('gap', 0) > 0: act.append(('IMPORTANT', f'Sales are {R(S["gap"])} short of the month target with {S["trading_days_left"]} trading days left. Confirm orders that close the gap.', 'COO / Sales'))
for k, v in cred.items():
    od = sum(v[2:])
    if od > 20000: act.append(('IMPORTANT', f'{k}: {R(od)} more than 30 days overdue. Agree a payment date before the supplier acts.', 'CFO'))
for k, v in deb.items():
    if v[5] > 20000: act.append(('LESS IMPORTANT', f'{k}: {R(v[5])} over 120 days. Rule on collection or write-off.', 'CFO'))
rows = [['Tier', 'Action', 'Owner']] + [list(a) for a in sorted(act, key=lambda a: {'CRITICAL': 0, 'IMPORTANT': 1}.get(a[0], 2))[:18]] if act else [['Tier', 'Action', 'Owner'], ['', 'None raised.', '']]
E += [tab(rows, [24, 120, 38])]
E += [Paragraph('6. Liquidity', H2)]
ratio = (deb_tot / cred_tot) if cred_tot > 0 else None
E += [tab([['Debtors (ex Novexa)', 'Creditors (approved on-account, 0-119d)', 'Debtors : creditors', 'Net'], [R(deb_tot), R(cred_tot), f'{ratio:.2f}' if ratio else 'n/a', R(deb_tot - cred_tot)]], [45, 60, 40, 37]),
      ]
E += [Paragraph('7. Cashflow against plan', H2)]
pays_in = pays_out = None; live = []
try:
    ps = xero('bcs', '/Payments', where=f'Date>=DateTime({D.year},{D.month},1)')
    _codes = set(CONFIG.get('plan_bank_account_codes', ['1224881']))   # the plan is the ABSA cheque account only: card payments reach it through top-ups and the card control debit
    live = [x for x in ps if x['status'] not in ('DELETED', 'VOIDED') and str((x.get('account') or {}).get('code') or '') in _codes]
    pays_in = sum(x['amount'] for x in live if x['direction'] == 'IN' and d_of(x['date']) < D)
    pays_out = sum(x['amount'] for x in live if x['direction'] != 'IN' and d_of(x['date']) < D)
except Exception as e: gaps.append('Xero payments unreadable: ' + str(e)[:50])
ms = D.replace(day=1).isoformat()
live = locals().get('live') or []
try:
    PL = [r for r in csv.DictReader(open(os.path.join(HERE, '..', 'data', 'plan_v1_lines.csv'))) if ms <= r['date'] < D.isoformat()]
except Exception as e:
    PL = []; gaps.append('plan lines unreadable: ' + str(e)[:50])
def pl(dr, cats=None): return sum(float(r['amount']) for r in PL if r['direction'] == dr and (cats is None or r['cat'] in cats))
p_in = pl('IN'); p_out = pl('OUT'); p_sup = pl('OUT', ('S1', 'S2'))
a_in = pays_in; a_sup = pays_out
def cust_of(x):
    c = ((x.get('invoice') or {}).get('contact') or {}); return checks.group_of(c.get('name') or c.get('Name') or 'unknown')
def inv_of(x): return ((x.get('invoice') or {}).get('invoiceNumber') or '')
rec = [x for x in live if x['direction'] == 'IN' and d_of(x['date']) < D]
by_c = {}
for x in rec: by_c[cust_of(x)] = by_c.get(cust_of(x), 0) + x['amount']
named = [r for r in PL if r['direction'] == 'IN' and r['cat'] == 'A1']
paid_by_inv = {}
for x in rec: paid_by_inv[inv_of(x)] = paid_by_inv.get(inv_of(x), 0) + x['amount']
if pr:
    _pv = plan.get((D - dt.timedelta(days=1)).isoformat())
    pa = float(_pv['available']) if _pv else float(pr['available'])  # Liz's figure is the opening balance: compare with the plan's previous close
    n_in = pl('IN', ('A1',)); m_in = pl('IN', ('B1', 'B2', 'B3'))
    def V(a, p, good_if_high=True):
        if a is None: return 'n/a'
        d = a - p
        return R(d) + (' ahead' if (d >= 0) == good_if_high and d != 0 else ' behind' if d != 0 else '')
    E += [Paragraph(f'Month to date, {ms} to {(D - dt.timedelta(days=1)).isoformat()} (plan = V1 draft of 6 Nov, not yet approved). Everything below is cumulative, not the day alone.', render.small), Spacer(1, 3)]
    rows = [['Month to date', 'Expected (plan)', 'Actual (Xero)', 'Ahead / (behind)'],
            ['Cash in: all receipts', R(p_in), R(a_in) if a_in is not None else 'n/a', V(a_in, p_in)],
            ['   of which named customer invoices', R(n_in), R(sum(paid_by_inv.get(re.search(r'INV-\d+', r['item']).group(0), 0) for r in named if re.search(r'INV-\d+', r['item']))), ''],
            ['   of which modelled (overdue spread, quotes, sales forecast)', R(m_in), '', ''],
            ['Cash out: supplier payments (Xero)', R(p_sup), R(a_sup) if a_sup is not None else 'n/a', (R(abs(a_sup - p_sup)) + (' more paid than plan' if a_sup > p_sup else ' less paid than plan' if a_sup < p_sup else '')) if a_sup is not None else 'n/a'],
            ['Cash out: payroll, debit orders, card, other (plan)', R(p_out - p_sup), 'bank not yet read', '']]
    E += [tab(rows, [70, 36, 36, 40])]
    E += [Spacer(1, 4), tab([['Available cash, opening today', 'Plan', 'Actual (Liz, ABSA)', 'Ahead / (behind) plan'], [D.isoformat(), R(pa), R(absa[0]) if absa else 'awaiting Liz', (R(absa[0] - pa) + (' ahead' if absa[0] >= pa else ' behind')) if absa else 'n/a']], [64, 36, 40, 40])]
    if absa:
        gap = absa[0] - pa
        E += [Paragraph(f'<b>Position: {"AHEAD of" if gap >= 0 else "BEHIND"} the cash plan by {R(abs(gap))}</b> (actual available cash against plan, so it includes every inflow and outflow, measured or not).', render.small)]
        if a_in is not None and a_sup is not None:
            expl = (a_in - p_in) - (a_sup - p_sup)
            E += [Paragraph(f'Of that gap, month-to-date receipts and supplier payments explain {R(expl)}. The remaining {R(gap - expl)} was already there at the start of the month or sits in outflows not yet read from the bank (payroll, debit orders, card). The 30 Nov actual closing balance is needed to split those two.', render.small)]
    if a_in is not None and a_in < p_in:
        short = p_in - a_in
        E += [Spacer(1, 3), Paragraph(f'<b>Why: receipts are {R(short)} short of plan month to date.</b>', render.small)]
        why = [['Cause', 'Planned', 'Received', 'Short'],]
        for r in named:
            m = re.search(r'INV-\d+', r['item']); got = paid_by_inv.get(m.group(0), 0) if m else 0
            if got < float(r['amount']) - 0.5: why.append([r['item'] + f' (expected {r["date"]})', R(float(r['amount'])), R(got), R(float(r['amount']) - got)])
        other_got = max(0.0, a_in - sum(paid_by_inv.get(re.search(r'INV-\d+', r['item']).group(0), 0) for r in named if re.search(r'INV-\d+', r['item'])))
        why.append(['Modelled receipts (overdue spread, accepted quotes, sales forecast): not assigned to customers in the plan', R(m_in), R(other_got), R(max(0.0, m_in - other_got))])
        E += [tab(why, [90, 30, 30, 30])]
        top = sorted(by_c.items(), key=lambda kv: -kv[1])[:6]
        if top: E += [Paragraph('Who did pay this month: ' + '; '.join(f'{k} {R(v)}' for k, v in top) + '.', render.small)]
        od = [o for o in (dm or []) if o['amount'] > 0][:8]
        if od:
            E += [Spacer(1, 3), Paragraph('<b>Customers holding the cash back (overdue by their own terms, largest first).</b> The plan assigned most receipts to no named customer, so these are the customers with money past due, not a line by line plan variance.', render.small),
                  tab([['Customer', 'Terms', 'Overdue', 'Days late', 'Commitment']] + [[o['customer'], {'COD': 'COD', '30': '30 days stmt', '45': '45 days stmt'}.get(o['terms'], o['terms']), R(o['amount']), str(o['late']), (COMMIT[o['customer']]['date'] + ' (Liz)') if o['customer'] in COMMIT else ('paid in full (Liz), not in Xero' if o['customer'] in PAID else 'none yet')] for o in od], [62, 28, 32, 22, 30])]
        E += [Paragraph('Corrective action: Sales/Liz to obtain a payment date from each customer above; the plan is re-timed on those dates. Advisory only.', render.small)]
else:
    E += [Paragraph('No plan row for today in the stored V1 baseline (stored window 30 Nov to 31 Dec).', render.small)]
E += [PageBreak(), Paragraph('Data check: what this report read from Xero', H2),
      Paragraph('Printed so the figures can be checked without access to the system. Compare with Xero or with the team\'s own numbers.', render.small), Spacer(1, 3)]
_gross_cred = sum(x for v in cred_d.values() for x in v if x > 0); _neg_cred = sum(x for v in cred_d.values() for x in v if x < 0)
_sd = (S or {}).get('detail', {})
dc = [['Item', 'Value', 'Note'],
      ['Build', BUILD + ', ' + BUILT_AT, 'the code version that made this report'],
      ['Sales invoices this month', str(_sd.get('invoices', 'n/a')) + ' invoices, ' + (R((S or {}).get('invoice_total', 0)) if S else 'n/a') + ' ex VAT', 'Xero, authorised and paid'],
      ['Accepted quotes not yet invoiced', str(_sd.get('quotes', 'n/a')) + ' quotes, ' + (R((S or {}).get('quote_total', 0)) if S else 'n/a') + ' ex VAT', 'Xero, status ACCEPTED'],
      ['Sales loaded today', (R((S or {}).get('loaded_today', 0)) if S else 'n/a') + ' ex VAT', ', '.join((S or {}).get('loaded_quotes', [])) or 'no quotes or invoices'],
      ['Receipts this month, ABSA cheque account', (R(a_in) if a_in is not None else 'n/a') + f' ({len([x for x in live if x["direction"] == "IN" and d_of(x["date"]) < D])} payments)', 'Xero payments to yesterday'],
      ['Supplier payments this month, ABSA cheque', R(a_sup) if a_sup is not None else 'n/a', 'Xero payments to yesterday'],
      ['Debtors (ex Novexa), net of credits', R(deb_tot), f'{len(deb_d)} customers'],
      ['Creditors shown, net of credits', R(cred_tot), 'on-account list, 0 to 119 days'],
      ['   of which gross bills', R(_gross_cred), ''],
      ['   of which credits and negatives netted off', R(_neg_cred), 'a large figure here means a credit sits against the supplier and may be understating what is owed'],
      ['Liz ABSA available balance', (R(absa[0]) + ' at ' + absa[1][11:16] + ' UTC') if absa else 'not received', 'from her WhatsApp'],
      ['Replies read', ('Liz ' + str(len(REPL.get('Liz', []))) + ', Berenice ' + str(len(REPL.get('Berenice', [])))) if REPL else 'NOT READ', 'last 14 days'],
      ['Commitment dates recorded from Liz', str(len(COMMIT)), ', '.join(sorted(COMMIT))[:160] or 'none'],
      ['Reported paid in full by Liz, not yet in Xero', str(len(PAID)), ', '.join(sorted(PAID))[:160] or 'none'],
      ['Barbara calls read today', (str(len(BARB)) + ' real calls') if BARB is not None else 'NOT READ', 'ElevenLabs, both agents; web tests excluded'],
      ['Left out: Makro credits (negative bills, credit notes, overpayments, prepayments)', R(MAKRO_OUT[0]), 'COO ruling 7 Dec; creditors would be lower by this amount if they were netted in'],
      ['Left out: money received per Liz, not yet applied in Xero', R(sum(HELD_RECV.values())), ', '.join(f'{k} {R(v)}' for k, v in sorted(HELD_RECV.items()))[:200] or 'none'],
      ['Left out: COO says paid, not yet in Xero', R(sum(HELD_PAID.values())), ', '.join(sorted(HELD_PAID)) or 'none'],
      ['Data gaps', str(len(gaps)), '; '.join(gaps)[:200] or 'none']]
E += [tab(dc, [58, 56, 68])]
E += [Spacer(1, 6), Paragraph(render.ADV, render.small)]
p35 = os.path.join(OUT, f'fm_s3to7_{D}.pdf')
SimpleDocTemplate(p35, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm).build(E)

# ---- section 2: fixes pages as sent to Liz and Berenice ----
p2 = os.path.join(OUT, f'fm_s2_{D}.pdf')
try:
    sp = os.path.join(STATE, 'fixes_seen.json'); seen = json.load(open(sp)) if os.path.exists(sp) else {'ids': {}}
    day = {i['id']: max(1, (D - dt.date.fromisoformat(seen.get('ids', {}).get(i['id'], D.isoformat()))).days + 1) for i in items}
    render.QUIET = True
    render.build(p2, ['debt', 'cred', 'bank'], items, errors, day, D, {}, False, dm, COMMIT)
except Exception as e:
    traceback.print_exc(); p2 = None; problems.append('section 2 fixes pages could not be built')

# ---- cover ----
cover = os.path.join(OUT, f'fm_cover_{D}.pdf')
logo = os.path.join(HERE, '..', 'data', 'logo.png')
CE = [Spacer(1, 70 * mm)]
if os.path.exists(logo):
    from reportlab.platypus import Image
    CE += [Image(logo, width=90 * mm, height=40 * mm, kind='proportional'), Spacer(1, 14 * mm)]
CE += [Paragraph('Daily Financial Management Report', ParagraphStyle('ct', parent=render.h1, fontSize=26, leading=32)), Spacer(1, 4 * mm),
       Paragraph('Butlers Catering', ParagraphStyle('cs', parent=render.h1, fontSize=18, leading=22, textColor=render.GREY)), Spacer(1, 4 * mm),
       Paragraph(f'{D:%A %-d %B %Y}', render.base), Spacer(1, 30 * mm),
       Paragraph(f'Build {BUILD}, built {BUILT_AT} South Africa time', render.small)]
if RERUN:
    CE += [Spacer(1, 6 * mm), Paragraph(f'<b>RE-ISSUE.</b> This is the report for {D:%A %-d %B %Y}, produced again on {dt.datetime.now(SAST):%A %-d %B %Y} at {BUILT_AT}. Quotes, invoices, receipts, payments and WhatsApp replies are cut off at the end of {D:%-d %B}. Debtor and creditor balances are read from Xero on the day of re-issue, so payments or entries made after {D:%-d %B} can make them differ from what was visible on the day.', render.small)]
SimpleDocTemplate(cover, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm).build(CE)

# ---- merge ----
final = os.path.join(OUT, f'BCS_Daily_FM_Report_{D}_{dt.datetime.now():%H%M%S}.pdf')   # unique name: a repeated URL is served from cache by WhatsApp
w = PdfWriter()
for f in [cover, S and S['pdf'], p2, p35]:
    if f and os.path.exists(f):
        for pg in PdfReader(f).pages: w.add_page(pg)
w.write(open(final, 'wb'))
json.dump({'built_utc': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'), 'pdf': final, 'problems': problems, 'gaps': gaps}, open(DRAFT, 'w'))
url = bird.public_link(final) or bird.upload_pdf(final)
tag = 'DRAFT, ' + ('; '.join(warns) + '. ' if warns else '') + ('DATA CHECKS FAILED: ' + '; '.join(problems)[:200] if problems else 'data checks passed') + '. Reply APPROVE or HOLD before 16:45.'
code, _ = bird.send_template(OWNER, 'agl_report_pdf', {'header_url': url, 'header_filename': f'BCS_Daily_FM_Report_{D}.pdf', 'report_name': NAME_MSG + ' DRAFT', 'report_date': D.strftime('%d %b %Y')}, f'fm-draft-{D}-{dt.datetime.now():%H%M%S}')
print('draft to COO HTTP', code)
try:   # plain-text copy of what the hosted report read, so it can be checked without any other system
    _q = (S or {}).get('quote_debug', [])
    _txt = 'DATA CHECK ' + D.isoformat() + ' | quotes and invoices counted as loaded today: ' + (', '.join((S or {}).get('loaded_quotes', [])) or 'none') + ' = R' + format((S or {}).get('loaded_today', 0), ',.2f') + ' ex VAT | accepted quotes last 3 days (number, API date, status, ex VAT): ' + '; '.join(f'{n} {d} {st} {v:,.2f}' for n, d, st, v in _q)
    bird.send_template(OWNER, 'agl_daily_report', {'report_name': NAME_MSG, 'report_date': D.strftime('%d %b %Y'), 'headline': _txt[:900].replace('\n', ' ') + ' [build ' + BUILD + ']', 'report_link': 'Data check'}, f'fm-check-{D}-{dt.datetime.now():%H%M%S}')
except Exception as e: print('data check message failed', e)
print('draft status:', tag)
print('problems:', problems, 'gaps:', gaps)

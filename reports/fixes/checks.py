"""Fixed rules for the daily fixes report. Read-only. Every item is something the named person can correct herself.
Returns items plus a list of sources that could not be read, so a page never claims NOTHING TO FIX for something it could not check."""
import re, datetime as dt

COMPANIES = [('bcs', 'BCS')]   # BPOS paused by the COO on 2 Dec 2026; add ('bpos', 'BPOS') back when told
R2 = lambda v: 'R{:,.2f}'.format(v)


def d_of(x):
    """Date from 'YYYY-MM-DD', '/Date(ms+0000)/' or ISO datetime."""
    if not x:
        return None
    m = re.search(r'/Date\((-?\d+)', str(x))
    if m:
        return dt.datetime.utcfromtimestamp(int(m.group(1)) / 1000).date()
    return dt.date.fromisoformat(str(x)[:10])


def dfilter(field, since):
    return f'{field}>=DateTime({since.year},{since.month},{since.day})'


DEAD = set()


def pull(xero, co, path, errors, label, **params):
    if co in DEAD:
        errors.append((co.upper(), label, 'Xero sign-in for this company is not working'))
        return None
    try:
        return xero(co, path, **params)
    except Exception as e:
        if 'invalid_grant' in str(e) or 'refresh Xero authorisation' in str(e):
            DEAD.add(co)  # a failed read becomes a visible NOT CHECKED line, never silence
        errors.append((co.upper(), label, str(e)[:160]))
        return None


def run_checks(xero, today):
    from common import CONFIG
    mstart = dt.date.fromisoformat(CONFIG.get('fixes_since', '2026-11-01'))  # items stay on the page until Xero shows them done, even after the month ends
    since = min(mstart, (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1))  # also covers the stale-feed test
    errors, items, latest = [], [], {}
    for co, nm in COMPANIES:
        pays = pull(xero, co, '/Payments', errors, 'payments', where=dfilter('Date', since))
        btx = pull(xero, co, '/BankTransactions', errors, 'bank transactions', where=dfilter('Date', since))
        trf = pull(xero, co, '/BankTransfers', errors, 'bank transfers', where=dfilter('Date', since))
        bills = pull(xero, co, '/Invoices', errors, 'bills', where=f'Type=="ACCPAY"&&{dfilter("Date", mstart)}')
        cns = pull(xero, co, '/CreditNotes', errors, 'credit notes', where=dfilter('Date', mstart))
        ovp = pull(xero, co, '/Overpayments', errors, 'overpayments', where=dfilter('Date', mstart))
        prp = pull(xero, co, '/Prepayments', errors, 'prepayments', where=dfilter('Date', mstart))
        accname = {}
        for t in btx or []:
            b = t.get('bankAccount') or {}
            if b.get('accountId') and b.get('name'): accname[b['accountId']] = b['name']
        for t in trf or []:
            for side in ('From', 'To'):
                b = t.get(side + 'BankAccount') or {}
                if b.get('AccountID') and b.get('Name'): accname[b['AccountID']] = b['Name']
        seen = []

        # ---- bank reconciliation page ----
        for p in pays or []:
            d = d_of(p['date']); seen.append(d)
            if p['status'] in ('DELETED', 'VOIDED') or p['isReconciled'] is not False or d < mstart:
                continue
            who = ((p.get('invoice') or {}).get('contact') or {}).get('name') or 'unknown contact'
            inv = (p.get('invoice') or {}).get('invoiceNumber') or ''
            acct = (p.get('account') or {}).get('name') or accname.get((p.get('account') or {}).get('accountId')) or 'a bank or card account'
            word = 'receipt from' if p['direction'] == 'IN' else 'payment to'
            items.append(dict(id=f'{co}|pay|{p["paymentId"]}', page='bank', co=nm, group=f'{nm}, {acct}', amount=p['amount'], date=d,
                what=f'{R2(p["amount"])} {word} {who}, {d:%-d %b}' + (f', ref {p["reference"] or inv}' if (p['reference'] or inv) else '') + ', is not matched to a statement line.',
                do='1. Bank accounts, ' + acct + ', Reconcile.<br/>2. Match the line to the existing entry. Do not create a new one.<br/>3. If the statement has no such line, tell the CFO.',
                ev='Bank or card statement line.', done='Entry shows reconciled.'))
        for t in btx or []:
            d = d_of(t['date']); seen.append(d)
            if t['status'] in ('DELETED', 'VOIDED') or t['isReconciled'] is not False or d < mstart:
                continue
            if trf is not None and str(t.get('type', '')).endswith('-TRANSFER'):
                continue  # listed once, from the bank transfers read
            acct = (t.get('bankAccount') or {}).get('name') or 'unknown account'
            who = (t.get('contact') or {}).get('name') or 'no contact'
            items.append(dict(id=f'{co}|btx|{t["bankTransactionId"]}', page='bank', co=nm, group=f'{nm}, {acct}', amount=t['totalIncludingTax'], date=d,
                what=f'{R2(t["totalIncludingTax"])} bank entry ({who}), {d:%-d %b}, is not matched to a statement line.',
                do='1. Reconcile ' + acct + '.<br/>2. Match the line to the existing entry. Do not create a new one.<br/>3. If the statement has no such line, tell the CFO.',
                ev='Statement line.', done='Entry shows reconciled.'))
        for t in trf or []:
            d = d_of(t.get('Date') or t.get('DateString')); seen.append(d)
            if t.get('Status') in ('DELETED', 'VOIDED') or d < mstart:
                continue
            for side, flag in (('From', 'FromIsReconciled'), ('To', 'ToIsReconciled')):
                if t.get(flag) is False:
                    acct = (t.get(side + 'BankAccount') or {}).get('Name') or 'unknown account'
                    other = (t.get(('To' if side == 'From' else 'From') + 'BankAccount') or {}).get('Name') or 'other account'
                    items.append(dict(id=f'{co}|trf|{t["BankTransferID"]}|{side}', page='bank', co=nm, group=f'{nm}, {acct}', amount=float(t['Amount']), date=d,
                        what=f'{R2(float(t["Amount"]))} transfer {"to" if side == "From" else "from"} {other}, {d:%-d %b}, ref "{t.get("Reference") or ""}", is not matched.',
                        do='1. Reconcile ' + acct + '.<br/>2. Match the transfer to its line on the statement. Do not create a new transfer.<br/>3. If the statement has no such line, tell the CFO.',
                        ev='Statement line.', done='Transfer shows reconciled on this side.'))
        seen = [x for x in seen if x]
        latest[nm] = max(seen) if seen else None
        if latest[nm] is None or (today - latest[nm]).days > 5:
            last = f'{latest[nm]:%-d %b}' if latest[nm] else 'the last 2 months'
            items.append(dict(id=f'{co}|stale', page='bank', co=nm, group=nm, amount=0, date=latest[nm] or since,
                what=f'No bank entries since {last}. The bank feed may have stopped, so {nm} cannot be confirmed clear.',
                do='1. Bank accounts, check the feed status and reconnect it, or import the statement for the missing days.<br/>2. Reconcile everything that arrives.',
                ev='Bank statement for the gap.', done='Entries exist up to yesterday and are reconciled.'))

        # ---- creditors and allocations page (Berenice) ----
        unpaid = {}
        for b in bills or []:
            if b['status'] != 'AUTHORISED' or not b['amountDue']:
                continue
            d = d_of(b['date']); due = d_of(b['dueDate'])
            who = (b.get('contact') or {}).get('name') or 'unknown supplier'
            if due == d and d < today and b['amountPaid'] == 0:
                unpaid.setdefault(who, []).append(b)
            elif b['amountPaid'] > 0 and 0 < b['amountDue'] <= max(500, 0.02 * b['total']):
                items.append(dict(id=f'{co}|resid|{b["invoiceId"]}', page='cred', co=nm, group=nm, amount=b['amountDue'], date=d,
                    what=f'<b>{nm}, {who}.</b> Bill {b["invoiceNumber"]} still shows {R2(b["amountDue"])} owing after {R2(b["amountPaid"])} was paid.',
                    do='1. Open the bill and its payments.<br/>2. From the supplier statement, list the bills each payment settles.<br/>3. Apply each payment to the right bills. Write the reason on the payment.',
                    ev='Supplier statement.', done='Every bill for this supplier agrees to the statement.'))
        for who, bl in unpaid.items():
            tot = sum(b['amountDue'] for b in bl); ds = sorted(d_of(b['date']) for b in bl)
            items.append(dict(id=f'{co}|unpaid|{who}', page='cred', co=nm, group=nm, amount=tot, date=ds[0],
                what=f'<b>{nm}, {who}.</b> {len(bl)} bill{"s" if len(bl) > 1 else ""} ({R2(tot)}) dated {(f"{ds[0]:%-d %b}" if ds[0]==ds[-1] else f"{ds[0]:%-d} to {ds[-1]:%-d %b}")} {"are" if len(bl)>1 else "is"} unpaid but {"were" if len(bl)>1 else "was"} due the day {"they were" if len(bl)>1 else "it was"} raised.',
                do='1. Get the supplier statement, card statement or till slips.<br/>2. Match each line to its bill and record the payment.<br/>3. Anything charged twice: ask the supplier for a credit.',
                ev='Statement; slips.', done='Each bill paid once against one statement line.'))
        for kind, rows, lab in (('cn', cns, 'credit note'), ('ovp', ovp, 'overpayment'), ('prp', prp, 'prepayment')):
            for c in rows or []:
                if c.get('Status') in ('DELETED', 'VOIDED', 'DRAFT') or not c.get('RemainingCredit'):
                    continue
                t = c.get('Type', '')
                sup = t.startswith('ACCPAY') or t.startswith('SPEND')
                d = d_of(c.get('DateString') or c.get('Date'))
                who = (c.get('Contact') or {}).get('Name') or 'unknown contact'
                num = c.get('CreditNoteNumber') or ''
                items.append(dict(id=f'{co}|{kind}|{c.get("CreditNoteID") or c.get("OverpaymentID") or c.get("PrepaymentID")}', page='cred' if sup else 'debt', co=nm, group=nm,
                    amount=c['RemainingCredit'], date=d,
                    what=f'<b>{nm}, {who}.</b> {lab.capitalize()} {num} of {R2(c["RemainingCredit"])} ({d:%-d %b}) is not applied to an {"bill" if sup else "invoice"}.',
                    do=f'1. Open the {lab}.<br/>2. Allocate it to the {"bill" if sup else "invoice"} it belongs to, from the {"supplier" if sup else "customer"} statement.<br/>3. If it belongs to nothing, tell the CFO.',
                    ev='Statement; source document.', done='Remaining credit shows R0.00.'))

    # ---- items the COO or Director has found and asked to be added (data/config.json, manual_fixes). They stay until removed from the file. ----
    for m in CONFIG.get('manual_fixes', []):
        items.append(dict(id='manual|' + m['id'], page=m['page'], co='BCS', group=m.get('group', 'BCS'), amount=m.get('amount', 0),
            date=dt.date.fromisoformat(m['date']), what=m['what'], do=m['do'], ev=m.get('ev', ''), done=m.get('done', '')))

    return items, errors, latest


# ---- debtors management (Liz): overdue by the CUSTOMER's terms, not by the date Xero shows ----
# Terms ruled by the COO on 2 Dec 2026. COD: due on the invoice date. Statement terms: the statement goes out at month end and the
# customer then has 30 (or 45) days, so due = end of the invoice month + 30 (or 45) days.
UWC_RX = r"\buwc\b|univers\w*\s+of\s+(the\s+)?western\s+cape|universit\w*\s+of\s+western\s+cape"
SUN_RX = r"univers\w*.{0,15}stellenbos|stellenbos\w*\s*\(?\s*univ"
HEI_RX = r"heineken|distell|nederburg|plankenbrug"
# Customers with many accounts are reported once, as a group, because they pay (and are chased) as one customer.
GROUPS = [(UWC_RX, 'UWC (all accounts)'), (SUN_RX, 'Stellenbosch University (all accounts)'), (HEI_RX, 'Heineken group (all accounts)')]
COD = [r'\bcod\b', r'\bapl\b', r'woodbender', r'\bdigi', r'franklin', r"\bcj'?s?\b", r'wheel collision', UWC_RX, SUN_RX, HEI_RX]
D45 = [r'glass partners', r'enviroserv']
INTERCO = [r'novexa']
# Invoices ruled NOT yet due by the COO even though their group is COD (7 Dec 2026): Heineken group invoices dated 30 Nov 2026.
# They stay in the debtors ageing (still owed) but are kept off the overdue list until the COO says otherwise.
# Customers the COO says have paid, although Xero still shows the invoices open (payment not yet captured): kept out of the overdue list and the ageing (7 Dec 2026).
PAID_NOT_IN_XERO = [r'usb\s*executive']
def paid_hold(name): return any(re.search(x, (name or '').lower()) for x in PAID_NOT_IN_XERO)
RECV_NUMS = set()   # invoice numbers Liz reported as received today but not yet applied in Xero: left out of the due list and ageing


def parse_received(text):
    """Liz: 'Money Received. EXL R94,043.90; Mpact R19,829.92; Much Asphalt R5030.96 and K-9 Pet Foods R4179.10.' -> [(name, amount)]"""
    m = re.search(r'received[\s:.\-]*(.*)', text or '', re.I | re.S)
    if not m: return []
    seg = re.split(r'nothing was paid|\bpaid\b\s*[:.]', m.group(1), flags=re.I)[0]
    out = []
    for x in re.finditer(r'(?:^|[;,\n]|\band\b)\s*([A-Za-z][\w\-\' ]*?)\s*R\s?(\d[\d,]*(?:\.\d{1,2})?)', seg, re.I):
        out.append((x.group(1).strip(), float(x.group(2).replace(',', ''))))
    return out


def match_received(rows_in, received):
    """Match each received amount to ONE open invoice of that customer, or to a pair of invoices that add up to it (within 2c). -> (set of invoice numbers, notes)"""
    import itertools
    nums, notes = set(), []
    open_ = [i for i in rows_in if (i.get('amountDue') or 0) > 0 and i.get('invoiceNumber') not in nums]
    for name, amt in received:
        key = name.lower()
        cand = sorted([i for i in open_ if i['invoiceNumber'] not in nums and (key in ((i.get('contact') or {}).get('name') or '').lower())], key=lambda i: (i['date'], i['invoiceNumber']))
        hit = [i for i in cand if abs(i['amountDue'] - amt) <= 0.02][:1]
        if not hit:
            for a, b in itertools.combinations(cand, 2):
                if abs(a['amountDue'] + b['amountDue'] - amt) <= 0.02: hit = [a, b]; break
        if hit:
            nums.update(i['invoiceNumber'] for i in hit)
        else:
            notes.append(f'{name} R{amt:,.2f}: no matching open invoice')
    return nums, notes


NOT_YET_DUE = [('Heineken group (all accounts)', dt.date(2026, 11, 30))]


def group_of(name):
    n = (name or '').lower()
    for rx, label in GROUPS:
        if re.search(rx, n):
            return label
    return name or 'unknown customer'


def terms_of(name):
    n = (name or '').lower()
    if any(re.search(x, n) for x in INTERCO): return 'INTERCO'
    if any(re.search(x, n) for x in COD): return 'COD'
    if any(re.search(x, n) for x in D45): return '45'
    return '30'


def due_by_terms(inv_date, terms):
    if terms == 'COD': return inv_date
    eom = (inv_date.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    return eom + dt.timedelta(days=45 if terms == '45' else 30)


LAST_ROWS = None


def debtors_expected(rows_in, today, horizon=7):
    """Cash that can still be expected this month, ruled by the COO on 14 Dec 2026. Gross, incl VAT, a ceiling and not a forecast.
    A: COD customers, every unpaid invoice dated in the last two calendar months or this one (older COD balances are left out).
    B: statement customers (30 or 45 days) already overdue by their own terms.
    C: statement customers falling due in the next `horizon` days, to the end of the month.
    Left out: intercompany, customers the COO says have paid, invoices Liz reports as received, credit notes (not netted)."""
    if rows_in is None:
        return None
    m0 = (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
    m0 = (m0 - dt.timedelta(days=1)).replace(day=1)   # first day of the month two months back
    eom = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    by = {}
    for i in rows_in:
        if not i.get('amountDue') or i['amountDue'] <= 0:
            continue
        raw = (i.get('contact') or {}).get('name') or 'unknown customer'
        t = terms_of(raw)
        if t == 'INTERCO' or paid_hold(raw) or i['invoiceNumber'] in RECV_NUMS:
            continue
        d = d_of(i['date']); due = due_by_terms(d, t)
        if t == 'COD':
            if d < m0: continue
            cat = 'A'
        elif today > due: cat = 'B'
        elif due <= min(eom, today + dt.timedelta(days=horizon)): cat = 'C'
        else: continue
        who = group_of(raw) if t == 'COD' else raw
        o = by.setdefault((cat, who), dict(cat=cat, customer=who, amount=0.0, n=0, nums=[], due=due))
        o['amount'] += i['amountDue']; o['n'] += 1; o['nums'].append(i['invoiceNumber']); o['due'] = min(o['due'], due)
    return sorted(by.values(), key=lambda o: (o['cat'], -o['amount']))


def debtors_mgmt(xero, today, errors):
    """One row per customer with anything overdue by their own terms."""
    global LAST_ROWS
    rows_in = pull(xero, 'bcs', '/Invoices', errors, 'sales invoices', where='Type=="ACCREC"&&Status=="AUTHORISED"')
    if rows_in is None:
        return None
    LAST_ROWS = rows_in
    by = {}
    for i in rows_in:
        if not i.get('amountDue') or i['amountDue'] <= 0:
            continue
        raw = (i.get('contact') or {}).get('name') or 'unknown customer'
        who = group_of(raw)
        t = terms_of(raw)
        if t == 'INTERCO' or paid_hold(raw) or i['invoiceNumber'] in RECV_NUMS:
            continue
        d = d_of(i['date']); due = due_by_terms(d, t)
        if (who, d) in NOT_YET_DUE:
            continue
        if today > due:
            o = by.setdefault(who, dict(customer=who, terms=t, amount=0.0, n=0, oldest_due=due, nums=[]))
            o['amount'] += i['amountDue']; o['n'] += 1; o['oldest_due'] = min(o['oldest_due'], due); o['nums'].append(i['invoiceNumber'])
    out = sorted(by.values(), key=lambda o: -o['amount'])
    for o in out:
        o['late'] = (today - o['oldest_due']).days
    return out

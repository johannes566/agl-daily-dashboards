"""PDF layout for the daily fixes report (approved 30 Nov 2026): Debtors, Creditors and Allocations, Bank Reconciliations. No summary page."""
import datetime as dt
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
mm = 2.8346456693
NAVY = colors.HexColor('#1f2f46'); RED = colors.HexColor('#b3261e'); GRN = colors.HexColor('#2e7d4f'); GREY = colors.HexColor('#5b6573'); LIGHT = colors.HexColor('#eef1f5'); BAND = colors.HexColor('#dfe6ef')
base = ParagraphStyle('b', fontName='Helvetica', fontSize=8.4, leading=10.8, textColor=colors.HexColor('#1b1f24'))
small = ParagraphStyle('s', parent=base, fontSize=7.5, leading=9.4, textColor=GREY)
h1 = ParagraphStyle('h1', parent=base, fontName='Helvetica-Bold', fontSize=16.5, leading=20, textColor=NAVY)
h2 = ParagraphStyle('h2', parent=base, fontName='Helvetica-Bold', fontSize=10.8, leading=13.5, textColor=NAVY, spaceBefore=7, spaceAfter=3)
cell = ParagraphStyle('c', parent=base, fontSize=7.5, leading=9.3)
hdr = ParagraphStyle('h', parent=cell, fontName='Helvetica-Bold', textColor=colors.white)
ADV = 'Advisory only: no accounting records, payments, approvals, or financial commitments have been changed or executed.'
H = ['Ref', 'Day', 'What is wrong', 'Do exactly this', 'Evidence you keep', 'Done when']
W = [14, 9, 44, 62, 26, 27]
PAGES = {'debt': ('Daily Accounting Fixes and Debtors Management', 'Liz', 'DEBTORS: FIXES', 'DB'),
         'cred': ('Daily Fixes: Creditors and Allocations', 'Berenice', 'CREDITORS AND ALLOCATIONS', 'AL'),
         'bank': ('Daily Fixes: Bank Reconciliations', 'Berenice', 'BANK RECONCILIATIONS', 'BR')}


QUIET = False
def NP(t, s=None):
    return Spacer(1, 1) if QUIET else Paragraph(t, s)


def P(t, s=cell): return Paragraph(t, s)


def tbl(rows, bands):
    data = [[P(c, hdr if i == 0 else cell) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in W], repeatRows=1)
    st = [('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#cfd6df')), ('BACKGROUND', (0, 0), (-1, 0), NAVY),
          ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3), ('TOPPADDING', (0, 0), (-1, -1), 2.4), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.6)]
    for i in bands:
        st += [('SPAN', (0, i), (-1, i)), ('BACKGROUND', (0, i), (-1, i), BAND)]
    t.setStyle(TableStyle(st)); return t


def strip(txt):
    t = Table([[Paragraph(txt, ParagraphStyle('st', parent=cell, fontName='Helvetica-Bold', fontSize=8.4, textColor=NAVY))]], colWidths=[182 * mm])
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), LIGHT), ('LEFTPADDING', (0, 0), (-1, -1), 6), ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)])); return t


REPLIES = None      # {'Liz': [(when, text)], ...} or None if WhatsApp could not be read
REPLY_ERR = ''
UNREAD = []         # Liz lines that were not recorded as commitments
EXP = None        # cash still expected this month, from checks.debtors_expected
PAID = {}           # customers Liz says paid in full: shown until Xero records the payment


def reply_box(who, open_n):
    S = [Spacer(1, 6), Paragraph(f'REPLIES FROM {who.upper()} (WORD FOR WORD, LAST 3 DAYS)', h2)]
    if REPLIES is None:
        return S + [Paragraph('<font color="#b3261e"><b>NOT CHECKED</b></font> WhatsApp replies could not be read today' + (f' ({REPLY_ERR})' if REPLY_ERR else '') + '.', small)]
    cut = (dt.datetime.now() - dt.timedelta(days=3)).strftime('%Y-%m-%d')
    mine = [(w, t) for w, t in REPLIES.get(who, []) if w[:10] >= cut][:6]
    if not mine:
        return S + [NP(f'<b>No reply received.</b> {open_n} fix(es) are still open in Xero. A reply never closes a fix: it leaves this page only when Xero shows it done.', small)]
    rows = [[w + ' ' + ' ' , t.replace('\n', '<br/>')] for w, t in mine]
    t = Table([[P(a), P(b)] for a, b in rows], colWidths=[28 * mm, 154 * mm])
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#cfd6df')), ('BACKGROUND', (0, 0), (-1, -1), LIGHT)]))
    S += [t, NP(f'{open_n} fix(es) are still open in Xero. A reply never closes a fix: it leaves this page only when Xero shows it done.', small)]
    if who == 'Liz' and UNREAD:
        S += [Paragraph('<b>Not recorded as a commitment</b> (send as <b>Customer: 10 Dec</b>): ' + '; '.join(t for _, t in UNREAD[:5]), small)]
    return S


def dm_section(dm, commit, today):
    S = [Spacer(1, 8), Paragraph('DEBTORS MANAGEMENT: OVERDUE PAYMENTS TO FOLLOW UP', h2),
         NP('Overdue means late by the customer\'s own terms: COD is due on the invoice date; 30 or 45 days statement is due 30 or 45 days after the end of the invoice month. Liz: reply on WhatsApp with the customer and the date they commit to pay. Those dates drive the cash forecast. Customers 15 or more days late, or with a missed commitment, are marked ESCALATE for the COO.', small), Spacer(1, 3)]
    if dm is None:
        return S + [Paragraph('<b>NOT CHECKED</b> Sales invoices could not be read from Xero today.', small)]
    if not dm:
        return S + [Paragraph('<b>Nothing is overdue by the customers\' terms.</b>', base)]
    rows = [['Customer', 'Terms', 'Invoices', 'Overdue (incl VAT)', 'Oldest due', 'Days late', 'Commitment date', 'Action']]
    tot = 0
    for o in dm:
        c = commit.get(o['customer'])
        cd = dt.date.fromisoformat(c['date']) if c else None
        if o['customer'] in PAID and cd is None: com, act = '<b>Liz: paid in full.</b> Not yet in Xero', 'Verify payment; allocate'
        elif cd is None: com, act = '<b>NONE. Liz to provide</b>', ('Chase today; ESCALATE' if o['late'] >= 15 else 'Chase today')
        elif cd < today: com, act = f'{cd:%-d %b} <b>(missed)</b>', 'Commitment broken. ESCALATE'
        else: com, act = f'{cd:%-d %b}', 'Hold to commitment'
        tot += o['amount']
        rows.append([o['customer'], {'COD': 'COD', '30': '30 days stmt', '45': '45 days stmt'}[o['terms']], str(o['n']), 'R{:,.2f}'.format(o['amount']), f"{o['oldest_due']:%-d %b}", str(o['late']), com, act])
    rows.append(['<b>Total overdue by terms</b>', '', '', '<b>R{:,.2f}</b>'.format(tot), '', '', '', ''])
    t = Table([[P(c, hdr if i == 0 else cell) for c in r] for i, r in enumerate(rows)], colWidths=[40 * mm, 20 * mm, 14 * mm, 28 * mm, 18 * mm, 14 * mm, 28 * mm, 20 * mm], repeatRows=1)
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#cfd6df')), ('BACKGROUND', (0, 0), (-1, 0), NAVY), ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3), ('TOPPADDING', (0, 0), (-1, -1), 2.4), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.6)]))
    return S + [t, Spacer(1, 3), NP('Novexa (intercompany) is not included. Credit notes and part-payments not yet allocated are not netted here.', small)]


def exp_section(exp, commit, today):
    S = [Spacer(1, 8), Paragraph('DEBTORS DUE: CASH STILL EXPECTED THIS MONTH', h2),
         NP('The most we can collect this month if every invoice below is paid. It is a ceiling, not a forecast. Rand incl VAT, before any early-payment discount. A: COD customers (invoices from the last two months and this month). B: 30 or 45 days statement customers already overdue by their terms. C: statement customers falling due in the next 7 days. Liz: reply with the customer and the date each will pay.', small), Spacer(1, 3)]
    if exp is None:
        return S + [Paragraph('<b>NOT CHECKED</b> Sales invoices could not be read from Xero today.', small)]
    if not exp:
        return S + [Paragraph('<b>Nothing is expected this month by these rules.</b>', base)]
    lab = {'A': 'A. COD', 'B': 'B. Overdue', 'C': 'C. Due soon'}
    rows = [['Group', 'Customer', 'Invoices', 'Amount (incl VAT)', 'Due', 'Commitment date']]
    tot = {}
    for o in exp:
        c = commit.get(o['customer']); cd = dt.date.fromisoformat(c['date']) if c else None
        com = '<b>NONE. Liz to provide</b>' if cd is None else (f'{cd:%-d %b} <b>(missed)</b>' if cd < today else f'{cd:%-d %b}')
        tot[o['cat']] = tot.get(o['cat'], 0) + o['amount']
        rows.append([lab[o['cat']], o['customer'], str(o['n']), 'R{:,.2f}'.format(o['amount']), 'on invoice' if o['cat'] == 'A' else f"{o['due']:%-d %b}", com])
    for k in sorted(tot):
        rows.append([f'<b>Total {lab[k]}</b>', '', '', '<b>R{:,.2f}</b>'.format(tot[k]), '', ''])
    rows.append(['<b>TOTAL STILL EXPECTED THIS MONTH</b>', '', '', '<b>R{:,.2f}</b>'.format(sum(tot.values())), '', ''])
    t = Table([[P(c, hdr if i == 0 else cell) for c in r] for i, r in enumerate(rows)], colWidths=[26 * mm, 62 * mm, 16 * mm, 32 * mm, 20 * mm, 26 * mm], repeatRows=1)
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#cfd6df')), ('BACKGROUND', (0, 0), (-1, 0), NAVY), ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3), ('TOPPADDING', (0, 0), (-1, -1), 2.4), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.6)]))
    return S + [t, Spacer(1, 3), NP('Left out: Novexa (intercompany), customers the COO says have paid, COD balances older than the last two months, credit notes (not netted). The Heineken group takes a 1.7% early-payment discount.', small)]


def page(kind, items, errors, day, today, cleared, test, dm=None, commit=None):
    title, who, label, pre = PAGES[kind]
    mine = sorted([i for i in items if i['page'] == kind], key=lambda i: (i['group'], i['date']))
    unchecked = [e for e in errors if kind == 'bank' and e[1] in ('payments', 'bank transactions', 'bank transfers')
                 or kind == 'cred' and e[1] in ('bills', 'credit notes', 'overpayments', 'prepayments')
                 or kind == 'debt' and e[1] in ('credit notes', 'overpayments', 'prepayments')]
    old = sum(1 for i in mine if day[i['id']] >= 2)
    new = sum(1 for i in mine if day[i['id']] == 1)
    S = []
    if test:
        S.append(Paragraph('<font color="#b3261e"><b>TEST RUN. Not yet sent to ' + who + '.</b></font>', small))
    S += [Paragraph(title, h1),
          Paragraph(f'For {who} | {today:%A %-d %B %Y} | Open since 1 Nov | BCS | sent 07:30', small), Spacer(1, 3),
          strip(f'Open fixes: {len(mine)}   |   New today: {new}   |   Open 2 days or more: {old}   |   Cleared since yesterday: {cleared.get(kind, 0)}'), Spacer(1, 4)]
    S.append(Paragraph(label, h2))
    if mine:
        rows = [H]; bands = []; grp = None; n = 0
        for it in mine:
            if it['group'] != grp and kind == 'bank':
                grp = it['group']; rows.append([f'<b>{grp.upper()}</b>', '', '', '', '', '']); bands.append(len(rows) - 1)
            n += 1
            rows.append([f'{pre}-{n:02d}', str(day[it['id']]), it['what'], it['do'], it['ev'], it['done']])
        S.append(tbl(rows, bands))
        S += [Spacer(1, 5), NP('A fix leaves this page by itself once Xero shows it done. "Day" counts the business days it has been open.', small)]
    elif unchecked:
        S.append(Paragraph('<b>NOT CHECKED</b>', ParagraphStyle('nc', parent=base, fontSize=14, leading=18, textColor=RED)))
    else:
        S.append(Paragraph('<b>NOTHING TO FIX</b>', ParagraphStyle('nf', parent=base, fontSize=14, leading=18, textColor=GRN)))
    if unchecked:
        S += [Spacer(1, 5), Paragraph('<font color="#b3261e"><b>Could not read from Xero today, so these are not confirmed clear:</b></font> ' + '; '.join(f'{c} {l}' for c, l, _ in unchecked) + '.', small)]
    if kind == 'debt':
        S += dm_section(dm, commit or {}, today)
        S += exp_section(EXP, commit or {}, today)
        S += reply_box('Liz', len(mine))
    if kind == 'bank':
        S += reply_box('Berenice', len([i for i in items if i['page'] in ('cred', 'bank')]))
    S += [Spacer(1, 3), Paragraph(ADV, small)]
    return S


def build(path, kinds, items, errors, day, today, cleared, test, dm=None, commit=None):
    def footer(c, d):
        c.saveState(); c.setFont('Helvetica', 7); c.setFillColor(GREY)
        c.drawString(14 * mm, 8 * mm, 'AGL Financial Intelligence | Daily fixes | Advisory only'); c.drawRightString(196 * mm, 8 * mm, f'Page {d.page}'); c.restoreState()
    S = []
    for n, k in enumerate(kinds):
        if n: S.append(PageBreak())
        S += page(k, items, errors, day, today, cleared, test, dm, commit)
    SimpleDocTemplate(path, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                      title='AGL Daily Fixes', author='AGL AI Director of Financial Intelligence').build(S, onFirstPage=footer, onLaterPages=footer)

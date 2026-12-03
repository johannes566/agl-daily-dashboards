"""Replies from Liz and Berenice, read from WhatsApp (Bird inbound). Nothing is recorded unless it is unambiguous; everything else is shown word for word."""
import re, datetime as dt

MONTHS = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
DATE_RX = r'(\d{4}-\d{2}-\d{2}|\d{1,2}\s*[A-Za-z]{3,9}(?:\s+\d{4})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)'


def _digits(n): return re.sub(r'\D', '', n or '')[-9:]


def _text(m):
    t = m.get('text')
    if isinstance(t, dict): return t.get('body') or ''
    if isinstance(t, str): return t
    return ((m.get('interactive_reply') or {}).get('title')) or ''


def load(bird, staff, today, days=14):
    """-> {'Liz': [(datetime, text)], 'Berenice': [...]}, newest first."""
    since = (dt.datetime.combine(today, dt.time(0, 0)) - dt.timedelta(days=days)).strftime('%Y-%m-%dT00:00:00+02:00')
    msgs = bird.inbound(since)
    who = {_digits(n): k for k, n in staff.items()}
    out = {k: [] for k in staff}
    for m in msgs:
        k = who.get(_digits((m.get('from') or {}).get('phone_number')))
        t = _text(m).strip()
        if k and t:
            out[k].append((m.get('created_at', '')[:16].replace('T', ' '), t))
    for k in out: out[k].sort(reverse=True)
    return out


def parse_date(txt, today):
    t = txt.strip().lower()
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', t): return dt.date.fromisoformat(t)
        m = re.fullmatch(r'(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?', t)
        if m:
            y = int(m.group(3)) if m.group(3) else today.year
            y += 2000 if y < 100 else 0
            d = dt.date(y, int(m.group(2)), int(m.group(1)))
        else:
            m = re.fullmatch(r'(\d{1,2})\s*([a-z]{3,9})(?:\s+(\d{4}))?', t)
            if not m or m.group(2)[:3] not in MONTHS: return None
            d = dt.date(int(m.group(3)) if m.group(3) else today.year, MONTHS[m.group(2)[:3]], int(m.group(1)))
        if d < today - dt.timedelta(days=60): d = d.replace(year=d.year + 1)
        return d
    except ValueError:
        return None


STOP = {'also', 'today', 'paid', 'full', 'the', 'and', 'has', 'have', 'was', 'is', 'in'}


def _match(name, labels):
    """One overdue customer label whose words contain every word of the name Liz wrote, else None."""
    name = re.sub(r'\([^)]*\)', ' ', name.lower())
    toks = [x for x in re.findall(r"[a-z0-9']+", name) if len(x) >= 3 and x not in STOP]
    hits = [l for l in labels if toks and all(x in l.lower() for x in toks)]
    return hits[0] if len(hits) == 1 else None


def freeform(text, labels, today):
    """Liz's free-form messages: '03/12/2026 A, B, C.' (commitment date then names) and 'X paid in full.' -> (commit, paid)"""
    commit, paid = {}, {}
    for sent in re.split(r'(?<=[a-zA-Z)])\.\s+|\n+', text):
        sent = sent.strip().rstrip('.')
        m = re.match(r'^' + DATE_RX + r'[\s:,\-]+(.+)$', sent)
        if m and parse_date(m.group(1), today):
            d = parse_date(m.group(1), today)
            for nm in re.split(r',|\band\b', m.group(2)):
                hit = _match(nm, labels)
                if hit: commit[hit] = {'date': d.isoformat(), 'text': sent, 'when': ''}
            continue
        m = re.match(r'^(.*?)\bpaid in full\b', sent, re.I)
        if m:
            hit = _match(m.group(1), labels)
            if hit: paid[hit] = sent
    return commit, paid


def commitments(liz_msgs, labels, today):
    """Latest unambiguous 'Customer: 10 Dec' per overdue customer. -> (commit dict, unread lines)"""
    commit, unread = {}, []
    for when, text in reversed(liz_msgs):          # oldest first, so the newest reply wins
        _c, _p = freeform(text, labels, today)
        for k, v in _c.items(): commit[k] = dict(v, when=when)
        for line in re.split(r'[\n;]+', text):
            line = line.strip()
            if not line: continue
            m = re.match(r'^(.*?)[\s:,=\-]+' + DATE_RX + r'\s*$', line)
            d = parse_date(m.group(2), today) if m else None
            hit = None
            if m and d:
                toks = [x for x in re.findall(r'[a-z0-9\']+', m.group(1).lower()) if len(x) >= 3]
                hits = [l for l in labels if toks and all(x in l.lower() for x in toks)]
                hit = hits[0] if len(hits) == 1 else None
            if hit: commit[hit] = {'date': d.isoformat(), 'text': line, 'when': when}
            elif when[:10] >= (today - dt.timedelta(days=3)).isoformat(): unread.append((when, line))
    return commit, unread

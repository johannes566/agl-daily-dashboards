"""Barbara (ElevenLabs voice agents) daily call summary for the FM report. Read-only: lists conversations and reads their stored analysis.
Two agents: the overdue agent and the statement check-in agent. A call counts only if it is a real outbound phone call (not a web test), finished, and longer than zero seconds."""
import os, json, datetime as dt, urllib.request, urllib.parse, urllib.error

HOST = 'https://api.elevenlabs.io'
KEY = os.environ.get('ELEVENLABS_API_KEY', '')
AGENTS = {'overdue': 'agent_7801m909t44xex1b8ydqpa0p4tma', 'checkin': 'agent_0301m987x0zjfwws8t5pr0x8kynn'}
LABEL = {'overdue': 'Overdue call', 'checkin': 'Check-in call'}
CONFIRMED = {'overdue': {'PAYMENT DATE ACCEPTED'}, 'checkin': {'PAYMENT ON TRACK'}}
NOT_REACHED = {'NO ANSWER', 'WRONG NUMBER', 'VOICEMAIL', 'NOT THE RIGHT PERSON', 'CALL BACK LATER'}
SAST = dt.timezone(dt.timedelta(hours=2))


def _get(path, params=None):
    q = ('?' + urllib.parse.urlencode(params, doseq=True)) if params else ''
    req = urllib.request.Request(HOST + path + q, headers={'xi-api-key': KEY, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def _val(x):
    return x.get('value') if isinstance(x, dict) else x


def classify(kind, outcome, escalated):
    """confirmed | not_reached | exception"""
    o = (outcome or '').upper()
    if not o: return 'exception'
    if o in CONFIRMED[kind]: return 'confirmed'
    if o in NOT_REACHED: return 'not_reached'
    return 'exception'


def summarise_conversation(kind, summ, det, include_tests=False):
    """Returns a call row, or None if it is not a real finished call."""
    meta = det.get('metadata') or {}
    src = summ.get('conversation_initiation_source') or det.get('conversation_initiation_source') or meta.get('conversation_initiation_source') or ''
    real = src == 'sip_trunk' or bool(meta.get('phone_call')) or (src == '' and (summ.get('direction') or det.get('direction')) == 'outbound')
    if not real and not include_tests: return None
    if (summ.get('status') or det.get('status')) != 'done': return None
    if not (summ.get('call_duration_secs') or meta.get('call_duration_secs') or 0): return None
    dv = ((det.get('conversation_initiation_client_data') or {}).get('dynamic_variables')) or {}
    res = ((det.get('analysis') or {}).get('data_collection_results')) or {}
    g = lambda k: (_val(res.get(k)) if res.get(k) is not None else None)
    outcome = (g('outcome') or '').strip()
    esc = bool(g('escalated_to_liz'))
    started = dt.datetime.fromtimestamp(summ.get('start_time_unix_secs') or meta.get('start_time_unix_secs') or 0, SAST)
    return {'kind': kind, 'id': summ.get('conversation_id') or det.get('conversation_id'), 'time': started.strftime('%H:%M'),
            'customer': dv.get('customer_short_name') or dv.get('customer_name') or 'unknown customer',
            'outcome': outcome or 'outcome not recorded', 'contact': (g('contact_name') or '').strip(), 'email': (g('contact_email') or '').strip(),
            'date': (g('confirmed_payment_date') or '').strip(), 'escalated': esc, 'issue': (g('issue_detail') or '').strip(),
            'class': classify(kind, outcome, esc)}


def fetch_day(day, include_tests=False):
    """All real Barbara calls for South African calendar day `day` (a date)."""
    start = int(dt.datetime.combine(day, dt.time(0, 0), SAST).timestamp()); end = start + 86400
    rows = []
    for kind, aid in AGENTS.items():
        cursor = None
        while True:
            p = {'agent_id': aid, 'call_start_after_unix': start, 'call_start_before_unix': end, 'page_size': 100}
            if cursor: p['cursor'] = cursor
            page = _get('/v1/convai/conversations', p)
            for s in page.get('conversations', []):
                det = _get('/v1/convai/conversations/' + s['conversation_id'])
                r = summarise_conversation(kind, s, det, include_tests)
                if r: rows.append(r)
            if not page.get('has_more') or not page.get('next_cursor'): break
            cursor = page['next_cursor']
    return sorted(rows, key=lambda r: r['time'])


def totals(rows):
    out = {}
    for kind in AGENTS:
        k = [r for r in rows if r['kind'] == kind]
        out[kind] = {'calls': len(k), 'confirmed': sum(r['class'] == 'confirmed' for r in k), 'exceptions': sum(r['class'] == 'exception' for r in k),
                     'not_reached': sum(r['class'] == 'not_reached' for r in k), 'escalated': sum(r['escalated'] for r in k)}
    return out

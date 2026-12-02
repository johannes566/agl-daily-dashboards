"""Bird (WhatsApp) helpers: upload a PDF, send a template message. Uses only the standard library."""
import os, json, uuid, urllib.request, urllib.error

HOST = os.environ.get('BIRD_API_HOST', 'https://eu1.platform.bird.com')
KEY = os.environ.get('BIRD_API_KEY', '')
FROM = os.environ.get('BIRD_FROM', '+27828195950')


def _req(method, path, body=None, headers=None):
    h = {'Authorization': f'Bearer {KEY}', 'Accept': 'application/json'}
    h.update(headers or {})
    req = urllib.request.Request(HOST + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b'{}')
        except Exception:
            return e.code, {}


def upload_pdf(path):
    boundary = uuid.uuid4().hex
    name = os.path.basename(path)
    data = open(path, 'rb').read()
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/pdf\r\n\r\n').encode() \
        + data + f'\r\n--{boundary}--\r\n'.encode()
    code, js = _req('POST', '/v1/assets', body, {'Content-Type': f'multipart/form-data; boundary={boundary}'})
    url = js.get('url') or (js.get('asset') or {}).get('url')
    if code >= 300 or not url:
        raise RuntimeError(f'Bird upload failed (HTTP {code}): ' + json.dumps({k: js.get(k) for k in ('code', 'message', 'error', 'detail', 'title') if js.get(k)})[:300])
    return url


def send_template(to, slug, parameters, key, tags=None):
    payload = {'from': FROM, 'to': to, 'template': {'slug': slug, 'language': 'en', 'parameters': parameters}, 'tags': tags or [{'name': 'category', 'value': 'daily_report'}]}
    code, js = _req('POST', '/v1/whatsapp/messages', json.dumps(payload).encode(),
                    {'Content-Type': 'application/json', 'Idempotency-Key': key})
    if code >= 300:
        print('Bird rejected the message (HTTP %s): %s' % (code, json.dumps(js)[:900]))
    return code, js


def public_link(path):
    """Link served by this service (needs PUBLIC_BASE_URL). Unguessable: HMAC of the file name."""
    import hmac, hashlib
    base = os.environ.get('PUBLIC_BASE_URL', '').strip().rstrip('/')
    if not base:
        return None
    if not base.startswith('http'):
        base = 'https://' + base
    name = os.path.basename(path)
    sig = hmac.new(os.environ['INTERNAL_KEY'].encode(), name.encode(), hashlib.sha256).hexdigest()[:40]
    return f'{base}/r/{sig}/{name}'


def inbound(since_iso, limit=100):
    """Inbound WhatsApp messages since an RFC 3339 time. Raises if Bird cannot be read, so the report says so instead of showing nothing."""
    import urllib.parse
    out, cursor = [], None
    for _ in range(5):
        q = {'direction': 'inbound', 'created_after': since_iso, 'limit': str(limit)}
        if cursor: q['starting_after'] = cursor
        code, js = _req('GET', '/v1/whatsapp/messages?' + urllib.parse.urlencode(q))
        if code >= 300:
            raise RuntimeError(f'Bird inbound read failed (HTTP {code})')
        out += js.get('data') or []
        cursor = js.get('next_cursor')
        if not cursor: break
    return out

/**
 * AGL daily dashboards service (read-only toward Xero).
 *  - GET /health                      liveness and token status (no secrets)
 *  - GET /internal/xero               read one Xero collection for the report builder
 *                                     (requires the x-internal-key header; localhost use only)
 * The accounting API is only ever read through xeroGetAllPages (GET only).
 */
import { createServer } from 'node:http';
import { createHmac, timingSafeEqual, randomBytes } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { join, basename } from 'node:path';
import { loadConfig, SCOPES, XERO } from './config.js';
import { xeroGetAllPages, listConnections } from './xero.js';
import { withCompany, COMPANIES } from './company.js';
import { hasTokens, readTokens, writeTokens } from './tokens.js';
import { seedTokens } from './seed.js';
import { shapeInvoice, shapeQuote, shapeBankTransaction, shapePayment } from './shape.js';
import { selfTest } from './selftest.js';
import { startScheduler, runFixes, run } from './scheduler.js';
import { handleMcp, mcpSignature } from './mcp-http.js';

const PORT = Number(process.env.PORT || 8080);
const INTERNAL_KEY = process.env.INTERNAL_KEY || '';
const ALLOWED = { // path -> collection key in Xero's reply
  '/Invoices': 'Invoices', '/Quotes': 'Quotes', '/Payments': 'Payments',
  '/BankTransactions': 'BankTransactions', '/Contacts': 'Contacts',
  '/BankTransfers': 'BankTransfers', '/PurchaseOrders': 'PurchaseOrders', '/CreditNotes': 'CreditNotes', '/Overpayments': 'Overpayments', '/Prepayments': 'Prepayments',
};

const SHAPE = { '/Invoices': shapeInvoice, '/Quotes': shapeQuote, '/BankTransactions': shapeBankTransaction, '/Payments': shapePayment };

const seedReport = seedTokens();
console.log('token seed:', JSON.stringify(seedReport));
if (Object.values(seedReport).some((v) => String(v).startsWith('seeded'))) console.log('WARNING: tokens were seeded from XERO_SEED on this start. If this appears after every deploy, the volume is not mounted at TOKEN_DIR, and the old seed tokens will be dead. Mount a volume at /data and set TOKEN_DIR=/data.');
if (!process.env.TOKEN_DIR) console.log('WARNING: TOKEN_DIR is not set, so tokens are not on a persistent volume.');
const config = loadConfig();

const AUTH_STATES = new Map();
const authRedirect = () => (process.env.PUBLIC_BASE_URL || '').trim().replace(/\/$/, '').replace(/^(?!https?:)/, 'https://') + '/auth/callback';
const html = (res, code, msg) => res.writeHead(code, { 'Content-Type': 'text/html; charset=utf-8' }).end(`<p style="font:16px sans-serif;padding:24px">${msg.replace(/[<>&]/g, '')}</p>`);
const send = (res, code, body) => res.writeHead(code, { 'Content-Type': 'application/json' }).end(JSON.stringify(body));

createServer(async (req, res) => {
  const url = new URL(req.url, 'http://x');
  try {
    if (url.pathname === '/health') {
      const out = {};
      for (const c of COMPANIES) out[c] = withCompany(c, () => {
        if (!hasTokens()) return 'no tokens';
        const t = readTokens();
        return { organisation: t.tenantName, scope_count: String(t.scope || '').split(' ').length };
      });
      return send(res, 200, { ok: true, companies: out });
    }
    // Report PDFs: /r/<signature>/<file>.pdf. The signature is an HMAC of the file name made with INTERNAL_KEY,
    // so a link cannot be guessed. Only PDFs in the reports folder are ever served.
    if (url.pathname.startsWith('/r/')) {
      const [, , sig, file] = url.pathname.split('/');
      const name = basename(file || '');
      const want = createHmac('sha256', INTERNAL_KEY).update(name).digest('hex').slice(0, 40);
      const ok = INTERNAL_KEY && sig && sig.length === want.length && timingSafeEqual(Buffer.from(sig), Buffer.from(want));
      const path = join(process.env.TOKEN_DIR || '/tmp', 'state', 'out', name);
      if (!ok || !name.endsWith('.pdf') || !existsSync(path)) return send(res, 404, { error: 'not found' });
      return res.writeHead(200, { 'Content-Type': 'application/pdf', 'Content-Disposition': `inline; filename="${name}"` }).end(readFileSync(path));
    }
    if (url.pathname === '/mcp-url') {
      if (!INTERNAL_KEY || url.searchParams.get('key') !== INTERNAL_KEY) return send(res, 401, { error: 'unauthorised' });
      const base = (process.env.PUBLIC_BASE_URL || '').trim().replace(/\/$/, '').replace(/^(?!https?:)/, 'https://');
      return html(res, 200, 'Connector address: ' + (base || 'PUBLIC_BASE_URL is not set') + '/mcp/' + mcpSignature(INTERNAL_KEY));
    }
    if (url.pathname.startsWith('/mcp/')) return handleMcp(req, res, url.pathname.split('/')[2], INTERNAL_KEY, config);
    if (url.pathname === '/run/dashboard') {
      if (!INTERNAL_KEY || url.searchParams.get('key') !== INTERNAL_KEY) return send(res, 401, { error: 'unauthorised' });
      const toAll = url.searchParams.get('all') === 'yes';
      run(!toAll);
      return html(res, 200, toAll ? 'BCS dashboard run started, sending to both recipients.' : 'BCS dashboard run started, sending to the owner only.');
    }
    if (url.pathname === '/run/fixes') {
      if (!INTERNAL_KEY || url.searchParams.get('key') !== INTERNAL_KEY) return send(res, 401, { error: 'unauthorised' });
      const live = url.searchParams.get('all') === 'yes';
      runFixes(!live);
      return html(res, 200, live ? 'Fixes run started. It follows the FIXES_TEST_ONLY setting: to everyone when that is false.' : 'Test run started. It sends to the owner only. Check WhatsApp in a few minutes.');
    }
    if (url.pathname === '/debug/payments') {
      if (!INTERNAL_KEY || url.searchParams.get('key') !== INTERNAL_KEY) return send(res, 401, { error: 'unauthorised' });
      const company = url.searchParams.get('company') || 'bcs';
      const r = await withCompany(company, () => xeroGetAllPages(config, '/Payments', 'Payments', { where: 'Date>=DateTime(2026,11,1)' }));
      const sh = r.items.map(shapePayment);
      const cnt = (f) => sh.filter(f).length;
      return send(res, 200, { company, total: sh.length, reconciled_true: cnt((p) => p.isReconciled === true), reconciled_false: cnt((p) => p.isReconciled === false), reconciled_null: cnt((p) => p.isReconciled === null),
        statuses: [...new Set(sh.map((p) => p.status))], raw_keys: r.items[0] ? Object.keys(r.items[0]) : [],
        samples: sh.filter((p) => [19000, 1899.25].includes(p.amount)).map((p) => ({ date: p.date, amount: p.amount, status: p.status, isReconciled: p.isReconciled, account: p.account?.name })) });
    }
    if (url.pathname === '/auth/info') {
      const id = config.clientId;
      return send(res, 200, { redirect_uri_sent_to_xero: authRedirect(), public_base_url_raw: process.env.PUBLIC_BASE_URL || null, client_id_hint: id.slice(0, 4) + '...' + id.slice(-4), client_id_length: id.length });
    }
    // One-off sign-in for this hosted service (replaces copying tokens from a computer). Start: /auth/start?company=bcs&key=<INTERNAL_KEY>
    if (url.pathname === '/auth/start') {
      const company = url.searchParams.get('company');
      if (!INTERNAL_KEY || url.searchParams.get('key') !== INTERNAL_KEY || !COMPANIES.includes(company)) return send(res, 401, { error: 'unauthorised' });
      const base = (process.env.PUBLIC_BASE_URL || '').trim().replace(/\/$/, '');
      if (!base) return send(res, 500, { error: 'PUBLIC_BASE_URL is not set' });
      const state = randomBytes(16).toString('hex');
      AUTH_STATES.set(state, { company, at: Date.now() });
      const q = new URLSearchParams({ response_type: 'code', client_id: config.clientId, redirect_uri: authRedirect(), scope: SCOPES.join(' '), state });
      return res.writeHead(302, { Location: `${XERO.AUTHORIZE_URL}?${q}` }).end();
    }
    if (url.pathname === '/auth/callback') {
      const st = AUTH_STATES.get(url.searchParams.get('state') || '');
      AUTH_STATES.delete(url.searchParams.get('state') || '');
      if (!st || Date.now() - st.at > 15 * 60 * 1000) return html(res, 400, 'Sign-in link expired or not recognised. Start again.');
      const code = url.searchParams.get('code');
      if (!code) return html(res, 400, 'Xero did not return a code: ' + (url.searchParams.get('error') || 'unknown'));
      const basic = Buffer.from(`${config.clientId}:${config.clientSecret}`).toString('base64');
      const r = await fetch(XERO.TOKEN_URL, { method: 'POST', headers: { Authorization: `Basic ${basic}`, 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({ grant_type: 'authorization_code', code, redirect_uri: authRedirect() }) });
      if (!r.ok) return html(res, 502, 'Xero refused the sign-in (HTTP ' + r.status + ').');
      const tok = await r.json();
      const conns = await listConnections(tok.access_token);
      const want = st.company === 'bcs' ? /catering/i : /point of sale/i;
      const t = conns.find((c) => want.test(c.tenantName || '')) || null;
      if (!t) return html(res, 400, 'Signed in, but no organisation matching ' + st.company.toUpperCase() + ' was selected. Tick only the right organisation and start again.');
      withCompany(st.company, () => writeTokens({ access_token: tok.access_token, refresh_token: tok.refresh_token, expires_at: Date.now() + tok.expires_in * 1000,
        scope: tok.scope, tenantId: t.tenantId, tenantName: t.tenantName, connected_at: new Date().toISOString() }));
      console.log('auth: connected', st.company, t.tenantName);
      return html(res, 200, 'Connected: ' + t.tenantName + '. You can close this tab.');
    }
    if (url.pathname === '/internal/xero') {
      if (!INTERNAL_KEY || req.headers['x-internal-key'] !== INTERNAL_KEY) return send(res, 401, { error: 'unauthorised' });
      const company = url.searchParams.get('company');
      const path = url.searchParams.get('path');
      if (!ALLOWED[path]) return send(res, 400, { error: 'path not allowed' });
      const params = {};
      for (const [k, v] of url.searchParams) if (!['company', 'path'].includes(k)) params[k] = v;
      const result = await withCompany(company, () => xeroGetAllPages(config, path, ALLOWED[path], params));
      return send(res, 200, { company, path, requests: result.requests, count: result.items.length, items: SHAPE[path] ? result.items.map(SHAPE[path]) : result.items });
    }
    send(res, 404, { error: 'not found' });
  } catch (e) {
    send(res, 500, { error: e.message });
  }
}).listen(PORT, () => { console.log(`listening on ${PORT}`); selfTest(config); startScheduler(); });

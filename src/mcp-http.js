/**
 * Hosted read-only Xero MCP endpoint (Streamable HTTP, stateless).
 * URL: /mcp/<signature>, where the signature is an HMAC of "agl-mcp" made with INTERNAL_KEY, so the URL
 * cannot be guessed and INTERNAL_KEY itself never appears in it. Only read tools exist (src/mcp-tools.js).
 */
import { createHmac, timingSafeEqual } from 'node:crypto';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import { registerTools } from './mcp-tools.js';

export const mcpSignature = (key) => createHmac('sha256', key).update('agl-mcp').digest('hex').slice(0, 40);

export async function handleMcp(req, res, sig, key, config) {
  const want = mcpSignature(key);
  const ok = key && sig && sig.length === want.length && timingSafeEqual(Buffer.from(sig), Buffer.from(want));
  if (!ok) return res.writeHead(404, { 'Content-Type': 'application/json' }).end(JSON.stringify({ error: 'not found' }));
  if (req.method !== 'POST') return res.writeHead(405, { 'Content-Type': 'application/json', Allow: 'POST' }).end(JSON.stringify({ jsonrpc: '2.0', error: { code: -32000, message: 'Method not allowed' }, id: null }));
  let raw = ''; for await (const c of req) { raw += c; if (raw.length > 1e6) return res.writeHead(413).end(); }
  let body; try { body = JSON.parse(raw); } catch { return res.writeHead(400, { 'Content-Type': 'application/json' }).end(JSON.stringify({ jsonrpc: '2.0', error: { code: -32700, message: 'Parse error' }, id: null })); }
  const server = new McpServer({ name: 'agl-xero-readonly-hosted', version: '1.0.0' });
  registerTools(server, config);
  const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined });
  res.on('close', () => { transport.close(); server.close(); });
  await server.connect(transport);
  await transport.handleRequest(req, res, body);
}

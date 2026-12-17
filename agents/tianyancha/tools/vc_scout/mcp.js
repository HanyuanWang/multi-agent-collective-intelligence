// 天眼查 MCP 客户端（机构投资事件 / 企业档案）
// 凭据：~/.tyc/config.json；access token 15 分钟，refresh token 会轮换，刷新后必须回写。
const fs = require('fs');
const os = require('os');
const path = require('path');
const https = require('https');

const CFG_PATH = process.env.TYC_CONFIG || path.join(os.homedir(), '.tyc', 'config.json');

let cfg = null;
let sessionId = null;
let rpcId = 0;
let reqCount = 0;

function load() {
  if (!fs.existsSync(CFG_PATH)) throw new Error('TYC_CONFIG_MISSING: ' + CFG_PATH);
  cfg = JSON.parse(fs.readFileSync(CFG_PATH, 'utf8'));
  return cfg;
}

function httpJson(method, urlStr, headers, body) {
  return new Promise((resolve, reject) => {
    const u = new URL(urlStr);
    const data = body ? Buffer.from(body) : null;
    const h = Object.assign({}, headers);
    if (data) h['Content-Length'] = data.length;
    reqCount++;
    const req = https.request({
      hostname: u.hostname, port: u.port || 443, path: u.pathname + u.search,
      method, headers: h, timeout: 60000
    }, res => {
      const chunks = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text: Buffer.concat(chunks).toString('utf8') }));
    });
    req.on('error', reject);
    req.on('timeout', () => req.destroy(new Error('TIMEOUT')));
    if (data) req.write(data);
    req.end();
  });
}

function save() { fs.writeFileSync(CFG_PATH, JSON.stringify(cfg, null, 2)); }

async function ensureToken(force) {
  if (!cfg) load();
  const exp = cfg.oauth.accessTokenExpiresAt || 0;
  if (!force && exp - Date.now() > 120000) return;
  const o = cfg.oauth;
  const body = new URLSearchParams({
    grant_type: 'refresh_token', refresh_token: o.refreshToken,
    client_id: o.clientId, resource: o.resource || cfg.url
  }).toString();
  const r = await httpJson('POST', o.tokenEndpoint, {
    'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'
  }, body);
  if (r.status !== 200) throw new Error('REFRESH_FAILED ' + r.status + ' ' + r.text.slice(0, 300));
  const j = JSON.parse(r.text);
  cfg.headers.Authorization = 'Bearer ' + j.access_token;
  cfg.oauth.accessTokenExpiresAt = Date.now() + (j.expires_in || 900) * 1000;
  if (j.refresh_token) cfg.oauth.refreshToken = j.refresh_token;
  cfg.oauth.updatedAt = Date.now();
  save();
}

function parseSse(text) {
  const out = [];
  for (const block of text.split(/\r?\n\r?\n/)) {
    let data = '';
    for (const l of block.split(/\r?\n/)) if (l.startsWith('data:')) data += l.slice(5).trim();
    if (!data) continue;
    try { out.push(JSON.parse(data)); } catch (e) { }
  }
  return out;
}

async function rpc(method, params, isNotify) {
  const payload = { jsonrpc: '2.0', method };
  if (!isNotify) payload.id = ++rpcId;
  if (params !== undefined) payload.params = params;
  const headers = {
    'Authorization': cfg.headers.Authorization,
    'Content-Type': 'application/json',
    'Accept': 'application/json, text/event-stream'
  };
  if (sessionId) headers['Mcp-Session-Id'] = sessionId;
  const r = await httpJson('POST', cfg.url, headers, JSON.stringify(payload));
  if (r.headers['mcp-session-id']) sessionId = r.headers['mcp-session-id'];
  if (r.status === 401) { await ensureToken(true); return rpc(method, params, isNotify); }
  if (r.status >= 400) throw new Error('HTTP ' + r.status + ' ' + r.text.slice(0, 300));
  if (isNotify) return null;
  const msgs = parseSse(r.text);
  const hit = msgs.find(m => m.id === payload.id) || (msgs.length === 1 ? msgs[0] : null);
  if (!hit) {
    let j;
    try { j = JSON.parse(r.text); } catch (e) { throw new Error('UNPARSED_RESPONSE ' + r.text.slice(0, 200)); }
    if (j.error) throw new Error('RPC_ERROR ' + JSON.stringify(j.error).slice(0, 300));
    return j.result !== undefined ? j.result : j;
  }
  if (hit.error) throw new Error('RPC_ERROR ' + JSON.stringify(hit.error).slice(0, 300));
  if (hit.result !== undefined && hit.jsonrpc) return hit.result;
  return hit;
}

async function connect() {
  await ensureToken(false);
  const init = await rpc('initialize', {
    protocolVersion: '2024-11-05', capabilities: {},
    clientInfo: { name: 'yanxu-vc-scout', version: '2.0.0' }
  });
  await rpc('notifications/initialized', {}, true);
  return init;
}

async function callTool(name, args) {
  if (!sessionId) await connect();
  const res = await rpc('tools/call', { name, arguments: args || {} });
  const texts = (res && res.content || []).filter(c => c.type === 'text').map(c => c.text);
  return { text: texts.join('\n'), isError: !!res.isError };
}

const stats = () => ({ requests: reqCount });

async function listTools() {
  if (!sessionId) await connect();
  const res = await rpc('tools/list', {});
  return res?.tools || [];
}

// 只读检查（不刷新 token），供后端状态接口使用
function inspectCredential() {
  if (!fs.existsSync(CFG_PATH)) return { configured: false, path: CFG_PATH };
  let c;
  try { c = JSON.parse(fs.readFileSync(CFG_PATH, 'utf8')); } catch (e) {
    return { configured: true, valid_json: false, path: CFG_PATH };
  }
  const exp = c?.oauth?.accessTokenExpiresAt || 0;
  return {
    configured: true, valid_json: true, path: CFG_PATH,
    has_refresh_token: !!c?.oauth?.refreshToken,
    access_expires_at: exp ? new Date(exp).toISOString() : null,
    access_valid: exp - Date.now() > 0,
    endpoint: c?.url || null,
    updated_at: c?.oauth?.updatedAt ? new Date(c.oauth.updatedAt).toISOString() : null
  };
}

module.exports = { connect, callTool, listTools, stats, ensureToken, inspectCredential, cfgPath: CFG_PATH };

import { spawn } from 'node:child_process';
import { createHash, timingSafeEqual } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);
const HOST = (process.env.MCP_BRIDGE_HOST || '127.0.0.1').trim();
const PORT = Number(process.env.MCP_BRIDGE_PORT || 5841);
const TOKEN_FILE = (process.env.MCP_BRIDGE_TOKEN_FILE || '').trim();
const MCP_STDIO_BIN = (process.env.MCP_STDIO_BIN || '').trim();
const SERVICE_NAME = (process.env.MCP_BRIDGE_SERVICE_NAME || 'stdio-mcp-http-bridge').trim();
const REQUEST_TIMEOUT_MS = Number(process.env.MCP_BRIDGE_TIMEOUT_MS || 30000);
const MAX_BODY_BYTES = 2 * 1024 * 1024;

if (!LOOPBACK_HOSTS.has(HOST.toLowerCase())) {
  throw new Error('MCP_BRIDGE_HOST must be a loopback address.');
}
if (!Number.isInteger(PORT) || PORT < 1 || PORT > 65535) {
  throw new Error('MCP_BRIDGE_PORT must be a valid TCP port (1-65535).');
}
if (!Number.isFinite(REQUEST_TIMEOUT_MS) || REQUEST_TIMEOUT_MS < 1000) {
  throw new Error('MCP_BRIDGE_TIMEOUT_MS must be at least 1000.');
}
if (!TOKEN_FILE) {
  throw new Error('MCP_BRIDGE_TOKEN_FILE is required.');
}
if (!MCP_STDIO_BIN) {
  throw new Error('MCP_STDIO_BIN is required.');
}

function parseArgs(raw) {
  if (!raw || !raw.trim()) return [];
  const parsed = JSON.parse(raw);
  if (!Array.isArray(parsed) || !parsed.every((item) => typeof item === 'string')) {
    throw new Error('MCP_STDIO_ARGS must be a JSON array of strings.');
  }
  return parsed;
}

const MCP_STDIO_ARGS = parseArgs(process.env.MCP_STDIO_ARGS);
const rawExpectedToken = readFileSync(TOKEN_FILE, 'utf8').trim();
if (Buffer.byteLength(rawExpectedToken, 'utf8') < 16) {
  throw new Error('Bridge bearer token must be at least 16 bytes.');
}
const expectedDigest = createHash('sha256').update(rawExpectedToken, 'utf8').digest();

function isAuthorized(authHeader) {
  if (typeof authHeader !== 'string') return false;
  const match = /^Bearer\s+([^\s]+)$/i.exec(authHeader.trim());
  if (!match) return false;
  const actualDigest = createHash('sha256').update(match[1], 'utf8').digest();
  return timingSafeEqual(actualDigest, expectedDigest);
}

function sendJson(res, statusCode, payload, extraHeaders = {}) {
  res.writeHead(statusCode, {
    'Content-Type': 'application/json',
    'X-Content-Type-Options': 'nosniff',
    'Cache-Control': 'no-store',
    ...extraHeaders,
  });
  res.end(JSON.stringify(payload));
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isValidJsonRpcRequest(value) {
  if (!isPlainObject(value)) return false;
  if (value.jsonrpc !== '2.0') return false;
  if (typeof value.method !== 'string' || !value.method.trim()) return false;
  if (
    Object.hasOwn(value, 'params') &&
    value.params !== undefined &&
    !Array.isArray(value.params) &&
    !isPlainObject(value.params)
  ) {
    return false;
  }
  if (
    Object.hasOwn(value, 'id') &&
    value.id !== null &&
    value.id !== undefined &&
    ((typeof value.id !== 'string' && typeof value.id !== 'number') ||
      value.id === '__bridge_init__')
  ) {
    return false;
  }
  return true;
}

function childEnv() {
  const env = { ...process.env };
  delete env.MCP_BRIDGE_TOKEN_FILE;
  delete env.MCP_BRIDGE_TOKEN;
  return env;
}

let child = null;
let rl = null;
let initialized = false;
let queue = Promise.resolve();
const pending = new Map();

function resetChild(reason) {
  for (const [id, entry] of pending.entries()) {
    clearTimeout(entry.timer);
    entry.reject(new Error(reason));
    pending.delete(id);
  }
  initialized = false;
  if (rl) {
    rl.close();
    rl = null;
  }
  if (child) {
    try {
      child.kill('SIGTERM');
    } catch {}
    child = null;
  }
}

function ensureChild() {
  if (child && !child.killed && child.exitCode === null) return child;
  const proc = spawn(MCP_STDIO_BIN, MCP_STDIO_ARGS, {
    stdio: ['pipe', 'pipe', 'pipe'],
    env: childEnv(),
  });
  proc.stderr.on('data', () => {});
  proc.on('exit', (code, signal) => {
    if (child === proc) {
      resetChild(`${SERVICE_NAME} child exited (${code ?? signal})`);
    }
  });
  proc.on('error', (err) => {
    if (child === proc) {
      resetChild(`${SERVICE_NAME} child error: ${err.message}`);
    }
  });
  rl = createInterface({ input: proc.stdout, crlfDelay: Infinity });
  rl.on('line', (line) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    let msg;
    try {
      msg = JSON.parse(trimmed);
    } catch {
      return;
    }
    if (isPlainObject(msg) && Object.hasOwn(msg, 'id') && pending.has(String(msg.id))) {
      const entry = pending.get(String(msg.id));
      clearTimeout(entry.timer);
      pending.delete(String(msg.id));
      entry.resolve(msg);
    }
  });
  child = proc;
  initialized = false;
  return proc;
}

function sendJsonRpc(payload, timeoutMs = REQUEST_TIMEOUT_MS) {
  if (!isValidJsonRpcRequest(payload)) {
    return Promise.reject(new TypeError('Invalid JSON-RPC request'));
  }
  const task = queue.then(async () => {
    const proc = ensureChild();
    const isNotification = payload.id === undefined || payload.id === null;

    if (!initialized && payload.method !== 'initialize') {
      await new Promise((resolve, reject) => {
        const initId = '__bridge_init__';
        const timer = setTimeout(() => {
          pending.delete(initId);
          reject(new Error(`${SERVICE_NAME} initialize timeout`));
        }, 15000);
        pending.set(initId, { resolve, reject, timer });
        proc.stdin.write(
          JSON.stringify({
            jsonrpc: '2.0',
            id: initId,
            method: 'initialize',
            params: {
              protocolVersion: '2024-11-05',
              capabilities: {},
              clientInfo: { name: SERVICE_NAME, version: '1.0.0' },
            },
          }) + '\n',
        );
      });
      proc.stdin.write(
        JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized', params: {} }) + '\n',
      );
      initialized = true;
    }

    if (isNotification) {
      proc.stdin.write(JSON.stringify(payload) + '\n');
      return null;
    }

    const key = String(payload.id);
    const response = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pending.delete(key);
        reject(new Error(`${SERVICE_NAME} request timeout`));
      }, timeoutMs);
      pending.set(key, { resolve, reject, timer });
      proc.stdin.write(JSON.stringify(payload) + '\n');
    });

    if (payload.method === 'initialize') {
      initialized = true;
    }
    return response;
  });
  queue = task.catch(() => {});
  return task;
}

const server = createServer(async (req, res) => {
  const urlPath = (req.url || '/').split('?')[0];

  if (req.method === 'GET' && urlPath === '/health') {
    sendJson(res, 200, { ok: true, service: SERVICE_NAME });
    return;
  }

  if (urlPath !== '/mcp') {
    sendJson(res, 404, { error: 'Not found' });
    return;
  }

  if (!isAuthorized(req.headers.authorization)) {
    req.resume();
    sendJson(res, 401, { error: 'Unauthorized' });
    return;
  }

  if (req.method === 'GET') {
    sendJson(
      res,
      405,
      { error: 'SSE stream not offered; use POST JSON-RPC' },
      { Allow: 'POST, DELETE' },
    );
    return;
  }

  if (req.method === 'DELETE') {
    sendJson(res, 200, { ok: true });
    return;
  }

  if (req.method !== 'POST') {
    sendJson(res, 405, { error: 'Method not allowed' }, { Allow: 'POST, DELETE' });
    return;
  }

  try {
    const chunks = [];
    let size = 0;
    for await (const chunk of req) {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        req.resume();
        sendJson(res, 413, { error: 'Payload too large' });
        return;
      }
      chunks.push(chunk);
    }
    const bodyText = Buffer.concat(chunks).toString('utf8');
    const parsed = JSON.parse(bodyText);

    if (Array.isArray(parsed)) {
      if (!parsed.length || !parsed.every(isValidJsonRpcRequest)) {
        sendJson(res, 400, {
          jsonrpc: '2.0',
          id: null,
          error: { code: -32600, message: 'Invalid Request' },
        });
        return;
      }
      const results = [];
      for (const item of parsed) {
        const out = await sendJsonRpc(item);
        if (out !== null) results.push(out);
      }
      if (!results.length) {
        res.writeHead(202, {
          'X-Content-Type-Options': 'nosniff',
          'Cache-Control': 'no-store',
        });
        res.end();
        return;
      }
      sendJson(res, 200, results);
      return;
    }

    if (!isValidJsonRpcRequest(parsed)) {
      sendJson(res, 400, {
        jsonrpc: '2.0',
        id: null,
        error: { code: -32600, message: 'Invalid Request' },
      });
      return;
    }

    const out = await sendJsonRpc(parsed);
    if (out === null) {
      res.writeHead(202, {
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store',
      });
      res.end();
      return;
    }
    sendJson(res, 200, out);
  } catch (err) {
    if (err instanceof SyntaxError) {
      sendJson(res, 400, {
        jsonrpc: '2.0',
        id: null,
        error: { code: -32700, message: 'Invalid JSON payload' },
      });
      return;
    }
    sendJson(res, 500, {
      jsonrpc: '2.0',
      id: null,
      error: { code: -32603, message: 'Bridge error' },
    });
  }
});

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => {
    resetChild('shutdown');
    server.close(() => process.exit(0));
  });
}

server.listen(PORT, HOST, () => {
  process.stdout.write(`${SERVICE_NAME} listening on http://${HOST}:${PORT}/mcp\n`);
});

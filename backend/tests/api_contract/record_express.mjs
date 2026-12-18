// Records the Express API's responses to scenario.json in expected_express.json.
//
//   node backend/tests/api_contract/record_express.mjs           write expected_express.json
//   node backend/tests/api_contract/record_express.mjs --check   fail if it is out of date
//
// Run from anywhere with Node 26 (`nvm use` in the repository root); the script works from
// server/ so that env.js loads server/.env, and needs NODE_ENV=test (set below, before env.js
// is imported) so that it uses TEST_DATABASE_URL. It follows the safeguards of the Express
// database tests: the env.js guard, the current_database() check and the shared test database
// lock, taken before any DROP and released only after the pool has closed. Never run it while
// the Express or Python database tests are running.
//
// The login rate limit: authRoutes.js uses a limit of 1000 when NODE_ENV=test and the real 20
// otherwise, deciding when the module is first imported. env.js, the database pool and the guard
// are imported with NODE_ENV=test (so only TEST_DATABASE_URL is used); NODE_ENV is then set to
// "contract-recording" only while app.js and its routes are imported, and restored before
// anything else runs, so the recording shows the production limit (20 per 15 minutes).
//
// Nothing reaches the network or the football API: fetch is replaced first and any call fails
// the recording. The configuration is changed in memory only, with synthetic values (football
// token, JWT secret, browser origins), matching backend/tests/api_support.py. The real secrets
// that env.js reads from server/.env are never used or printed.
//
// Requests are written byte for byte to a raw socket (Connection: close), so the request
// target, the headers and the body framing are exactly what the scenario says. Responses are
// normalised in the same way as backend/tests/test_api_contract.py does it:
// - the date, connection and keep-alive headers are dropped (they describe the connection);
// - header names are lowercase and sorted (header order is not part of the contract);
// - a step's `mask` replaces only the values it names, after checking their format: the health
//   check's timestamp and uptime, creation times, login tokens (format "jwt": HS256, claims
//   sub, iat and exp in that order, seven days apart), the seconds in the rate limit headers,
//   and the ETags that depend on them.
//
// Steps may use `{{token:<step>}}` (the data.token of an earlier step's response) and
// `{{etag:<step>}}`, each backend using its own earlier responses, and `repeat: n` to send the
// same request n times and record only the last response.
// Nothing else is masked. Never edit expected_express.json by hand.
import { chdir } from 'node:process';
import { readFile, writeFile } from 'node:fs/promises';
import net from 'node:net';
import { fileURLToPath } from 'node:url';

process.env.NODE_ENV = 'test';
chdir(fileURLToPath(new URL('../../../server/', import.meta.url)));

const { config } = await import('../../../server/src/config/env.js');
const { pool } = await import('../../../server/src/config/db.js');
const { assertConnectedToTestDatabase } = await import('../../../server/src/config/testDatabaseGuard.js');
const { acquireTestDatabaseLock } = await import('../../../server/tests/support/testDatabaseLock.js');
const footballService = await import('../../../server/src/services/footballService.js');
if (!config.isTest || !config.databaseUrl) throw new Error('env.js must load the test configuration first');
process.env.NODE_ENV = 'contract-recording';
let createApp;
try {
  ({ createApp } = await import('../../../server/src/app.js'));
} finally {
  process.env.NODE_ENV = 'test';
}

const EXPECTED = new URL('./expected_express.json', import.meta.url);
const DROPPED_HEADERS = new Set(['date', 'connection', 'keep-alive']);
const ISO_DATE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;
const JWT = /^([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]{43}$/;
const RATE_LIMIT = /^limit=(\d+), remaining=(\d+), reset=(\d+)$/;
const WINDOW_SECONDS = 900;
const CHUNK_SIZE = 4096;

let providerRequests = 0;
globalThis.fetch = async () => {
  providerRequests += 1;
  throw new TypeError('fetch failed');
};

function configure() {
  // The same synthetic values as backend/tests/api_support.py and football_support.py.
  config.clientOrigins = ['http://localhost:5173', 'https://app.example.test'];
  config.jwtSecret = 'synthetic-jwt-secret-for-contract-tests-only';
  Object.assign(config.football, { provider: 'football-data', season: 2026, cacheTtlMinutes: 60 });
  Object.assign(config.football.footballData, {
    token: 'synthetic-token-not-real',
    baseUrl: 'https://football-data.invalid/v4',
    competition: 'PL',
    competitionId: 2021,
    requestsPerMinute: 10,
  });
  footballService._resetStateForTests();
}

function bodyBytes(body) {
  if (body === undefined) return null;
  if (body.text !== undefined) return Buffer.from(body.text, 'utf8');
  if (body.base64 !== undefined) return Buffer.from(body.base64, 'base64');
  const prefix = '{"padding":"';
  const suffix = '"}';
  return Buffer.from(prefix + 'x'.repeat(body.jsonOfSize - prefix.length - suffix.length) + suffix, 'utf8');
}

function substitute(value, remembered) {
  return value.replace(/\{\{(etag|strong-etag|token):([^}]+)\}\}/g, (_match, kind, id) => {
    const saved = remembered.get(`${kind === 'token' ? 'token' : 'etag'}:${id}`);
    if (saved === undefined) throw new Error(`No ${kind} recorded for step ${id}`);
    return kind === 'strong-etag' ? saved.replace(/^W\//, '') : saved;
  });
}

function requestBytes(request, remembered) {
  const body = bodyBytes(request.body);
  const chunked = request.body?.chunked === true;
  const lines = [`${request.method} ${request.target} HTTP/1.1`, 'host: 127.0.0.1', 'connection: close'];
  for (const [name, value] of request.headers ?? []) lines.push(`${name}: ${substitute(value, remembered)}`);
  if (body && chunked) lines.push('transfer-encoding: chunked');
  else if (body) lines.push(`content-length: ${body.length}`);
  const parts = [Buffer.from(`${lines.join('\r\n')}\r\n\r\n`, 'latin1')];
  if (body && chunked) {
    for (let start = 0; start < body.length; start += CHUNK_SIZE) {
      const chunk = body.subarray(start, start + CHUNK_SIZE);
      parts.push(Buffer.from(`${chunk.length.toString(16)}\r\n`), chunk, Buffer.from('\r\n'));
    }
    parts.push(Buffer.from('0\r\n\r\n'));
  } else if (body) {
    parts.push(body);
  }
  return Buffer.concat(parts);
}

function decodeChunked(data) {
  const parts = [];
  let offset = 0;
  for (;;) {
    const end = data.indexOf('\r\n', offset);
    const size = parseInt(data.subarray(offset, end).toString('latin1'), 16);
    if (size === 0) return Buffer.concat(parts);
    parts.push(data.subarray(end + 2, end + 2 + size));
    offset = end + 2 + size + 2;
  }
}

function parseResponse(data) {
  const split = data.indexOf('\r\n\r\n');
  const [statusLine, ...headerLines] = data.subarray(0, split).toString('latin1').split('\r\n');
  const headers = {};
  for (const line of headerLines) {
    const colon = line.indexOf(':');
    const name = line.slice(0, colon).toLowerCase();
    const value = line.slice(colon + 1).trim();
    headers[name] = name in headers ? `${headers[name]}, ${value}` : value;
  }
  const rest = data.subarray(split + 4);
  const body = headers['transfer-encoding'] === 'chunked' ? decodeChunked(rest) : rest;
  return { status: Number(statusLine.split(' ')[1]), headers, body };
}

function send(port, bytes) {
  return new Promise((resolve, reject) => {
    const socket = net.connect(port, '127.0.0.1');
    const received = [];
    socket.on('data', (chunk) => received.push(chunk));
    socket.on('end', () => resolve(parseResponse(Buffer.concat(received))));
    socket.on('error', reject);
    socket.write(bytes);
  });
}

function isLoginToken(value) {
  const match = typeof value === 'string' && JWT.exec(value);
  if (!match) return false;
  const decode = (part) => JSON.parse(Buffer.from(part, 'base64url').toString('utf8'));
  const header = decode(match[1]);
  const payload = decode(match[2]);
  return (
    JSON.stringify(header) === '{"alg":"HS256","typ":"JWT"}' &&
    JSON.stringify(Object.keys(payload)) === '["sub","iat","exp"]' &&
    /^[1-9]\d*$/.test(payload.sub) &&
    payload.exp - payload.iat === 7 * 24 * 60 * 60
  );
}

const BODY_FORMATS = {
  'iso-date': (value) => typeof value === 'string' && ISO_DATE.test(value),
  integer: (value) => Number.isInteger(value),
  jwt: isLoginToken,
};

function maskValue(value, format, where) {
  if (!BODY_FORMATS[format](value)) throw new Error(`${where} is not a ${format}: the mask would hide a real difference`);
  return `<${format}>`;
}

// Header values that contain seconds counted from the clock: only the seconds are masked.
function maskHeaderValue(value, format, where) {
  if (format === 'ratelimit') {
    const match = RATE_LIMIT.exec(value ?? '');
    if (match && Number(match[3]) <= WINDOW_SECONDS) return `limit=${match[1]}, remaining=${match[2]}, reset=<seconds>`;
  } else if (format === 'seconds' && /^\d+$/.test(value ?? '') && Number(value) <= WINDOW_SECONDS) {
    return '<seconds>';
  }
  throw new Error(`${where} is not a ${format} header: the mask would hide a real difference`);
}

function normalise(step, response) {
  const mask = step.mask ?? {};
  const headers = {};
  for (const name of Object.keys(response.headers).sort()) {
    if (DROPPED_HEADERS.has(name)) continue;
    headers[name] = (mask.headers ?? []).includes(name) ? '<masked>' : response.headers[name];
  }
  for (const [name, format] of Object.entries(mask.headerFormats ?? {})) {
    headers[name] = maskHeaderValue(response.headers[name], format, `${step.id} ${name}`);
  }
  for (const name of mask.headers ?? []) {
    if (!(name in headers)) throw new Error(`${step.id}: masked header ${name} is missing`);
  }
  const record = { id: step.id, status: response.status, headers };
  const text = response.body.toString('utf8');
  if (!mask.body) return { ...record, body: text };
  const json = JSON.parse(text);
  for (const [path, format] of Object.entries(mask.body)) {
    const keys = path.split('.');
    const parent = keys.slice(0, -1).reduce((value, key) => value[key], json);
    const last = keys.at(-1);
    parent[last] = maskValue(parent[last], format, `${step.id} ${path}`);
  }
  return { ...record, json };
}

function tokenOf(response) {
  try {
    return JSON.parse(response.body.toString('utf8'))?.data?.token;
  } catch {
    return undefined;
  }
}

async function record(steps, port) {
  const remembered = new Map();
  const results = [];
  const originalQuery = pool.query;
  for (const step of steps) {
    if (step.database === 'unavailable') pool.query = async () => Promise.reject(new Error('synthetic outage'));
    try {
      let response;
      for (let attempt = 0; attempt < (step.repeat ?? 1); attempt += 1) {
        response = await send(port, requestBytes(step.request, remembered));
      }
      if (response.headers.etag) remembered.set(`etag:${step.id}`, response.headers.etag);
      const token = tokenOf(response);
      if (token) remembered.set(`token:${step.id}`, token);
      results.push(normalise(step, response));
    } finally {
      pool.query = originalQuery;
    }
  }
  return results;
}

async function packageVersion(name) {
  const path = new URL(`../../../server/node_modules/${name}/package.json`, import.meta.url);
  return JSON.parse(await readFile(path, 'utf8')).version;
}

if (!config.isTest || process.env.NODE_ENV !== 'test') throw new Error('Run with NODE_ENV=test');
const scenario = JSON.parse(await readFile(new URL('./scenario.json', import.meta.url), 'utf8'));
const schema = await readFile(new URL('../../../database/schema.sql', import.meta.url), 'utf8');
configure();

let lock;
let server;
let results;
try {
  await assertConnectedToTestDatabase(pool);
  lock = await acquireTestDatabaseLock(config.databaseUrl);
  await pool.query('DROP TABLE IF EXISTS predictions, matches, users CASCADE');
  await pool.query(schema);
  server = createApp().listen(0, '127.0.0.1');
  await new Promise((resolve) => server.once('listening', resolve));
  results = await record(scenario.steps, server.address().port);
} finally {
  try {
    if (server) await new Promise((resolve) => server.close(resolve));
    await pool.end();
  } finally {
    await lock?.release();
  }
}
if (providerRequests) throw new Error(`${providerRequests} unexpected football provider requests`);

const recording = {
  description: 'Generated by record_express.mjs from scenario.json. Never edit by hand.',
  recordedWith: {
    node: process.versions.node.split('.')[0],
    express: await packageVersion('express'),
    helmet: await packageVersion('helmet'),
    cors: await packageVersion('cors'),
    'body-parser': await packageVersion('body-parser'),
    'express-rate-limit': await packageVersion('express-rate-limit'),
    jsonwebtoken: await packageVersion('jsonwebtoken'),
    bcryptjs: await packageVersion('bcryptjs'),
  },
  steps: results,
};
const text = `${JSON.stringify(recording, null, 2)}\n`;
if (process.argv.includes('--check')) {
  const current = await readFile(EXPECTED, 'utf8').catch(() => '');
  if (current !== text) {
    process.stderr.write('expected_express.json is out of date: run record_express.mjs without --check\n');
    process.exitCode = 1;
  }
} else {
  await writeFile(EXPECTED, text);
}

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
//   check's timestamp and uptime, and the ETag and Content-Length that depend on them.
// Nothing else is masked. Never edit expected_express.json by hand.
import { chdir } from 'node:process';
import { readFile, writeFile } from 'node:fs/promises';
import net from 'node:net';
import { fileURLToPath } from 'node:url';

process.env.NODE_ENV = 'test';
chdir(fileURLToPath(new URL('../../../server/', import.meta.url)));

const { createApp } = await import('../../../server/src/app.js');
const { pool } = await import('../../../server/src/config/db.js');
const { config } = await import('../../../server/src/config/env.js');
const { assertConnectedToTestDatabase } = await import('../../../server/src/config/testDatabaseGuard.js');
const { acquireTestDatabaseLock } = await import('../../../server/tests/support/testDatabaseLock.js');
const footballService = await import('../../../server/src/services/footballService.js');

const EXPECTED = new URL('./expected_express.json', import.meta.url);
const DROPPED_HEADERS = new Set(['date', 'connection', 'keep-alive']);
const ISO_DATE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;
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

function substitute(value, etags) {
  return value.replace(/\{\{(etag|strong-etag):([^}]+)\}\}/g, (_match, kind, id) => {
    const etag = etags.get(id);
    if (etag === undefined) throw new Error(`No ETag recorded for step ${id}`);
    return kind === 'etag' ? etag : etag.replace(/^W\//, '');
  });
}

function requestBytes(request, etags) {
  const body = bodyBytes(request.body);
  const chunked = request.body?.chunked === true;
  const lines = [`${request.method} ${request.target} HTTP/1.1`, 'host: 127.0.0.1', 'connection: close'];
  for (const [name, value] of request.headers ?? []) lines.push(`${name}: ${substitute(value, etags)}`);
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

function maskValue(value, format, where) {
  const valid = format === 'iso-date' ? typeof value === 'string' && ISO_DATE.test(value) : Number.isInteger(value);
  if (!valid) throw new Error(`${where} is not a ${format}: the mask would hide a real difference`);
  return `<${format}>`;
}

function normalise(step, response) {
  const mask = step.mask ?? {};
  const headers = {};
  for (const name of Object.keys(response.headers).sort()) {
    if (DROPPED_HEADERS.has(name)) continue;
    headers[name] = (mask.headers ?? []).includes(name) ? '<masked>' : response.headers[name];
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

async function record(steps, port) {
  const etags = new Map();
  const results = [];
  const originalQuery = pool.query;
  for (const step of steps) {
    if (step.database === 'unavailable') pool.query = async () => Promise.reject(new Error('synthetic outage'));
    try {
      const response = await send(port, requestBytes(step.request, etags));
      if (response.headers.etag) etags.set(step.id, response.headers.etag);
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

if (!config.isTest) throw new Error('Run with NODE_ENV=test');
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

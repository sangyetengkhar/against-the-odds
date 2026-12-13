// Integration tests: real Express app + real PostgreSQL test database.
// Uses development fixtures (FOOTBALL_PROVIDER=fixtures, no token needed). Requires TEST_DATABASE_URL: a local database whose name ends in _test.
import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createApp } from '../src/app.js';
import { pool } from '../src/config/db.js';
import { config } from '../src/config/env.js';
import { assertConnectedToTestDatabase } from '../src/config/testDatabaseGuard.js';
import { acquireTestDatabaseLock } from './support/testDatabaseLock.js';

let server;
let baseUrl;
let testDatabaseLock;

async function api(method, path, { body, token } = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    method,
    headers: {
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body),
  });
  const text = await response.text();
  return { status: response.status, body: text ? JSON.parse(text) : null };
}

before(async () => {
  config.football.provider = 'fixtures';
  const schema = await readFile(new URL('../../database/schema.sql', import.meta.url), 'utf8');
  await assertConnectedToTestDatabase(pool);
  // Shared with the Python tests: no other test run may use the database until after() releases it.
  testDatabaseLock = await acquireTestDatabaseLock(config.databaseUrl);
  await pool.query('DROP TABLE IF EXISTS predictions, matches, users CASCADE');
  await pool.query(schema);
  server = createApp().listen(0);
  baseUrl = `http://127.0.0.1:${server.address().port}/api`;
});

after(async () => {
  try {
    server?.close();
    await pool.end();
  } finally {
    // Released last, once every query of this file has finished (also after a failed setup).
    await testDatabaseLock?.release();
  }
});

const alice = { name: 'Alice Tester', email: 'alice@example.com', password: 'secret123' };
const bob = { name: 'Bob Tester', email: 'bob@example.com', password: 'secret456' };
const state = {};

describe('health', () => {
  test('GET /api/health reports database ok', async () => {
    const res = await api('GET', '/health');
    assert.equal(res.status, 200);
    assert.equal(res.body.data.database, 'ok');
  });

  test('unknown routes return 404 JSON', async () => {
    const res = await api('GET', '/nope');
    assert.equal(res.status, 404);
    assert.ok(res.body.error.message);
  });
});

describe('authentication', () => {
  test('register validates input (400 with field details)', async () => {
    const res = await api('POST', '/auth/register', { body: { name: 'A', email: 'bad', password: 'short' } });
    assert.equal(res.status, 400);
    assert.ok(res.body.error.details.name);
    assert.ok(res.body.error.details.email);
    assert.ok(res.body.error.details.password);
  });

  test('malformed JSON returns 400', async () => {
    const res = await fetch(`${baseUrl}/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{oops' });
    assert.equal(res.status, 400);
  });

  test('register creates a user (201) and never returns the password hash', async () => {
    const res = await api('POST', '/auth/register', { body: alice });
    assert.equal(res.status, 201);
    assert.equal(res.body.data.user.email, alice.email);
    assert.ok(res.body.data.token);
    assert.ok(!JSON.stringify(res.body).includes('password'));
    state.aliceToken = res.body.data.token;

    const { rows } = await pool.query('SELECT password_hash FROM users WHERE email = $1', [alice.email]);
    assert.notEqual(rows[0].password_hash, alice.password);
    assert.match(rows[0].password_hash, /^\$2[aby]\$12\$/, 'stored as a bcrypt hash');
  });

  test('duplicate email (any case) returns 409', async () => {
    const res = await api('POST', '/auth/register', { body: { ...alice, email: 'ALICE@example.com' } });
    assert.equal(res.status, 409);
  });

  test('login with wrong password returns 401', async () => {
    const res = await api('POST', '/auth/login', { body: { email: alice.email, password: 'wrongpass1' } });
    assert.equal(res.status, 401);
  });

  test('login with unknown email returns the same 401', async () => {
    const res = await api('POST', '/auth/login', { body: { email: 'nobody@example.com', password: 'whatever1' } });
    assert.equal(res.status, 401);
    assert.equal(res.body.error.message, 'Incorrect email or password');
  });

  test('login succeeds and /me returns the user', async () => {
    const login = await api('POST', '/auth/login', { body: { email: alice.email, password: alice.password } });
    assert.equal(login.status, 200);
    const me = await api('GET', '/auth/me', { token: login.body.data.token });
    assert.equal(me.status, 200);
    assert.equal(me.body.data.user.name, alice.name);
  });

  test('protected routes reject missing or invalid tokens with 401', async () => {
    assert.equal((await api('GET', '/auth/me')).status, 401);
    assert.equal((await api('GET', '/predictions', { token: 'not.a.token' })).status, 401);
  });

  test('logout returns 204', async () => {
    const res = await api('POST', '/auth/logout', { token: state.aliceToken });
    assert.equal(res.status, 204);
  });
});

describe('matches', () => {
  test('GET /api/matches returns fixtures labelled as development data', async () => {
    const res = await api('GET', '/matches');
    assert.equal(res.status, 200);
    assert.equal(res.body.data.length, 380);
    assert.equal(res.body.meta.source, 'fixtures');
  });

  test('status filter returns only upcoming fixtures', async () => {
    const res = await api('GET', '/matches?status=upcoming');
    assert.equal(res.status, 200);
    assert.ok(res.body.data.length > 0);
    assert.ok(res.body.data.every((m) => m.status === 'NS'));
    state.upcoming = res.body.data;
    state.finished = (await api('GET', '/matches?status=finished')).body.data;
  });

  test('GET /api/matches/:id returns one match, 404 for unknown, 400 for bad id', async () => {
    const id = state.upcoming[0].id;
    assert.equal((await api('GET', `/matches/${id}`)).body.data.id, id);
    assert.equal((await api('GET', '/matches/999999')).status, 404);
    assert.equal((await api('GET', '/matches/abc')).status, 400);
  });

  test('GET /api/matches/:id/analysis returns probabilities totalling 100', async () => {
    const res = await api('GET', `/matches/${state.upcoming[0].id}/analysis`);
    assert.equal(res.status, 200);
    const { homeWin, draw, awayWin } = res.body.data.analysis.probabilities;
    assert.equal(homeWin + draw + awayWin, 100);
    assert.equal(res.body.data.analysis.factors.length, 5);
  });
});

describe('prediction CRUD and ownership', () => {
  test('GET starts empty', async () => {
    const res = await api('GET', '/predictions', { token: state.aliceToken });
    assert.equal(res.status, 200);
    assert.deepEqual(res.body.data, []);
  });

  test('POST validates outcome and score consistency', async () => {
    const matchId = state.upcoming[0].id;
    const bad1 = await api('POST', '/predictions', { token: state.aliceToken, body: { matchId, predictedOutcome: 'WIN' } });
    assert.equal(bad1.status, 400);
    const bad2 = await api('POST', '/predictions', {
      token: state.aliceToken,
      body: { matchId, predictedOutcome: 'HOME', predictedHomeScore: 0, predictedAwayScore: 2 },
    });
    assert.equal(bad2.status, 400);
    assert.ok(bad2.body.error.details.predictedScore);
  });

  test('POST creates a prediction (201)', async () => {
    const res = await api('POST', '/predictions', {
      token: state.aliceToken,
      body: { matchId: state.upcoming[0].id, predictedOutcome: 'HOME', predictedHomeScore: 2, predictedAwayScore: 1 },
    });
    assert.equal(res.status, 201);
    assert.equal(res.body.data.predictedOutcome, 'HOME');
    assert.equal(res.body.data.match.id, state.upcoming[0].id);
    state.predictionId = res.body.data.id;
  });

  test('POST for the same match again returns 409', async () => {
    const res = await api('POST', '/predictions', {
      token: state.aliceToken,
      body: { matchId: state.upcoming[0].id, predictedOutcome: 'DRAW' },
    });
    assert.equal(res.status, 409);
  });

  test('POST for a match that already kicked off returns 409', async () => {
    const res = await api('POST', '/predictions', {
      token: state.aliceToken,
      body: { matchId: state.finished[0].id, predictedOutcome: 'DRAW' },
    });
    assert.equal(res.status, 409);
  });

  test('POST for a match that does not exist returns 404', async () => {
    const res = await api('POST', '/predictions', { token: state.aliceToken, body: { matchId: 999999, predictedOutcome: 'DRAW' } });
    assert.equal(res.status, 404);
  });

  test('GET lists the saved prediction, also filterable by matchId', async () => {
    const all = await api('GET', '/predictions', { token: state.aliceToken });
    assert.equal(all.body.data.length, 1);
    const one = await api('GET', `/predictions?matchId=${state.upcoming[0].id}`, { token: state.aliceToken });
    assert.equal(one.body.data[0].id, state.predictionId);
  });

  test('PUT updates the prediction (200) and clears the score when omitted', async () => {
    const res = await api('PUT', `/predictions/${state.predictionId}`, {
      token: state.aliceToken,
      body: { predictedOutcome: 'DRAW' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.body.data.predictedOutcome, 'DRAW');
    assert.equal(res.body.data.predictedHomeScore, null);
  });

  test('another user cannot see, edit or delete it (403)', async () => {
    const reg = await api('POST', '/auth/register', { body: bob });
    const bobToken = reg.body.data.token;
    assert.deepEqual((await api('GET', '/predictions', { token: bobToken })).body.data, []);
    const put = await api('PUT', `/predictions/${state.predictionId}`, { token: bobToken, body: { predictedOutcome: 'AWAY' } });
    assert.equal(put.status, 403);
    const del = await api('DELETE', `/predictions/${state.predictionId}`, { token: bobToken });
    assert.equal(del.status, 403);
  });

  test('PUT/DELETE on a missing prediction return 404', async () => {
    assert.equal((await api('PUT', '/predictions/999999', { token: state.aliceToken, body: { predictedOutcome: 'AWAY' } })).status, 404);
    assert.equal((await api('DELETE', '/predictions/999999', { token: state.aliceToken })).status, 404);
  });

  test('DELETE removes it (204) and it is gone from the database', async () => {
    const res = await api('DELETE', `/predictions/${state.predictionId}`, { token: state.aliceToken });
    assert.equal(res.status, 204);
    const { rows } = await pool.query('SELECT 1 FROM predictions WHERE id = $1', [state.predictionId]);
    assert.equal(rows.length, 0);
  });
});

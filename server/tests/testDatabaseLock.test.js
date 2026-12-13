// Tests the advisory lock shared with the Python database tests, using a fake client.
// None of these tests opens a database connection.
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { INTEGRATION_TEST_LOCK_KEY, acquireTestDatabaseLock } from './support/testDatabaseLock.js';

const KEY_DECIMAL = '4707474781363327828';

/** Records every call; `database` and `locked` decide what the fake server answers. */
function fakeClientClass({ database = 'against_the_odds_test', locked = true, failConnect = false, failUnlock = false } = {}) {
  const calls = [];
  class FakeClient {
    constructor(options) {
      calls.push(['new', options.connectionString]);
    }
    on() {} // the connection-loss handler is checked against a real server, not here
    async connect() {
      calls.push(['connect']);
      if (failConnect) throw new Error('connection refused');
    }
    async query(text, params) {
      calls.push(['query', text, params]);
      if (text.includes('current_database')) return { rows: [{ name: database }] };
      if (text.includes('pg_try_advisory_lock')) return { rows: [{ locked }] };
      if (text.includes('pg_advisory_unlock')) {
        if (failUnlock) throw new Error('connection terminated');
        return { rows: [{ pg_advisory_unlock: true }] };
      }
      throw new Error(`unexpected query: ${text}`);
    }
    async end() {
      calls.push(['end']);
    }
  }
  return { FakeClient, calls };
}

const SYNTHETIC_URL = 'postgresql://ato_test@localhost:5433/against_the_odds_test';
const step = (call) => (call[0] === 'query' ? call[1].match(/current_database|pg_try_advisory_lock|pg_advisory_unlock/)[0] : call[0]);

describe('the shared test database lock', () => {
  test('uses the exact 64-bit key shared with Python, without Number rounding', async () => {
    assert.equal(INTEGRATION_TEST_LOCK_KEY, 0x41544f5f54455354n);
    assert.equal(INTEGRATION_TEST_LOCK_KEY.toString(), KEY_DECIMAL);
    assert.ok(INTEGRATION_TEST_LOCK_KEY > BigInt(Number.MAX_SAFE_INTEGER));
    assert.notEqual(BigInt(Number(INTEGRATION_TEST_LOCK_KEY)), INTEGRATION_TEST_LOCK_KEY); // why it is a BigInt

    const python = await readFile(new URL('../../backend/app/test_database_guard.py', import.meta.url), 'utf8');
    const [, pythonKey] = python.match(/^INTEGRATION_TEST_LOCK_KEY = (0x[0-9A-Fa-f]+)$/m);
    assert.equal(BigInt(pythonKey), INTEGRATION_TEST_LOCK_KEY);
  });

  test('checks the connected database first, then takes the lock with the decimal key', async () => {
    const { FakeClient, calls } = fakeClientClass();
    await acquireTestDatabaseLock(SYNTHETIC_URL, { Client: FakeClient });
    assert.deepEqual(calls.map(step), ['new', 'connect', 'current_database', 'pg_try_advisory_lock']);
    assert.deepEqual(calls[3][2], [KEY_DECIMAL]);
  });

  test('refuses and closes its connection when another test run holds the lock', async () => {
    const { FakeClient, calls } = fakeClientClass({ locked: false });
    await assert.rejects(acquireTestDatabaseLock(SYNTHETIC_URL, { Client: FakeClient }), /holds the test database lock/);
    assert.equal(calls.at(-1)[0], 'end');
  });

  test('never takes the lock when the connection is not a test database', async () => {
    const { FakeClient, calls } = fakeClientClass({ database: 'against_the_odds' });
    await assert.rejects(acquireTestDatabaseLock(SYNTHETIC_URL, { Client: FakeClient }), /Refusing to reset tables/);
    assert.deepEqual(calls.map(step), ['new', 'connect', 'current_database', 'end']);
  });

  test('closes the connection when connecting fails', async () => {
    const { FakeClient, calls } = fakeClientClass({ failConnect: true });
    await assert.rejects(acquireTestDatabaseLock(SYNTHETIC_URL, { Client: FakeClient }), /connection refused/);
    assert.deepEqual(calls.map(step), ['new', 'connect', 'end']);
  });

  test('release unlocks, then closes the connection, only once', async () => {
    const { FakeClient, calls } = fakeClientClass();
    const lock = await acquireTestDatabaseLock(SYNTHETIC_URL, { Client: FakeClient });
    await lock.release();
    await lock.release();
    assert.deepEqual(calls.slice(4).map(step), ['pg_advisory_unlock', 'end']);
    assert.deepEqual(calls[4][2], [KEY_DECIMAL]);
  });

  test('release still closes the connection when unlocking fails', async () => {
    const { FakeClient, calls } = fakeClientClass({ failUnlock: true });
    const lock = await acquireTestDatabaseLock(SYNTHETIC_URL, { Client: FakeClient });
    await assert.rejects(lock.release(), /connection terminated/);
    assert.equal(calls.at(-1)[0], 'end');
  });
});

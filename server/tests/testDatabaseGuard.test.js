// Tests the safeguards that keep the automated tests away from any database except a local
// "_test" database. None of these tests opens a database connection.
import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  assertSafeTestDatabase,
  assertConnectedToTestDatabase,
  describeDatabaseUrl,
} from '../src/config/testDatabaseGuard.js';

const DEV = 'postgresql://dev@localhost:5433/against_the_odds';
const TEST = 'postgresql://dev@localhost:5433/against_the_odds_test';

const rejects = (options, pattern) => assert.throws(() => assertSafeTestDatabase(options), pattern);

describe('describeDatabaseUrl', () => {
  test('reads host, port and database name', () => {
    assert.deepEqual(describeDatabaseUrl(TEST), {
      host: 'localhost',
      port: '5433',
      database: 'against_the_odds_test',
      isLocal: true,
    });
  });

  test('uses the default port and treats IPv6 loopback and socket directories as local', () => {
    assert.equal(describeDatabaseUrl('postgresql://localhost/app_test').port, '5432');
    assert.equal(describeDatabaseUrl('postgresql://u@[::1]:5433/app_test').isLocal, true);
    assert.equal(describeDatabaseUrl('postgresql:///app_test?host=/tmp').isLocal, true);
  });

  test('uses ?host= and ?port= overrides, as pg does', () => {
    const parts = describeDatabaseUrl('postgresql://localhost:5433/app_test?host=db.example.com&port=6543');
    assert.equal(parts.host, 'db.example.com');
    assert.equal(parts.port, '6543');
    assert.equal(parts.isLocal, false);
  });
});

describe('assertSafeTestDatabase', () => {
  test('accepts a separate local _test database', () => {
    assert.equal(assertSafeTestDatabase({ testUrl: TEST, developmentUrl: DEV }).database, 'against_the_odds_test');
    assert.doesNotThrow(() => assertSafeTestDatabase({ testUrl: TEST }));
    assert.doesNotThrow(() => assertSafeTestDatabase({ testUrl: 'postgresql://u@127.0.0.1/app_test' }));
    assert.doesNotThrow(() => assertSafeTestDatabase({ testUrl: 'postgresql:///app_test?host=/tmp' }));
  });

  test('requires TEST_DATABASE_URL instead of falling back to DATABASE_URL', () => {
    rejects({ testUrl: undefined, developmentUrl: DEV }, /TEST_DATABASE_URL is required/);
    rejects({ testUrl: '', developmentUrl: DEV }, /TEST_DATABASE_URL is required/);
  });

  test('rejects remote hosts, including a remote ?host= override', () => {
    rejects({ testUrl: 'postgresql://u:p@ep-example.us-east-2.aws.neon.tech/app_test?sslmode=require' }, /on this machine/);
    rejects({ testUrl: 'postgresql://u@192.168.1.20:5432/app_test' }, /on this machine/);
    rejects({ testUrl: 'postgresql://u@localhost:5433/app_test?host=db.example.com' }, /on this machine/);
  });

  test('rejects database names that do not end in _test', () => {
    rejects({ testUrl: 'postgresql://u@localhost:5433/against_the_odds' }, /ending in "_test"/);
    rejects({ testUrl: 'postgresql://u@localhost:5433/test_against_the_odds' }, /ending in "_test"/);
    rejects({ testUrl: 'postgresql://u@localhost:5433/' }, /ending in "_test"/);
  });

  test('rejects connection strings without a host or with the wrong scheme', () => {
    rejects({ testUrl: 'postgresql:///app_test' }, /must name its host/);
    rejects({ testUrl: 'mysql://u@localhost/app_test' }, /postgres:\/\//);
    rejects({ testUrl: 'not a url' }, /not a valid/);
  });

  test('rejects a test database that is the development database', () => {
    rejects({ testUrl: TEST, developmentUrl: TEST }, /same database/);
    // localhost and 127.0.0.1 reach the same server, so this is still the same database.
    rejects({ testUrl: TEST, developmentUrl: 'postgresql://other@127.0.0.1:5433/against_the_odds_test' }, /same database/);
  });

  test('allows a database with the same name on a different local port', () => {
    assert.doesNotThrow(() =>
      assertSafeTestDatabase({ testUrl: TEST, developmentUrl: 'postgresql://dev@localhost:5432/against_the_odds_test' }),
    );
  });
});

describe('assertConnectedToTestDatabase', () => {
  const fakePool = (name) => ({ query: async () => ({ rows: [{ name }] }) });

  test('passes when connected to a _test database', async () => {
    assert.equal(await assertConnectedToTestDatabase(fakePool('against_the_odds_test')), 'against_the_odds_test');
  });

  test('refuses to continue when connected to any other database', async () => {
    await assert.rejects(assertConnectedToTestDatabase(fakePool('against_the_odds')), /Refusing to reset tables/);
  });
});

describe('loading the configuration in test mode', () => {
  const envModule = fileURLToPath(new URL('../src/config/env.js', import.meta.url));
  let emptyDir;

  // Runs env.js in a separate process from an empty folder, so no .env file is loaded.
  function loadConfig(extraEnv) {
    return spawnSync(process.execPath, ['--input-type=module', '-e', `await import(${JSON.stringify(envModule)})`], {
      cwd: emptyDir,
      env: { PATH: process.env.PATH, NODE_ENV: 'test', ...extraEnv },
      encoding: 'utf8',
    });
  }

  before(async () => {
    emptyDir = await mkdtemp(join(tmpdir(), 'ato-guard-'));
  });
  after(async () => {
    await rm(emptyDir, { recursive: true, force: true });
  });

  test('fails before connecting when TEST_DATABASE_URL is missing', () => {
    const result = loadConfig({ DATABASE_URL: DEV });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /TEST_DATABASE_URL is required/);
  });

  test('fails when TEST_DATABASE_URL points to a remote database', () => {
    const result = loadConfig({ TEST_DATABASE_URL: 'postgresql://u:p@ep-example.neon.tech/app_test' });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /on this machine/);
  });

  test('loads with a separate local _test database', () => {
    const result = loadConfig({ DATABASE_URL: DEV, TEST_DATABASE_URL: TEST });
    assert.equal(result.status, 0, result.stderr);
  });
});

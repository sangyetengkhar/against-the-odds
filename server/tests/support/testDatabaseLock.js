// Keeps the Express and Python database tests from using the shared test database at the same
// time. Both take the same PostgreSQL session-level advisory lock on a dedicated connection
// before any destructive setup, and hold it until teardown. PostgreSQL also releases the lock
// when the connection closes, so a crashed or killed test run cannot leave it held.
import pg from 'pg';
import { assertConnectedToTestDatabase } from '../../src/config/testDatabaseGuard.js';

// "ATO_TEST" in ASCII; must equal INTEGRATION_TEST_LOCK_KEY in backend/app/test_database_guard.py.
// It is larger than Number.MAX_SAFE_INTEGER, so it is a BigInt and is sent as a decimal string.
export const INTEGRATION_TEST_LOCK_KEY = 0x41544f5f54455354n;
const LOCK_KEY_PARAM = INTEGRATION_TEST_LOCK_KEY.toString();

/**
 * Opens a dedicated connection, confirms it reached a test database, and takes the lock.
 * Throws (after closing the connection) if another test run already holds it.
 * Call only after the configuration safeguards in env.js have passed.
 */
export async function acquireTestDatabaseLock(connectionString, { Client = pg.Client } = {}) {
  const client = new Client({ connectionString });
  let released = false;
  // If this connection drops, PostgreSQL has released the lock and another test run could start
  // resetting the database. node:test would report the error and keep running the remaining
  // tests, so stop the whole process instead.
  client.on('error', (error) => {
    if (released) return;
    console.error(`Lost the test database lock connection (${error.message}). Stopping the test run.`);
    process.exit(1);
  });
  try {
    await client.connect();
    await assertConnectedToTestDatabase(client);
    const { rows } = await client.query('SELECT pg_try_advisory_lock($1::bigint) AS locked', [LOCK_KEY_PARAM]);
    if (rows[0]?.locked !== true) {
      throw new Error(
        'Another test run (Express or Python) holds the test database lock. Wait for it to finish before running the database tests.',
      );
    }
  } catch (error) {
    released = true;
    await client.end().catch(() => {});
    throw error;
  }

  return {
    // Call after every other database connection of the test file has closed.
    async release() {
      if (released) return;
      released = true;
      try {
        await client.query('SELECT pg_advisory_unlock($1::bigint)', [LOCK_KEY_PARAM]);
      } finally {
        await client.end();
      }
    },
  };
}

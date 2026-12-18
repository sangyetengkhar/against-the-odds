// Runs scenario.json through the unchanged Express models and records the results in
// expected_express.json, which test_repository_parity.py compares with the Python
// repositories (without Node, so the comparison outlives Express). Times set by NOW() differ
// between runs, so only their format is kept.
//
//   node backend/tests/repository_parity/express_repositories.mjs           (re)records
//   node backend/tests/repository_parity/express_repositories.mjs --check   fails if it differs
//
// Run with NODE_ENV=test and server/ as the working directory (as the Python check does), so
// that env.js loads server/.env and uses TEST_DATABASE_URL; never while other database tests run.
// It follows the same safeguards as the Express database tests: the env.js guard, the
// current_database() check and the shared test database lock, taken before any DROP and
// released only after the pool has closed.
import { readFile } from 'node:fs/promises';
import { maskTime, maskTimes, writeOrCheck } from '../express_recording.mjs';
import { pool, query } from '../../../server/src/config/db.js';
import { config } from '../../../server/src/config/env.js';
import { assertConnectedToTestDatabase } from '../../../server/src/config/testDatabaseGuard.js';
import { acquireTestDatabaseLock } from '../../../server/tests/support/testDatabaseLock.js';
import * as matchModel from '../../../server/src/models/matchModel.js';
import * as predictionModel from '../../../server/src/models/predictionModel.js';
import * as userModel from '../../../server/src/models/userModel.js';

async function health() {
  try {
    await query('SELECT 1');
    return true;
  } catch {
    return false;
  }
}

const OPERATIONS = { ...userModel, ...matchModel, ...predictionModel, health };
const NOW_KEYS = new Set(['createdAt', 'updatedAt']);
const NOW_PLACEHOLDER = '<set by NOW()>';

async function run(steps) {
  const results = [];
  for (const { op, args } of steps) {
    try {
      results.push({ op, result: await OPERATIONS[op](...args) });
    } catch (error) {
      if (!error.code) throw error; // only PostgreSQL errors are expected results
      results.push({ op, error: error.code });
    }
  }
  return results;
}

if (!config.isTest) throw new Error('Run with NODE_ENV=test');
const scenario = JSON.parse(await readFile(new URL('./scenario.json', import.meta.url), 'utf8'));
const schema = await readFile(new URL('../../../database/schema.sql', import.meta.url), 'utf8');

let lock;
try {
  await assertConnectedToTestDatabase(pool);
  lock = await acquireTestDatabaseLock(config.databaseUrl);
  await pool.query('DROP TABLE IF EXISTS predictions, matches, users CASCADE');
  await pool.query(schema);
  const results = JSON.parse(JSON.stringify(await run(scenario.steps))); // Dates as res.json writes them
  const steps = results.map((step) => {
    const masked = maskTimes(step, NOW_KEYS, NOW_PLACEHOLDER);
    return step.op === 'getLastSyncedAt' && step.result !== null
      ? { ...masked, result: maskTime(step.result, 'getLastSyncedAt', NOW_PLACEHOLDER) }
      : masked;
  });
  await writeOrCheck(new URL('./expected_express.json', import.meta.url), {
    description: 'Recorded by express_repositories.mjs from the unchanged Express models. Never edit by hand.',
    steps,
  });
} finally {
  try {
    await pool.end();
  } finally {
    await lock?.release();
  }
}

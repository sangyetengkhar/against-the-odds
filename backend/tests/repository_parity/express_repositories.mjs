// Runs scenario.json through the unchanged Express models and prints the results as JSON.
//
// Started by backend/tests/test_repository_parity.py, with server/ as the working directory
// so that env.js loads server/.env, and NODE_ENV=test so that it uses TEST_DATABASE_URL.
// It follows the same safeguards as the Express database tests: the env.js guard, the
// current_database() check and the shared test database lock, taken before any DROP and
// released only after the pool has closed. Nothing else is printed to stdout.
import { readFile } from 'node:fs/promises';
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
  const results = await run(scenario.steps);
  process.stdout.write(JSON.stringify(results));
} finally {
  try {
    await pool.end();
  } finally {
    await lock?.release();
  }
}

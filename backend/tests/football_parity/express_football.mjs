// Runs scenario.json through the unchanged Express football service and records the results in
// expected_express.json, which test_football_parity.py compares with the Python service
// (without Node, so the comparison outlives Express). Clock times differ between runs, so only
// their format is kept.
//
//   node backend/tests/football_parity/express_football.mjs           (re)records
//   node backend/tests/football_parity/express_football.mjs --check   fails if it differs
//
// Run with NODE_ENV=test and server/ as the working directory (as the Python check does), so
// that env.js loads server/.env and uses TEST_DATABASE_URL; never while other database tests
// run. It follows
// the same safeguards as the Express database tests: the env.js guard, the current_database()
// check and the shared test database lock, taken before any DROP and released only after the
// pool has closed. fetch is replaced before any request: replies come from the scenario, and
// nothing reaches the network. The configuration is changed in memory only, with a synthetic
// token, as the Express tests do.
import { readFile } from 'node:fs/promises';
import { maskTimes, writeOrCheck } from '../express_recording.mjs';
import { pool } from '../../../server/src/config/db.js';
import { config } from '../../../server/src/config/env.js';
import { assertConnectedToTestDatabase } from '../../../server/src/config/testDatabaseGuard.js';
import { acquireTestDatabaseLock } from '../../../server/tests/support/testDatabaseLock.js';
import * as footballService from '../../../server/src/services/footballService.js';

const BASE_URL = 'https://football-data.invalid/v4';
const TOKEN = 'synthetic-token-not-real';

let replies = [];
let requests = [];
let token = TOKEN;
let unexpected = 0;

globalThis.fetch = async (url, options = {}) => {
  requests.push({ url: String(url), token: options.headers?.['X-Auth-Token'] === token });
  const reply = replies.shift();
  if (!reply) {
    unexpected += 1;
    throw new TypeError('fetch failed');
  }
  if (reply.network) throw new TypeError('fetch failed');
  const body = reply.raw !== undefined ? reply.raw : JSON.stringify(reply.body ?? null);
  return new Response(body, {
    status: reply.status ?? 200,
    headers: { 'Content-Type': 'application/json', ...(reply.headers ?? {}) },
  });
};

function configure({ provider = 'football-data', token: newToken = TOKEN, requestsPerMinute = 1000 }) {
  Object.assign(config.football, { provider, season: 2026, cacheTtlMinutes: 60 });
  Object.assign(config.football.footballData, {
    token: newToken,
    baseUrl: BASE_URL,
    competition: 'PL',
    competitionId: 2021,
    requestsPerMinute,
  });
  token = newToken;
  replies = [];
  requests = [];
  footballService._resetStateForTests();
}

const project = (match, keys) => Object.fromEntries(keys.map((key) => [key, match[key]]));

async function outcome(work) {
  try {
    return { result: await work() };
  } catch (error) {
    if (error.statusCode === undefined) throw error; // only AppErrors are expected results
    return { error: { status: error.statusCode, message: error.message } };
  }
}

async function run(steps) {
  const results = [];
  let season = [];
  for (const step of steps) {
    switch (step.op) {
      case 'configure':
        configure(step.settings);
        results.push({ op: step.op });
        break;
      case 'reply':
        replies.push(...step.replies);
        results.push({ op: step.op });
        break;
      case 'makeStale':
        await pool.query("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'");
        results.push({ op: step.op });
        break;
      case 'deleteMatches':
        await pool.query('DELETE FROM matches');
        results.push({ op: step.op });
        break;
      case 'requests':
        results.push({ op: step.op, result: requests });
        requests = [];
        break;
      case 'getSeasonMatches': {
        const result = await outcome(() => footballService.getSeasonMatches());
        if (result.result) {
          season = result.result.matches;
          if (step.project) result.result.matches = result.result.matches.map((m) => project(m, step.project));
        }
        results.push({ op: step.op, ...result });
        break;
      }
      case 'getHeadToHead': {
        const target = { ...season.find((m) => m.externalMatchId === step.target), ...step.override };
        results.push({ op: step.op, ...(await outcome(() => footballService.getHeadToHead(target, season))) });
        break;
      }
      case 'getProviderInfo':
        results.push({ op: step.op, result: footballService.getProviderInfo() });
        break;
      case 'getProviderStatus':
        results.push({ op: step.op, result: footballService.getProviderStatus() });
        break;
      default:
        throw new Error(`Unknown step ${step.op}`);
    }
  }
  if (unexpected) throw new Error(`${unexpected} unexpected provider requests`);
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
  await writeOrCheck(new URL('./expected_express.json', import.meta.url), {
    description: 'Recorded by express_football.mjs from the unchanged Express football service. Never edit by hand.',
    steps: maskTimes(results, new Set(['lastSyncedAt', 'createdAt', 'updatedAt']), '<set by the clock>'),
  });
} finally {
  try {
    await pool.end();
  } finally {
    await lock?.release();
  }
}

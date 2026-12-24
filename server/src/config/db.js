// A single shared PostgreSQL connection pool.
// All queries in the app go through `query()` and use $1, $2... placeholders,
// which keeps every query parameterized and safe from SQL injection.
import pg from 'pg';
import { config } from './env.js';

const { Pool, types } = pg;

// Return BIGINT/COUNT(*) results as JS numbers instead of strings.
types.setTypeParser(20, (value) => Number(value));

const needsSsl = /sslmode=require|neon\.tech/.test(config.databaseUrl);

export const pool = new Pool({
  connectionString: config.databaseUrl,
  ssl: needsSsl ? { rejectUnauthorized: true } : undefined,
  max: 10,
  idleTimeoutMillis: 30_000,
});

pool.on('error', (error) => {
  // An idle client lost its connection (e.g. Neon scaled to zero). Log and let the pool recover.
  console.error('[db] Unexpected idle client error:', error.message);
});

export function query(text, params) {
  return pool.query(text, params);
}

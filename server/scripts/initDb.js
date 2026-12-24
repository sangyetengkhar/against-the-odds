// Creates the database tables by running database/schema.sql.
// Usage (from server/):  npm run db:init
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { pool } from '../src/config/db.js';

const schemaPath = fileURLToPath(new URL('../../database/schema.sql', import.meta.url));

try {
  const sql = await readFile(schemaPath, 'utf8');
  await pool.query(sql);
  console.log('Database schema is ready.');
} catch (error) {
  console.error('Failed to initialise the database:', error.message);
  process.exitCode = 1;
} finally {
  await pool.end();
}

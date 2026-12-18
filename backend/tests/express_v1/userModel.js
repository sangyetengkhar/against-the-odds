// Database access for the `users` table.
import { query } from '../config/db.js';

// Columns that are safe to send to the client (never password_hash).
const PUBLIC_COLUMNS = 'id, name, email, created_at AS "createdAt"';

export async function createUser({ name, email, passwordHash }) {
  const { rows } = await query(
    `INSERT INTO users (name, email, password_hash)
     VALUES ($1, $2, $3)
     RETURNING ${PUBLIC_COLUMNS}`,
    [name, email, passwordHash],
  );
  return rows[0];
}

// Used only by login: includes the hash so it can be compared with bcrypt.
export async function findUserWithHashByEmail(email) {
  const { rows } = await query(
    `SELECT ${PUBLIC_COLUMNS}, password_hash AS "passwordHash"
     FROM users WHERE LOWER(email) = LOWER($1)`,
    [email],
  );
  return rows[0] || null;
}

export async function findUserById(id) {
  const { rows } = await query(`SELECT ${PUBLIC_COLUMNS} FROM users WHERE id = $1`, [id]);
  return rows[0] || null;
}

export async function emailExists(email) {
  const { rows } = await query('SELECT 1 FROM users WHERE LOWER(email) = LOWER($1)', [email]);
  return rows.length > 0;
}

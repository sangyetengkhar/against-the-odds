// Checks password hashes and tokens made by the Python backend with Express's own libraries.
//
//   node backend/tests/auth_compat/check_python_values.mjs <input.json>
//
// Input: { secret, nowSeconds, passwords: [{ password, hash }], tokens: [token] } (synthetic).
// Prints { passwords: [bcrypt.compareSync], tokens: [{ accepted, sub }] } as JSON.
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../../../server/package.json', import.meta.url));
const bcrypt = require('bcryptjs');
const jwt = require('jsonwebtoken');

const input = JSON.parse(await readFile(process.argv[2], 'utf8'));
const tokens = input.tokens.map((token) => {
  try {
    // As server/src/middleware/auth.js verifies, at the given time.
    const payload = jwt.verify(token, input.secret, { clockTimestamp: input.nowSeconds });
    return { accepted: true, sub: payload.sub };
  } catch (error) {
    return { accepted: false, error: error.name };
  }
});
const passwords = input.passwords.map(({ password, hash }) => bcrypt.compareSync(password, hash));
console.log(JSON.stringify({ passwords, tokens }));

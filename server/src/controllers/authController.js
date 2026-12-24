// Handles registration, login, logout and "who am I" requests.
import bcrypt from 'bcryptjs';
import * as userModel from '../models/userModel.js';
import { signToken } from '../middleware/auth.js';
import { conflict, notFound, unauthorized } from '../utils/AppError.js';

const BCRYPT_ROUNDS = 12;
// A pre-computed hash used when the email doesn't exist, so login takes the same
// time either way and attackers can't discover which emails are registered.
const DUMMY_HASH = bcrypt.hashSync('not-a-real-password', BCRYPT_ROUNDS);

// POST /api/auth/register
export async function register(req, res) {
  const { name, email, password } = req.body;

  if (await userModel.emailExists(email)) {
    throw conflict('An account with this email already exists');
  }

  const passwordHash = await bcrypt.hash(password, BCRYPT_ROUNDS);
  const user = await userModel.createUser({ name, email, passwordHash });

  res.status(201).json({ data: { user, token: signToken(user) } });
}

// POST /api/auth/login
export async function login(req, res) {
  const { email, password } = req.body;
  const found = await userModel.findUserWithHashByEmail(email);
  const passwordMatches = await bcrypt.compare(password, found?.passwordHash || DUMMY_HASH);

  if (!found || !passwordMatches) {
    // Same message for both cases on purpose.
    throw unauthorized('Incorrect email or password');
  }

  const { passwordHash: _omit, ...user } = found;
  res.status(200).json({ data: { user, token: signToken(user) } });
}

// POST /api/auth/logout
// JWTs are stateless: the client deletes its stored token. This endpoint confirms
// the token was valid and gives the frontend a single, RESTful place to call.
export async function logout(_req, res) {
  res.status(204).end();
}

// GET /api/auth/me
export async function me(req, res) {
  const user = await userModel.findUserById(req.user.id);
  if (!user) throw notFound('This account no longer exists');
  res.status(200).json({ data: { user } });
}

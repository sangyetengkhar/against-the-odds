// Small, dependency-free validators. Each one checks req.body / req.params,
// normalises the values, and either calls next() or responds with 400 and a
// per-field list of problems the frontend can show next to each input.
import { badRequest } from '../utils/AppError.js';

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const OUTCOMES = ['HOME', 'DRAW', 'AWAY'];

function fail(next, errors) {
  return next(badRequest('Please fix the highlighted fields', errors));
}

function isWholeNumberInRange(value, min, max) {
  return Number.isInteger(value) && value >= min && value <= max;
}

export function validateRegister(req, _res, next) {
  const errors = {};
  const name = typeof req.body?.name === 'string' ? req.body.name.trim() : '';
  const email = typeof req.body?.email === 'string' ? req.body.email.trim().toLowerCase() : '';
  const password = typeof req.body?.password === 'string' ? req.body.password : '';

  if (name.length < 2 || name.length > 60) errors.name = 'Name must be between 2 and 60 characters';
  if (!EMAIL_PATTERN.test(email) || email.length > 255) errors.email = 'Enter a valid email address';
  if (password.length < 8 || password.length > 72) {
    // bcrypt only uses the first 72 bytes, so cap the length explicitly.
    errors.password = 'Password must be between 8 and 72 characters';
  } else if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) {
    errors.password = 'Password must contain at least one letter and one number';
  }

  if (Object.keys(errors).length) return fail(next, errors);
  req.body = { name, email, password };
  return next();
}

export function validateLogin(req, _res, next) {
  const errors = {};
  const email = typeof req.body?.email === 'string' ? req.body.email.trim().toLowerCase() : '';
  const password = typeof req.body?.password === 'string' ? req.body.password : '';

  if (!email) errors.email = 'Email is required';
  if (!password) errors.password = 'Password is required';

  if (Object.keys(errors).length) return fail(next, errors);
  req.body = { email, password };
  return next();
}

// Shared by create (POST) and update (PUT). On create a matchId is required.
function buildPredictionValidator({ requireMatchId }) {
  return (req, _res, next) => {
    const errors = {};
    const body = req.body || {};
    const result = {};

    if (requireMatchId) {
      const matchId = Number(body.matchId);
      if (!isWholeNumberInRange(matchId, 1, 2_147_483_647)) errors.matchId = 'A valid match is required';
      result.matchId = matchId;
    }

    const outcome = typeof body.predictedOutcome === 'string' ? body.predictedOutcome.toUpperCase() : '';
    if (!OUTCOMES.includes(outcome)) errors.predictedOutcome = 'Choose home win, draw or away win';
    result.predictedOutcome = outcome;

    // Scores are optional, but if one is supplied both must be.
    const homeGiven = body.predictedHomeScore !== undefined && body.predictedHomeScore !== null && body.predictedHomeScore !== '';
    const awayGiven = body.predictedAwayScore !== undefined && body.predictedAwayScore !== null && body.predictedAwayScore !== '';

    if (homeGiven || awayGiven) {
      const home = Number(body.predictedHomeScore);
      const away = Number(body.predictedAwayScore);

      if (!homeGiven || !awayGiven) {
        errors.predictedScore = 'Enter both scores or leave both empty';
      } else if (!isWholeNumberInRange(home, 0, 20) || !isWholeNumberInRange(away, 0, 20)) {
        errors.predictedScore = 'Scores must be whole numbers between 0 and 20';
      } else if (
        (outcome === 'HOME' && home <= away) ||
        (outcome === 'DRAW' && home !== away) ||
        (outcome === 'AWAY' && home >= away)
      ) {
        errors.predictedScore = 'The score does not match the outcome you picked';
      }
      result.predictedHomeScore = home;
      result.predictedAwayScore = away;
    } else {
      result.predictedHomeScore = null;
      result.predictedAwayScore = null;
    }

    if (Object.keys(errors).length) return fail(next, errors);
    req.body = result;
    return next();
  };
}

export const validateCreatePrediction = buildPredictionValidator({ requireMatchId: true });
export const validateUpdatePrediction = buildPredictionValidator({ requireMatchId: false });

// Ensures :id route params are positive integers before they reach SQL.
export function validateIdParam(req, _res, next) {
  const id = Number(req.params.id);
  if (!isWholeNumberInRange(id, 1, 2_147_483_647)) {
    return next(badRequest('The id in the URL must be a positive whole number'));
  }
  req.params.id = id;
  return next();
}

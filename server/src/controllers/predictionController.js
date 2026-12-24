// CRUD for the logged-in user's own match predictions.
import * as predictionModel from '../models/predictionModel.js';
import * as matchModel from '../models/matchModel.js';
import { config } from '../config/env.js';
import { badRequest, conflict, forbidden, notFound } from '../utils/AppError.js';

// A match is "locked" once it has kicked off (or its status shows it is no longer scheduled).
function isLocked(match) {
  if (!config.lockStartedMatches) return false;
  const notStarted = ['NS', 'TBD', 'PST'].includes(match.status);
  return !notStarted || new Date(match.kickoffAt).getTime() <= Date.now();
}

// Loads a prediction and checks it belongs to the current user (404 if missing, 403 if not theirs).
async function loadOwnedPrediction(id, userId) {
  const prediction = await predictionModel.findPredictionById(id);
  if (!prediction) throw notFound('Prediction not found');
  if (prediction.userId !== userId) throw forbidden('You can only manage your own predictions');
  return prediction;
}

// GET /api/predictions            -> all of my predictions
// GET /api/predictions?matchId=12 -> my prediction for one match (array with 0 or 1 items)
export async function listPredictions(req, res) {
  if (req.query.matchId !== undefined) {
    const matchId = Number(req.query.matchId);
    if (!Number.isInteger(matchId) || matchId < 1) throw badRequest('matchId must be a positive whole number');
    const prediction = await predictionModel.findPredictionForUserAndMatch(req.user.id, matchId);
    return res.status(200).json({ data: prediction ? [prediction] : [] });
  }
  const predictions = await predictionModel.findPredictionsByUser(req.user.id);
  return res.status(200).json({ data: predictions });
}

// POST /api/predictions
export async function createPrediction(req, res) {
  const match = await matchModel.findMatchById(req.body.matchId);
  if (!match) throw notFound('Match not found');
  if (isLocked(match)) throw conflict('Predictions are locked once a match has kicked off');

  const existing = await predictionModel.findPredictionForUserAndMatch(req.user.id, match.id);
  if (existing) throw conflict('You already have a prediction for this match. Edit it instead');

  const id = await predictionModel.createPrediction({ userId: req.user.id, ...req.body });
  const created = await predictionModel.findPredictionWithMatch(id, req.user.id);
  res.status(201).location(`/api/predictions/${id}`).json({ data: created });
}

// PUT /api/predictions/:id
export async function updatePrediction(req, res) {
  const owned = await loadOwnedPrediction(req.params.id, req.user.id);
  const match = await matchModel.findMatchById(owned.matchId);
  if (isLocked(match)) throw conflict('Predictions are locked once a match has kicked off');

  await predictionModel.updatePrediction(owned.id, req.user.id, req.body);
  const updated = await predictionModel.findPredictionWithMatch(owned.id, req.user.id);
  res.status(200).json({ data: updated });
}

// DELETE /api/predictions/:id
export async function deletePrediction(req, res) {
  const owned = await loadOwnedPrediction(req.params.id, req.user.id);
  await predictionModel.deletePrediction(owned.id, req.user.id);
  res.status(204).end();
}

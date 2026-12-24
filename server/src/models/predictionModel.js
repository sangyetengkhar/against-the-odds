// Database access for the `predictions` table.
// Every query that reads or changes a prediction also filters by user_id, so a
// user can never see or modify another user's predictions.
import { query } from '../config/db.js';

// A prediction joined with the match it belongs to, shaped for the frontend.
const PREDICTION_WITH_MATCH = `
  SELECT
    p.id,
    p.predicted_outcome    AS "predictedOutcome",
    p.predicted_home_score AS "predictedHomeScore",
    p.predicted_away_score AS "predictedAwayScore",
    p.created_at           AS "createdAt",
    p.updated_at           AS "updatedAt",
    json_build_object(
      'id', m.id,
      'externalMatchId', m.external_match_id,
      'competition', m.competition,
      'competitionLogo', m.competition_logo,
      'round', m.round,
      'homeTeam', m.home_team,
      'homeTeamLogo', m.home_team_logo,
      'awayTeam', m.away_team,
      'awayTeamLogo', m.away_team_logo,
      'kickoffAt', m.kickoff_at,
      'status', m.status,
      'homeScore', m.home_score,
      'awayScore', m.away_score
    ) AS match
  FROM predictions p
  JOIN matches m ON m.id = p.match_id`;

export async function findPredictionsByUser(userId) {
  const { rows } = await query(
    `${PREDICTION_WITH_MATCH} WHERE p.user_id = $1 ORDER BY m.kickoff_at DESC, p.id DESC`,
    [userId],
  );
  return rows;
}

export async function findPredictionForUserAndMatch(userId, matchId) {
  const { rows } = await query(`${PREDICTION_WITH_MATCH} WHERE p.user_id = $1 AND p.match_id = $2`, [userId, matchId]);
  return rows[0] || null;
}

// Returns the raw row (including user_id) so the controller can check ownership.
export async function findPredictionById(id) {
  const { rows } = await query(
    'SELECT id, user_id AS "userId", match_id AS "matchId" FROM predictions WHERE id = $1',
    [id],
  );
  return rows[0] || null;
}

export async function findPredictionWithMatch(id, userId) {
  const { rows } = await query(`${PREDICTION_WITH_MATCH} WHERE p.id = $1 AND p.user_id = $2`, [id, userId]);
  return rows[0] || null;
}

export async function createPrediction({ userId, matchId, predictedOutcome, predictedHomeScore, predictedAwayScore }) {
  const { rows } = await query(
    `INSERT INTO predictions (user_id, match_id, predicted_outcome, predicted_home_score, predicted_away_score)
     VALUES ($1, $2, $3, $4, $5)
     RETURNING id`,
    [userId, matchId, predictedOutcome, predictedHomeScore, predictedAwayScore],
  );
  return rows[0].id;
}

export async function updatePrediction(id, userId, { predictedOutcome, predictedHomeScore, predictedAwayScore }) {
  const { rowCount } = await query(
    `UPDATE predictions
     SET predicted_outcome = $1, predicted_home_score = $2, predicted_away_score = $3, updated_at = NOW()
     WHERE id = $4 AND user_id = $5`,
    [predictedOutcome, predictedHomeScore, predictedAwayScore, id, userId],
  );
  return rowCount > 0;
}

export async function deletePrediction(id, userId) {
  const { rowCount } = await query('DELETE FROM predictions WHERE id = $1 AND user_id = $2', [id, userId]);
  return rowCount > 0;
}

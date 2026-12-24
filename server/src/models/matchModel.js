// Database access for the `matches` table (our local copy of the football data provider's fixtures).
// Every match belongs to one provider; lookups by season are always scoped to provider + league + season.
import { pool, query } from '../config/db.js';

// Maps snake_case columns to the camelCase shape the API returns.
const MATCH_COLUMNS = `
  id,
  provider,
  external_match_id AS "externalMatchId",
  league_id         AS "leagueId",
  season,
  competition,
  competition_logo  AS "competitionLogo",
  round,
  venue,
  home_team_id      AS "homeTeamId",
  home_team         AS "homeTeam",
  home_team_logo    AS "homeTeamLogo",
  away_team_id      AS "awayTeamId",
  away_team         AS "awayTeam",
  away_team_logo    AS "awayTeamLogo",
  kickoff_at        AS "kickoffAt",
  status,
  home_score        AS "homeScore",
  away_score        AS "awayScore",
  updated_at        AS "updatedAt"`;

/**
 * Inserts new fixtures and updates existing ones (matched on provider + external_match_id)
 * inside a single transaction, so a failed sync never leaves half-written data.
 */
export async function upsertMatches(matches) {
  if (matches.length === 0) return 0;
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    for (const m of matches) {
      await client.query(
        `INSERT INTO matches (
           provider, external_match_id, league_id, season, competition, competition_logo, round, venue,
           home_team_id, home_team, home_team_logo, away_team_id, away_team, away_team_logo,
           kickoff_at, status, home_score, away_score, updated_at)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,NOW())
         ON CONFLICT (provider, external_match_id) DO UPDATE SET
           competition = EXCLUDED.competition, competition_logo = EXCLUDED.competition_logo,
           round = EXCLUDED.round, venue = EXCLUDED.venue,
           home_team = EXCLUDED.home_team, home_team_logo = EXCLUDED.home_team_logo,
           away_team = EXCLUDED.away_team, away_team_logo = EXCLUDED.away_team_logo,
           kickoff_at = EXCLUDED.kickoff_at, status = EXCLUDED.status,
           home_score = EXCLUDED.home_score, away_score = EXCLUDED.away_score,
           updated_at = NOW()`,
        [
          m.provider, m.externalMatchId, m.leagueId, m.season, m.competition, m.competitionLogo, m.round, m.venue,
          m.homeTeamId, m.homeTeam, m.homeTeamLogo, m.awayTeamId, m.awayTeam, m.awayTeamLogo,
          m.kickoffAt, m.status, m.homeScore, m.awayScore,
        ],
      );
    }
    await client.query('COMMIT');
    return matches.length;
  } catch (error) {
    await client.query('ROLLBACK');
    throw error;
  } finally {
    client.release();
  }
}

export async function findMatchesBySeason(provider, leagueId, season) {
  const { rows } = await query(
    `SELECT ${MATCH_COLUMNS} FROM matches
     WHERE provider = $1 AND league_id = $2 AND season = $3
     ORDER BY kickoff_at ASC, id ASC`,
    [provider, leagueId, season],
  );
  return rows;
}

export async function findMatchById(id) {
  const { rows } = await query(`SELECT ${MATCH_COLUMNS} FROM matches WHERE id = $1`, [id]);
  return rows[0] || null;
}

// When did we last successfully sync this provider/league/season? Used to decide whether to call the API again.
export async function getLastSyncedAt(provider, leagueId, season) {
  const { rows } = await query(
    'SELECT MAX(updated_at) AS "lastSyncedAt" FROM matches WHERE provider = $1 AND league_id = $2 AND season = $3',
    [provider, leagueId, season],
  );
  return rows[0]?.lastSyncedAt || null;
}

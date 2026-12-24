// Handles football fixture and match-analysis requests.
import * as footballService from '../services/footballService.js';
import { predictMatch } from '../services/predictionEngine.js';
import * as matchModel from '../models/matchModel.js';
import { notFound } from '../utils/AppError.js';

const UPCOMING_STATUSES = new Set(['TBD', 'NS', 'PST']);
const FINISHED_STATUSES = new Set(['FT', 'AET', 'PEN', 'AWD', 'WO', 'CANC', 'ABD']);

// GET /api/matches?status=upcoming|live|finished|all&team=<text>&round=<text>
export async function listMatches(req, res) {
  const { matches, meta } = await footballService.getSeasonMatches();
  const status = String(req.query.status || 'all').toLowerCase();
  const team = String(req.query.team || '').trim().toLowerCase();
  const round = String(req.query.round || '').trim();

  const filtered = matches.filter((m) => {
    if (status === 'upcoming' && !UPCOMING_STATUSES.has(m.status)) return false;
    if (status === 'finished' && !FINISHED_STATUSES.has(m.status)) return false;
    if (status === 'live' && (UPCOMING_STATUSES.has(m.status) || FINISHED_STATUSES.has(m.status))) return false;
    if (team && !`${m.homeTeam} ${m.awayTeam}`.toLowerCase().includes(team)) return false;
    if (round && m.round !== round) return false;
    return true;
  });

  // Most useful order: upcoming soonest first, results most recent first.
  if (status === 'finished') filtered.reverse();

  const rounds = [...new Set(matches.map((m) => m.round).filter(Boolean))];
  const teams = [...new Set(matches.flatMap((m) => [m.homeTeam, m.awayTeam]))].sort();

  res.status(200).json({ data: filtered, meta: { ...meta, total: filtered.length, rounds, teams } });
}

async function loadMatchOr404(id) {
  const match = await matchModel.findMatchById(id);
  if (!match) throw notFound('Match not found');
  return match;
}

// GET /api/matches/:id
export async function getMatch(req, res) {
  // Refresh the season first so the score/status shown is as current as our cache allows.
  const { meta } = await footballService.getSeasonMatches();
  const match = await loadMatchOr404(req.params.id);
  res.status(200).json({ data: match, meta });
}

// GET /api/matches/:id/analysis
export async function getMatchAnalysis(req, res) {
  const { matches: activeSeason, meta } = await footballService.getSeasonMatches();
  const match = await loadMatchOr404(req.params.id);

  // Team statistics only ever use matches from the same provider, competition and season.
  const active = footballService.activeScope();
  const seasonMatches =
    match.provider === active.provider && match.leagueId === active.leagueId && match.season === active.season
      ? activeSeason
      : await matchModel.findMatchesBySeason(match.provider, match.leagueId, match.season);

  const h2h = await footballService.getHeadToHead(match, seasonMatches);
  const analysis = predictMatch(match, seasonMatches, h2h.matches);

  res.status(200).json({
    data: { match, analysis },
    meta: { ...meta, headToHeadSource: h2h.source },
  });
}

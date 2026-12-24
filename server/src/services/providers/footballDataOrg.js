/**
 * Provider adapter for football-data.org (API v4) — the default data source.
 *
 * Endpoints used (both available on the free plan):
 *   GET /competitions/{code}/matches?season=YYYY   every match of the season (1 request)
 *   GET /matches/{id}/head2head?limit=N            previous meetings of the two teams
 *
 * Authentication is the `X-Auth-Token` header. The token never leaves the server.
 * Errors are reported with real HTTP status codes and a `{ message, errorCode }` body.
 */
import { config } from '../../config/env.js';
import { AppError } from '../../utils/AppError.js';
import { createRateLimiter } from './rateLimiter.js';
import { numericHeader, readJson, throttledGet } from './http.js';

export const PROVIDER_ID = 'football-data';
const NAME = 'football-data.org';
const H2H_LIMIT = 20;
const H2H_RESERVE = 2; // keep 2 requests per minute free for the season sync

const settings = () => config.football.footballData;
let limiter = createRateLimiter({ limit: settings().requestsPerMinute });

// football-data.org status -> the status codes used everywhere else in the app (API-Football style).
export const STATUS_MAP = {
  SCHEDULED: 'TBD', // date known, exact time not confirmed yet
  TIMED: 'NS', // exact kickoff time confirmed
  IN_PLAY: 'LIVE',
  PAUSED: 'HT',
  EXTRA_TIME: 'ET',
  PENALTY_SHOOTOUT: 'P',
  FINISHED: 'FT',
  SUSPENDED: 'SUSP',
  POSTPONED: 'PST',
  CANCELLED: 'CANC',
  AWARDED: 'AWD',
};

export function mapStatus(status, duration) {
  const mapped = STATUS_MAP[status] || 'TBD';
  if (mapped === 'FT' && duration === 'EXTRA_TIME') return 'AET';
  if (mapped === 'FT' && duration === 'PENALTY_SHOOTOUT') return 'PEN';
  return mapped;
}

// "Arsenal FC" -> "Arsenal", "Hull City AFC" -> "Hull City". Prefixes such as "AFC Bournemouth" are kept.
export function displayTeamName(team) {
  const name = team?.name || team?.shortName || '';
  return name.replace(/\s+A?FC$/, '').trim();
}

const goals = (value) => (Number.isInteger(value) ? value : null);

// Goals at the end of play. For shoot-outs, fullTime includes the penalties, so use regular + extra time instead.
function finalScore(score = {}) {
  if (score.duration === 'PENALTY_SHOOTOUT' && score.regularTime) {
    const home = goals(score.regularTime.home);
    const away = goals(score.regularTime.away);
    if (home === null || away === null) return { home: null, away: null };
    return { home: home + (goals(score.extraTime?.home) ?? 0), away: away + (goals(score.extraTime?.away) ?? 0) };
  }
  return { home: goals(score.fullTime?.home), away: goals(score.fullTime?.away) };
}

/**
 * Converts one football-data.org match into the app's internal match shape.
 * Returns null when a team is not known yet (e.g. an undecided cup tie), because
 * a match without both team ids can't be stored or analysed.
 */
export function normaliseMatch(item, fallbackCompetition = {}) {
  if (!item?.homeTeam?.id || !item?.awayTeam?.id) return null;
  const competition = item.competition || fallbackCompetition;
  const score = finalScore(item.score);
  return {
    provider: PROVIDER_ID,
    externalMatchId: item.id,
    leagueId: competition.id,
    season: Number(String(item.season?.startDate || '').slice(0, 4)) || null,
    competition: competition.name,
    competitionLogo: competition.emblem || null,
    round: Number.isInteger(item.matchday) ? `Matchday ${item.matchday}` : null,
    venue: typeof item.venue === 'string' && item.venue.trim() ? item.venue.trim() : null, // not sent on the free plan
    homeTeamId: item.homeTeam.id,
    homeTeam: displayTeamName(item.homeTeam),
    homeTeamLogo: item.homeTeam.crest || null,
    awayTeamId: item.awayTeam.id,
    awayTeam: displayTeamName(item.awayTeam),
    awayTeamLogo: item.awayTeam.crest || null,
    kickoffAt: item.utcDate,
    status: mapStatus(item.status, item.score?.duration),
    homeScore: score.home,
    awayScore: score.away,
  };
}

/** One throttled request with football-data.org's error format turned into AppErrors. */
async function apiGet(path, params = {}, { reserve = 0 } = {}) {
  const url = new URL(`${settings().baseUrl.replace(/\/$/, '')}${path}`);
  Object.entries(params).forEach(([key, value]) => url.searchParams.set(key, String(value)));

  const response = await throttledGet(url, {
    headers: { 'X-Auth-Token': settings().token },
    limiter,
    providerName: NAME,
    reserve,
  });

  const resetSeconds = numericHeader(response, 'x-requestcounter-reset');
  limiter.updateFromProvider({ remaining: numericHeader(response, 'x-requests-available-minute'), resetSeconds });

  if (response.status === 429) {
    limiter.blockFor(resetSeconds && resetSeconds <= 120 ? resetSeconds : 60);
    const error = new AppError(429, `${NAME} rate limit reached. Please try again in a minute`);
    error.retryAfterSeconds = limiter.retryAfterSeconds();
    throw error;
  }

  const body = await readJson(response, NAME);
  if (!response.ok) {
    const detail = typeof body?.message === 'string' ? body.message : `HTTP ${response.status}`;
    if (response.status === 403) throw new AppError(503, `${NAME} refused access: ${detail}`);
    if (response.status === 400 || response.status === 401) throw new AppError(503, `${NAME} rejected the request: ${detail}`);
    if (response.status === 404) throw new AppError(503, `${NAME} could not find the requested data: ${detail}`);
    throw new AppError(503, `${NAME} returned HTTP ${response.status}`);
  }
  return body;
}

export const footballDataProvider = {
  id: PROVIDER_ID,
  name: NAME,
  url: 'https://www.football-data.org',
  attribution: 'Football data provided by the Football-Data.org API',

  isConfigured: () => Boolean(settings().token),
  missingConfigMessage: () => `${NAME} is not configured on the server (FOOTBALL_DATA_ORG_TOKEN is missing)`,

  /** Which league/season rows in our database belong to this provider's active competition. */
  activeCompetition: () => ({ leagueId: settings().competitionId, code: settings().competition, season: config.football.season }),

  /** Every match of the configured competition and season, normalised. */
  async fetchSeason() {
    const { competition, competitionId } = settings();
    const season = config.football.season;
    const body = await apiGet(`/competitions/${encodeURIComponent(competition)}/matches`, { season });

    if (body?.competition?.id !== competitionId) {
      throw new AppError(
        503,
        `${NAME} returned competition ${body?.competition?.id ?? 'unknown'} for code ${competition}; expected ${competitionId}. Check FOOTBALL_COMPETITION_ID`,
      );
    }
    const matches = (body.matches || []).map((item) => normaliseMatch(item, body.competition)).filter(Boolean);
    // Never store a different season under the configured one (e.g. if a filter were ignored).
    const wrongSeason = matches.find((m) => m.season !== season);
    if (wrongSeason) {
      throw new AppError(503, `${NAME} returned season ${wrongSeason.season} when ${season} was requested`);
    }
    return matches;
  },

  /**
   * Previous meetings of the two teams. Only the individual match records are used:
   * the response's `aggregates` totals are ignored because they were found to be unreliable.
   */
  async fetchHeadToHead(match) {
    const body = await apiGet(`/matches/${match.externalMatchId}/head2head`, { limit: H2H_LIMIT }, { reserve: H2H_RESERVE });
    return (body.matches || []).map((item) => normaliseMatch(item)).filter(Boolean);
  },

  quota: () => limiter.snapshot(),

  // Tests only: start with an empty request budget (and pick up a changed limit).
  _reset() {
    limiter = createRateLimiter({ limit: settings().requestsPerMinute });
  },
};

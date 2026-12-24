/**
 * Provider adapter for API-Football (v3) — optional alternative to football-data.org.
 * Select it with FOOTBALL_PROVIDER=api-football and FOOTBALL_API_KEY.
 *
 * Endpoints used:
 *   GET /fixtures?league=&season=   every fixture of the season (1 request)
 *   GET /fixtures/headtohead?h2h=   previous meetings of the two teams
 *
 * Note: API-Football's free plan only covers past seasons (2022–2024 when last checked).
 * It reports most problems (bad key, quota, plan limits) in an `errors` field with HTTP 200.
 */
import { config } from '../../config/env.js';
import { AppError } from '../../utils/AppError.js';
import { createRateLimiter } from './rateLimiter.js';
import { numericHeader, readJson, throttledGet } from './http.js';

export const PROVIDER_ID = 'api-football';
const NAME = 'API-Football';
const H2H_RESERVE = 2;

const settings = () => config.football.apiFootball;
let limiter = createRateLimiter({ limit: settings().requestsPerMinute });
let daily = { limit: null, remaining: null };

async function apiGet(path, params, { reserve = 0 } = {}) {
  const url = new URL(path, settings().baseUrl);
  Object.entries(params).forEach(([key, value]) => url.searchParams.set(key, String(value)));

  const response = await throttledGet(url, {
    headers: { 'x-apisports-key': settings().apiKey },
    limiter,
    providerName: NAME,
    reserve,
  });

  limiter.updateFromProvider({ remaining: numericHeader(response, 'x-ratelimit-remaining') });
  daily = {
    limit: numericHeader(response, 'x-ratelimit-requests-limit') ?? daily.limit,
    remaining: numericHeader(response, 'x-ratelimit-requests-remaining') ?? daily.remaining,
  };

  if (response.status === 429) {
    limiter.blockFor(60);
    throw new AppError(429, `${NAME} rate limit reached. Please try again shortly`);
  }
  if (!response.ok) throw new AppError(503, `${NAME} returned HTTP ${response.status}`);

  const body = await readJson(response, NAME);
  const errors = Array.isArray(body.errors) ? body.errors : Object.values(body.errors || {});
  if (errors.length > 0) {
    const message = errors.map(String).join(' ');
    const isRateLimit = /limit|too many/i.test(message);
    throw new AppError(isRateLimit ? 429 : 503, `${NAME}: ${message}`);
  }
  return body.response || [];
}

/** Converts one API-Football fixture into the app's internal match shape. */
export function normaliseFixture(item) {
  return {
    provider: PROVIDER_ID,
    externalMatchId: item.fixture.id,
    leagueId: item.league.id,
    season: item.league.season,
    competition: item.league.name,
    competitionLogo: item.league.logo || null,
    round: item.league.round || null,
    venue: item.fixture.venue?.name ? [item.fixture.venue.name, item.fixture.venue.city].filter(Boolean).join(', ') : null,
    homeTeamId: item.teams.home.id,
    homeTeam: item.teams.home.name,
    homeTeamLogo: item.teams.home.logo || null,
    awayTeamId: item.teams.away.id,
    awayTeam: item.teams.away.name,
    awayTeamLogo: item.teams.away.logo || null,
    kickoffAt: item.fixture.date,
    status: item.fixture.status?.short || 'TBD',
    homeScore: Number.isInteger(item.goals?.home) ? item.goals.home : null,
    awayScore: Number.isInteger(item.goals?.away) ? item.goals.away : null,
  };
}

export const apiFootballProvider = {
  id: PROVIDER_ID,
  name: NAME,
  url: 'https://www.api-football.com',
  attribution: 'Football data provided by API-Football',

  isConfigured: () => Boolean(settings().apiKey),
  missingConfigMessage: () => `${NAME} is not configured on the server (FOOTBALL_API_KEY is missing)`,

  activeCompetition: () => ({ leagueId: settings().leagueId, code: String(settings().leagueId), season: config.football.season }),

  async fetchSeason() {
    const { leagueId } = settings();
    const season = config.football.season;
    const fixtures = await apiGet('/fixtures', { league: leagueId, season });
    const matches = fixtures.map(normaliseFixture);
    const wrong = matches.find((m) => m.leagueId !== leagueId || m.season !== season);
    if (wrong) throw new AppError(503, `${NAME} returned league ${wrong.leagueId} season ${wrong.season}; expected ${leagueId} ${season}`);
    return matches;
  },

  async fetchHeadToHead(match) {
    const fixtures = await apiGet('/fixtures/headtohead', { h2h: `${match.homeTeamId}-${match.awayTeamId}` }, { reserve: H2H_RESERVE });
    return fixtures.map(normaliseFixture);
  },

  quota: () => ({ ...limiter.snapshot(), dailyLimit: daily.limit, dailyRemaining: daily.remaining }),

  _reset() {
    limiter = createRateLimiter({ limit: settings().requestsPerMinute });
    daily = { limit: null, remaining: null };
  },
};

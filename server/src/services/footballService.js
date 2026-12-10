/**
 * Football data service — the only module that talks to API-Football.
 *
 * Strategy (designed around the free plan's 100 requests/day limit):
 *  - ONE request (`/fixtures?league=&season=`) returns every fixture of the season,
 *    including results. From that single list we can compute form, goals scored,
 *    goals conceded and same-season head-to-head for every team.
 *  - Fixtures are upserted into PostgreSQL, which doubles as a persistent cache.
 *    We only call the API again when the stored copy is older than the TTL.
 *  - Head-to-head history (`/fixtures/headtohead`) is fetched per pairing on
 *    demand and cached in memory for 12 hours.
 *  - If the API fails (network, rate limit, plan restriction) we serve the last
 *    stored copy and flag it as stale. We never invent real match data.
 *
 * Every response carries `meta.source`: "live" (just fetched), "cache"
 * (served from our database) or "fixtures" (clearly labelled development data).
 */
import { config } from '../config/env.js';
import { AppError, serviceUnavailable } from '../utils/AppError.js';
import * as matchModel from '../models/matchModel.js';
import { generateDevelopmentSeason, DEV_LEAGUE } from './devFixtures.js';

const REQUEST_TIMEOUT_MS = 10_000;
const FAILURE_BACKOFF_MS = 5 * 60_000; // after a failure, wait 5 minutes before retrying the API
const H2H_TTL_MS = 12 * 60 * 60_000;

// Small in-memory state (resets when the server restarts; the database keeps the fixtures).
const state = {
  inFlightSync: null,
  lastFailureAt: 0,
  lastError: null,
  rateLimit: { dailyRemaining: null, dailyLimit: null, minuteRemaining: null },
  h2hCache: new Map(),
};

const usingFixtures = () => config.football.dataSource !== 'api';

export function activeLeague() {
  return usingFixtures()
    ? { leagueId: DEV_LEAGUE.id, season: config.football.season }
    : { leagueId: config.football.leagueId, season: config.football.season };
}

/** Low-level GET to API-Football with timeout, rate-limit tracking and error normalisation. */
async function apiGet(path, params) {
  const url = new URL(path, config.football.baseUrl);
  Object.entries(params).forEach(([key, value]) => url.searchParams.set(key, String(value)));

  let response;
  try {
    response = await fetch(url, {
      headers: { 'x-apisports-key': config.football.apiKey },
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (error) {
    const reason = error.name === 'TimeoutError' ? 'timed out' : 'could not be reached';
    throw new AppError(503, `The football data provider ${reason}`);
  }

  // Remember quota information so /api/health can report it.
  const header = (name) => (response.headers.get(name) === null ? null : Number(response.headers.get(name)));
  state.rateLimit = {
    dailyLimit: header('x-ratelimit-requests-limit') ?? state.rateLimit.dailyLimit,
    dailyRemaining: header('x-ratelimit-requests-remaining') ?? state.rateLimit.dailyRemaining,
    minuteRemaining: header('x-ratelimit-remaining') ?? state.rateLimit.minuteRemaining,
  };

  if (response.status === 429) {
    throw new AppError(429, 'The football data provider rate limit was reached. Please try again shortly');
  }
  if (!response.ok) {
    throw new AppError(503, `The football data provider returned HTTP ${response.status}`);
  }

  const body = await response.json();

  // API-Football reports problems (bad key, quota, plan limits) in an `errors` field with HTTP 200.
  const errors = Array.isArray(body.errors) ? body.errors : Object.values(body.errors || {});
  if (errors.length > 0) {
    const message = errors.map(String).join(' ');
    const isRateLimit = /limit|too many/i.test(message);
    throw new AppError(isRateLimit ? 429 : 503, `Football data provider: ${message}`);
  }

  return body.response || [];
}

/** Converts one API-Football fixture into our flat match shape. */
export function normaliseFixture(item) {
  return {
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

async function fetchSeasonFromSource() {
  if (usingFixtures()) return generateDevelopmentSeason(config.football.season);
  const { leagueId, season } = activeLeague();
  const fixtures = await apiGet('/fixtures', { league: leagueId, season });
  return fixtures.map(normaliseFixture);
}

/** Syncs the season into the database if the stored copy is stale. Concurrent callers share one request. */
async function syncIfStale() {
  const { leagueId, season } = activeLeague();
  const lastSyncedAt = await matchModel.getLastSyncedAt(leagueId, season);
  const ttlMs = config.football.cacheTtlMinutes * 60_000;
  const isFresh = lastSyncedAt && Date.now() - new Date(lastSyncedAt).getTime() < ttlMs;

  if (isFresh) return { synced: false, lastSyncedAt };

  // Recently failed? Don't hammer the provider; use whatever we have.
  if (!usingFixtures() && Date.now() - state.lastFailureAt < FAILURE_BACKOFF_MS) {
    return { synced: false, lastSyncedAt, error: state.lastError };
  }

  if (!state.inFlightSync) {
    state.inFlightSync = (async () => {
      try {
        const matches = await fetchSeasonFromSource();
        await matchModel.upsertMatches(matches);
        state.lastError = null;
        return { synced: true, lastSyncedAt: new Date().toISOString(), count: matches.length };
      } catch (error) {
        state.lastFailureAt = Date.now();
        state.lastError = error;
        console.warn('[football] Sync failed:', error.message);
        return { synced: false, lastSyncedAt, error };
      } finally {
        state.inFlightSync = null;
      }
    })();
  }
  return state.inFlightSync;
}

function buildMeta(syncResult) {
  const meta = {
    source: usingFixtures() ? 'fixtures' : syncResult.synced ? 'live' : 'cache',
    lastSyncedAt: syncResult.lastSyncedAt,
    season: config.football.season,
  };
  if (syncResult.error) {
    meta.stale = true;
    meta.warning = `Showing the last saved data. ${syncResult.error.message}`;
  }
  return meta;
}

/** Returns all fixtures for the active league/season plus metadata about where they came from. */
export async function getSeasonMatches() {
  const syncResult = await syncIfStale();
  const { leagueId, season } = activeLeague();
  const matches = await matchModel.findMatchesBySeason(leagueId, season);

  if (matches.length === 0) {
    if (syncResult.error) {
      const status = syncResult.error.statusCode === 429 ? 429 : 503;
      throw new AppError(status, `Football data is unavailable right now. ${syncResult.error.message}`);
    }
    throw serviceUnavailable(`No fixtures were found for season ${season}.`);
  }

  return { matches, meta: buildMeta(syncResult) };
}

/**
 * Head-to-head history between two teams. Returns { matches, source } or
 * { matches: null, source: 'unavailable' } — the engine copes without it.
 */
export async function getHeadToHead(match, seasonMatches) {
  if (usingFixtures()) {
    // Development mode: meetings within the generated season only.
    return { matches: seasonMatches, source: 'fixtures' };
  }

  const pairKey = [match.homeTeamId, match.awayTeamId].sort((a, b) => a - b).join('-');
  const cached = state.h2hCache.get(pairKey);
  if (cached && Date.now() - cached.fetchedAt < H2H_TTL_MS) {
    return { matches: cached.matches, source: 'cache' };
  }

  try {
    const fixtures = await apiGet('/fixtures/headtohead', { h2h: `${match.homeTeamId}-${match.awayTeamId}` });
    const matches = fixtures.map(normaliseFixture);
    state.h2hCache.set(pairKey, { matches, fetchedAt: Date.now() });
    return { matches, source: 'live' };
  } catch (error) {
    console.warn('[football] Head-to-head unavailable:', error.message);
    if (cached) return { matches: cached.matches, source: 'cache' };
    // Fall back to meetings we already have from this season, if any.
    const sameSeason = seasonMatches.filter(
      (m) =>
        (m.homeTeamId === match.homeTeamId && m.awayTeamId === match.awayTeamId) ||
        (m.homeTeamId === match.awayTeamId && m.awayTeamId === match.homeTeamId),
    );
    return sameSeason.length ? { matches: sameSeason, source: 'season' } : { matches: null, source: 'unavailable' };
  }
}

/** Snapshot for the health endpoint. */
export function getProviderStatus() {
  return {
    dataSource: usingFixtures() ? 'fixtures' : 'api-football',
    leagueId: activeLeague().leagueId,
    season: config.football.season,
    cacheTtlMinutes: config.football.cacheTtlMinutes,
    rateLimit: state.rateLimit,
    lastError: state.lastError ? state.lastError.message : null,
  };
}

// Exposed for tests only.
export function _resetStateForTests() {
  state.inFlightSync = null;
  state.lastFailureAt = 0;
  state.lastError = null;
  state.h2hCache.clear();
}

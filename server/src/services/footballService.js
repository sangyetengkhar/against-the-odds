/**
 * Football data service — caching and orchestration on top of the provider adapters.
 * Only the adapters in ./providers talk to external football APIs.
 *
 * Strategy (designed around the free plans' ~10 requests/minute limit):
 *  - ONE request returns every match of the season, including results. From that
 *    list we compute form, goals scored/conceded and same-season meetings for every team.
 *  - Matches are upserted into PostgreSQL, which doubles as a persistent cache. Rows are
 *    scoped by provider + competition (league_id) + season, so different providers and
 *    the fictional development data can never mix.
 *  - We only call the provider again when the stored copy is older than the TTL (60 min).
 *  - Head-to-head history is fetched per pairing on demand and cached in memory for 12 hours.
 *  - Concurrent requests share one in-flight call (season sync and each head-to-head pairing).
 *  - If the provider fails (403, 429, network…) we serve the last stored copy of the SAME
 *    provider/competition/season and flag it as stale. We never switch provider, season or
 *    data source automatically, and we never invent match data.
 *
 * Every response carries `meta.source`: "live" (just fetched), "cache" (served from our
 * database) or "fixtures" (clearly labelled development data), plus `meta.provider`.
 */
import { config } from '../config/env.js';
import { AppError, serviceUnavailable } from '../utils/AppError.js';
import * as matchModel from '../models/matchModel.js';
import { getProvider } from './providers/index.js';

const FAILURE_BACKOFF_MS = 5 * 60_000; // after a failure, wait up to 5 minutes before retrying
const H2H_TTL_MS = 12 * 60 * 60_000;

// In-memory state (resets on restart; the database keeps the fixtures). Keyed by provider/competition/season.
const state = {
  sync: new Map(), // scopeKey -> { inFlight, lastFailureAt, retryAfterMs, lastError }
  h2hCache: new Map(), // `${scopeKey}:${pair}` -> { matches, fetchedAt }
  h2hInFlight: new Map(), // same key -> Promise
};

/** The provider, competition and season currently served. */
export function activeScope() {
  const provider = getProvider();
  const { leagueId, season } = provider.activeCompetition();
  return { provider: provider.id, leagueId, season };
}

const scopeKey = ({ provider, leagueId, season }) => `${provider}:${leagueId}:${season}`;

function syncStateFor(key) {
  if (!state.sync.has(key)) state.sync.set(key, { inFlight: null, lastFailureAt: 0, retryAfterMs: 0, lastError: null });
  return state.sync.get(key);
}

/** Syncs the active season into the database if the stored copy is stale. Concurrent callers share one request. */
async function syncIfStale() {
  const provider = getProvider();
  const scope = activeScope();
  const sync = syncStateFor(scopeKey(scope));
  const lastSyncedAt = await matchModel.getLastSyncedAt(scope.provider, scope.leagueId, scope.season);
  const isFresh = lastSyncedAt && Date.now() - new Date(lastSyncedAt).getTime() < config.football.cacheTtlMinutes * 60_000;

  if (isFresh) return { synced: false, lastSyncedAt };

  if (!provider.isConfigured()) {
    return { synced: false, lastSyncedAt, error: new AppError(503, provider.missingConfigMessage()) };
  }

  // Recently failed? Don't hammer the provider; use whatever we have.
  if (sync.lastError && Date.now() - sync.lastFailureAt < sync.retryAfterMs) {
    return { synced: false, lastSyncedAt, error: sync.lastError };
  }

  if (!sync.inFlight) {
    sync.inFlight = (async () => {
      try {
        const matches = await provider.fetchSeason();
        await matchModel.upsertMatches(matches);
        sync.lastError = null;
        return { synced: true, lastSyncedAt: new Date().toISOString(), count: matches.length };
      } catch (error) {
        sync.lastFailureAt = Date.now();
        sync.retryAfterMs = Number.isFinite(error.retryAfterSeconds)
          ? Math.min(FAILURE_BACKOFF_MS, error.retryAfterSeconds * 1000)
          : FAILURE_BACKOFF_MS;
        sync.lastError = error;
        console.warn(`[football] ${provider.name} sync failed:`, error.message);
        return { synced: false, lastSyncedAt, error };
      } finally {
        sync.inFlight = null;
      }
    })();
  }
  return sync.inFlight;
}

function providerInfo(provider = getProvider()) {
  return { id: provider.id, name: provider.name, url: provider.url, attribution: provider.attribution };
}

function buildMeta(syncResult) {
  const provider = getProvider();
  const meta = {
    source: provider.id === 'fixtures' ? 'fixtures' : syncResult.synced ? 'live' : 'cache',
    provider: providerInfo(provider),
    lastSyncedAt: syncResult.lastSyncedAt,
    season: config.football.season,
  };
  if (syncResult.error) {
    meta.stale = true;
    meta.warning = `Showing the last saved data from ${provider.name}. ${syncResult.error.message}`;
  }
  return meta;
}

/** Returns all matches for the active provider/competition/season plus metadata about where they came from. */
export async function getSeasonMatches() {
  const syncResult = await syncIfStale();
  const { provider, leagueId, season } = activeScope();
  const matches = await matchModel.findMatchesBySeason(provider, leagueId, season);

  if (matches.length === 0) {
    if (syncResult.error) {
      const status = syncResult.error.statusCode === 429 ? 429 : 503;
      throw new AppError(status, `Football data is unavailable right now. ${syncResult.error.message}`);
    }
    throw serviceUnavailable(`No fixtures were found for season ${season}.`);
  }

  return { matches, meta: buildMeta(syncResult) };
}

const samePairing = (a, b) =>
  (a.homeTeamId === b.homeTeamId && a.awayTeamId === b.awayTeamId) ||
  (a.homeTeamId === b.awayTeamId && a.awayTeamId === b.homeTeamId);

/**
 * Head-to-head history between the two teams of `match`. Returns { matches, source } where
 * source is live | cache | season | fixtures, or { matches: null, source: 'unavailable' }.
 * The prediction engine ignores any meeting that kicked off after `match`, and redistributes
 * the factor's weight when no meetings are available.
 */
export async function getHeadToHead(match, seasonMatches) {
  const provider = getProvider();
  if (!provider.fetchHeadToHead) {
    return { matches: seasonMatches, source: 'fixtures' }; // development data: meetings within the generated season
  }

  const pair = [match.homeTeamId, match.awayTeamId].sort((a, b) => a - b).join('-');
  const key = `${scopeKey({ provider: provider.id, leagueId: match.leagueId, season: match.season })}:${pair}`;
  const cached = state.h2hCache.get(key);
  if (cached && Date.now() - cached.fetchedAt < H2H_TTL_MS) return { matches: cached.matches, source: 'cache' };

  const fallback = () => {
    if (cached) return { matches: cached.matches, source: 'cache' };
    const sameSeason = seasonMatches.filter((m) => m.id !== match.id && m.homeScore !== null && samePairing(m, match));
    return sameSeason.length ? { matches: sameSeason, source: 'season' } : { matches: null, source: 'unavailable' };
  };

  if (!provider.isConfigured()) return fallback();

  if (!state.h2hInFlight.has(key)) {
    state.h2hInFlight.set(
      key,
      (async () => {
        try {
          const matches = (await provider.fetchHeadToHead(match)).filter((m) => samePairing(m, match));
          state.h2hCache.set(key, { matches, fetchedAt: Date.now() });
          return { matches, source: 'live' };
        } finally {
          state.h2hInFlight.delete(key);
        }
      })(),
    );
  }

  try {
    return await state.h2hInFlight.get(key);
  } catch (error) {
    console.warn(`[football] ${provider.name} head-to-head unavailable:`, error.message);
    return fallback();
  }
}

/** Public description of the active provider (used by the footer and attribution). */
export function getProviderInfo() {
  const provider = getProvider();
  const { leagueId, season, code } = provider.activeCompetition();
  return { ...providerInfo(provider), competition: code, leagueId, season, configured: provider.isConfigured() };
}

/** Snapshot for the health endpoint. Never includes credentials. */
export function getProviderStatus() {
  const provider = getProvider();
  const sync = syncStateFor(scopeKey(activeScope()));
  return {
    ...getProviderInfo(),
    cacheTtlMinutes: config.football.cacheTtlMinutes,
    rateLimit: provider.quota(),
    lastError: sync.lastError ? sync.lastError.message : null,
  };
}

// Exposed for tests only.
export function _resetStateForTests() {
  state.sync.clear();
  state.h2hCache.clear();
  state.h2hInFlight.clear();
  getProvider()._reset();
}

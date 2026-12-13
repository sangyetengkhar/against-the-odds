// Tests the football data layer with a mocked fetch (no real token or network needed):
// both provider adapters, normalisation, status mapping, provider isolation in the database,
// caching, request de-duplication, throttling, and graceful handling of provider errors.
import { test, describe, before, after, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { pool } from '../src/config/db.js';
import { config } from '../src/config/env.js';
import { assertConnectedToTestDatabase } from '../src/config/testDatabaseGuard.js';
import { acquireTestDatabaseLock } from './support/testDatabaseLock.js';
import * as footballService from '../src/services/footballService.js';
import * as matchModel from '../src/models/matchModel.js';
import { normaliseMatch, mapStatus, displayTeamName } from '../src/services/providers/footballDataOrg.js';
import { normaliseFixture } from '../src/services/providers/apiFootball.js';
import { predictMatch } from '../src/services/predictionEngine.js';

const schemaSql = await readFile(new URL('../../database/schema.sql', import.meta.url), 'utf8');
const realFetch = globalThis.fetch;
let calls = [];

// ---- football-data.org sample payloads (shape copied from the v4 API; clubs are made up) ----
const PL = { id: 2021, name: 'Premier League', code: 'PL', type: 'LEAGUE', emblem: 'https://crests.football-data.org/PL.png' };
const fdTeam = (id) => ({ id, name: `Club ${id} FC`, shortName: `Club ${id}`, tla: 'CLB', crest: `https://crests.football-data.org/${id}.png` });
function fdMatch(id, homeId, awayId, utcDate, status, home = null, away = null, extra = {}) {
  return {
    area: { id: 2072, name: 'England', code: 'ENG' },
    competition: PL,
    season: { id: 2400, startDate: '2026-08-21', endDate: '2027-05-30', currentMatchday: 15 },
    id,
    utcDate,
    status,
    matchday: 1,
    stage: 'REGULAR_SEASON',
    homeTeam: fdTeam(homeId),
    awayTeam: fdTeam(awayId),
    score: { winner: null, duration: 'REGULAR', fullTime: { home, away }, halfTime: { home: null, away: null } },
    ...extra,
  };
}

// ---- API-Football sample payload ----
const afFixture = (id, homeId, awayId, date, status, homeGoals, awayGoals) => ({
  fixture: { id, date, venue: { name: 'Test Stadium', city: 'London' }, status: { short: status } },
  league: { id: 39, name: 'Premier League', logo: 'https://media.api-sports.io/football/leagues/39.png', season: 2026, round: 'Regular Season - 1' },
  teams: {
    home: { id: homeId, name: `Club ${homeId}`, logo: `https://media.api-sports.io/football/teams/${homeId}.png` },
    away: { id: awayId, name: `Club ${awayId}`, logo: `https://media.api-sports.io/football/teams/${awayId}.png` },
  },
  goals: { home: homeGoals, away: awayGoals },
});

/** Routes mocked requests: handler(url) returns { status?, body, headers? }. */
function mockFetch(handler) {
  globalThis.fetch = async (url) => {
    const href = String(url);
    calls.push(href);
    const { status = 200, body, headers = {} } = await handler(href);
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });
  };
}

const fdSeason = [
  fdMatch(500001, 57, 61, '2026-08-21T19:00:00Z', 'FINISHED', 2, 1),
  fdMatch(500002, 64, 65, '2026-08-22T14:00:00Z', 'FINISHED', 0, 0),
  fdMatch(500003, 61, 64, '2026-08-29T14:00:00Z', 'FINISHED', 1, 3),
  fdMatch(500004, 65, 57, '2026-08-30T15:30:00Z', 'FINISHED', 2, 2),
  fdMatch(500005, 57, 64, '2027-01-10T15:00:00Z', 'TIMED'),
  fdMatch(500006, 61, 65, '2027-01-11T15:00:00Z', 'SCHEDULED'),
];
const fdSeasonBody = { filters: { season: '2026' }, resultSet: { count: 6 }, competition: PL, matches: fdSeason };

function useFootballData(overrides = {}) {
  Object.assign(config.football, { provider: 'football-data', season: 2026, cacheTtlMinutes: 60 });
  Object.assign(config.football.footballData, { token: 'test-token', competition: 'PL', competitionId: 2021, requestsPerMinute: 1000, ...overrides });
  footballService._resetStateForTests();
}

async function resetTables() {
  await assertConnectedToTestDatabase(pool);
  await pool.query('DROP TABLE IF EXISTS predictions, matches, users CASCADE');
  await pool.query(schemaSql);
}

let testDatabaseLock;

before(async () => {
  await assertConnectedToTestDatabase(pool);
  // Shared with the Python tests: no other test run may use the database until after() releases it.
  testDatabaseLock = await acquireTestDatabaseLock(config.databaseUrl);
  await resetTables();
});
beforeEach(() => { calls = []; });
after(async () => {
  globalThis.fetch = realFetch;
  try {
    await pool.end();
  } finally {
    // Released last, once every query of this file has finished (also after a failed setup).
    await testDatabaseLock?.release();
  }
});

describe('football-data.org adapter: normalisation and status mapping', () => {
  test('normaliseMatch produces the internal match format', () => {
    const m = normaliseMatch(fdMatch(1, 57, 61, '2026-08-21T19:00:00Z', 'FINISHED', 3, 0, { matchday: 7 }));
    assert.deepEqual(m, {
      provider: 'football-data',
      externalMatchId: 1,
      leagueId: 2021,
      season: 2026,
      competition: 'Premier League',
      competitionLogo: 'https://crests.football-data.org/PL.png',
      round: 'Matchday 7',
      venue: null,
      homeTeamId: 57,
      homeTeam: 'Club 57',
      homeTeamLogo: 'https://crests.football-data.org/57.png',
      awayTeamId: 61,
      awayTeam: 'Club 61',
      awayTeamLogo: 'https://crests.football-data.org/61.png',
      kickoffAt: '2026-08-21T19:00:00Z',
      status: 'FT',
      homeScore: 3,
      awayScore: 0,
    });
  });

  test('team names drop a trailing FC/AFC but keep prefixes', () => {
    assert.equal(displayTeamName({ name: 'Arsenal FC' }), 'Arsenal');
    assert.equal(displayTeamName({ name: 'Hull City AFC' }), 'Hull City');
    assert.equal(displayTeamName({ name: 'Brighton & Hove Albion FC' }), 'Brighton & Hove Albion');
    assert.equal(displayTeamName({ name: 'AFC Bournemouth' }), 'AFC Bournemouth');
  });

  test('every football-data.org status maps to a status the app understands', () => {
    const expected = {
      SCHEDULED: 'TBD', TIMED: 'NS', IN_PLAY: 'LIVE', PAUSED: 'HT', EXTRA_TIME: 'ET', PENALTY_SHOOTOUT: 'P',
      FINISHED: 'FT', SUSPENDED: 'SUSP', POSTPONED: 'PST', CANCELLED: 'CANC', AWARDED: 'AWD',
    };
    for (const [input, output] of Object.entries(expected)) assert.equal(mapStatus(input, 'REGULAR'), output, input);
    assert.equal(mapStatus('FINISHED', 'EXTRA_TIME'), 'AET');
    assert.equal(mapStatus('FINISHED', 'PENALTY_SHOOTOUT'), 'PEN');
    assert.equal(mapStatus('SOMETHING_NEW'), 'TBD'); // unknown statuses are treated as not yet confirmed
  });

  test('a shoot-out uses goals from play, not the penalties included in fullTime', () => {
    const m = normaliseMatch(fdMatch(2, 57, 61, '2026-08-21T19:00:00Z', 'FINISHED', null, null, {
      score: { duration: 'PENALTY_SHOOTOUT', fullTime: { home: 5, away: 4 }, regularTime: { home: 1, away: 1 }, extraTime: { home: 0, away: 0 }, penalties: { home: 4, away: 3 } },
    }));
    assert.equal(m.status, 'PEN');
    assert.deepEqual([m.homeScore, m.awayScore], [1, 1]);
  });

  test('missing scores stay null and the engine ignores such matches', () => {
    const broken = normaliseMatch(fdMatch(3, 57, 61, '2026-08-21T19:00:00Z', 'FINISHED', null, null));
    const upcoming = normaliseMatch(fdMatch(4, 57, 61, '2027-01-01T15:00:00Z', 'TIMED'));
    assert.equal(broken.status, 'FT');
    assert.equal(broken.homeScore, null);
    assert.equal(upcoming.homeScore, null);
    const analysis = predictMatch(upcoming, [broken, upcoming], null);
    assert.equal(analysis.teams.home.matchesPlayed, 0);
    assert.equal(analysis.probabilities.homeWin + analysis.probabilities.draw + analysis.probabilities.awayWin, 100);
  });

  test('matches whose teams are not decided yet are skipped', () => {
    const m = fdMatch(5, 57, 61, '2027-05-01T15:00:00Z', 'SCHEDULED');
    m.awayTeam = { id: null, name: null };
    assert.equal(normaliseMatch(m), null);
  });
});

describe('football-data.org adapter: sync, caching and errors', () => {
  beforeEach(() => useFootballData());

  test('first request fetches the season with the token header and stores it under the provider', async () => {
    let tokenHeader;
    globalThis.fetch = async (url, options) => {
      calls.push(String(url));
      tokenHeader = options.headers['X-Auth-Token'];
      return new Response(JSON.stringify(fdSeasonBody), { status: 200, headers: { 'x-requests-available-minute': '9', 'x-requestcounter-reset': '60' } });
    };
    const { matches, meta } = await footballService.getSeasonMatches();
    assert.equal(tokenHeader, 'test-token');
    assert.match(calls[0], /\/competitions\/PL\/matches\?season=2026$/);
    assert.equal(meta.source, 'live');
    assert.equal(meta.provider.id, 'football-data');
    assert.equal(meta.provider.attribution, 'Football data provided by the Football-Data.org API');
    assert.equal(matches.length, 6);
    assert.ok(matches.every((m) => m.provider === 'football-data' && m.leagueId === 2021 && m.season === 2026));
    assert.equal(footballService.getProviderStatus().rateLimit.providerRemainingThisMinute, 9);
    assert.ok(!JSON.stringify(footballService.getProviderStatus()).includes('test-token'));
  });

  test('a second request within the 60-minute TTL is served from the database (no API call)', async () => {
    mockFetch(() => assert.fail('should not call the provider'));
    const { meta } = await footballService.getSeasonMatches();
    assert.equal(meta.source, 'cache');
    assert.equal(calls.length, 0);
  });

  test('concurrent requests with a stale cache share one provider call', async () => {
    await pool.query("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'");
    mockFetch(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
      return { body: fdSeasonBody };
    });
    const results = await Promise.all([1, 2, 3, 4].map(() => footballService.getSeasonMatches()));
    assert.equal(calls.length, 1);
    assert.ok(results.every((r) => r.matches.length === 6));
  });

  test('HTTP 403 with a cached copy serves the cached data marked stale', async () => {
    await pool.query("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'");
    mockFetch(() => ({ status: 403, body: { message: 'The resource you are looking for is restricted.', errorCode: 403 } }));
    const { matches, meta } = await footballService.getSeasonMatches();
    assert.equal(matches.length, 6);
    assert.equal(meta.source, 'cache');
    assert.equal(meta.stale, true);
    assert.match(meta.warning, /football-data\.org refused access: The resource you are looking for is restricted/);

    // During the back-off period the provider is not called again.
    mockFetch(() => assert.fail('should be backing off'));
    const again = await footballService.getSeasonMatches();
    assert.equal(again.meta.stale, true);
    assert.equal(calls.length, 1);
  });

  test('HTTP 403 with an empty cache surfaces as 503', async () => {
    await pool.query('DELETE FROM matches');
    mockFetch(() => ({ status: 403, body: { message: 'Restricted', errorCode: 403 } }));
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 503 && /refused access/.test(error.message));
  });

  test('HTTP 429 surfaces as 429 and blocks further calls until the reset', async () => {
    mockFetch(() => ({ status: 429, body: { message: 'You reached your request limit.', errorCode: 429 }, headers: { 'x-requestcounter-reset': '42' } }));
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 429);
    assert.equal(calls.length, 1);
    assert.ok(footballService.getProviderStatus().rateLimit.blockedForSeconds > 40);
  });

  test('network failure with an empty cache surfaces as 503', async () => {
    globalThis.fetch = async () => { throw new TypeError('fetch failed'); };
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 503 && /could not be reached/.test(error.message));
  });

  test('an unreadable (non-JSON) response is handled as 503', async () => {
    globalThis.fetch = async () => new Response('<html>Bad gateway</html>', { status: 502 });
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 503);
  });

  test('the local throttle refuses requests beyond the per-minute limit without calling the provider', async () => {
    useFootballData({ requestsPerMinute: 1 });
    mockFetch(() => ({ body: fdSeasonBody }));
    const first = await footballService.getSeasonMatches(); // uses the only request this minute
    assert.equal(first.meta.source, 'live');
    await pool.query("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'");
    const second = await footballService.getSeasonMatches();
    assert.equal(second.meta.stale, true);
    assert.match(second.meta.warning, /request limit reached \(1 per minute\)/);
    assert.equal(calls.length, 1);
  });

  test('a response for a different season is rejected and nothing is stored', async () => {
    await pool.query('DELETE FROM matches');
    const oldSeason = fdSeason.map((m) => ({ ...m, season: { startDate: '2025-08-15' } }));
    mockFetch(() => ({ body: { ...fdSeasonBody, matches: oldSeason } }));
    await assert.rejects(footballService.getSeasonMatches(), /returned season 2025 when 2026 was requested/);
    const { rows } = await pool.query('SELECT COUNT(*)::int AS n FROM matches');
    assert.equal(rows[0].n, 0);
  });

  test('a missing token gives a clear 503 and never calls the provider', async () => {
    useFootballData({ token: '' });
    mockFetch(() => assert.fail('should not call without a token'));
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 503 && /FOOTBALL_DATA_ORG_TOKEN is missing/.test(error.message));
    assert.equal(footballService.getProviderInfo().configured, false);
  });
});

describe('football-data.org adapter: head-to-head', () => {
  let seasonMatches;
  let target;

  before(async () => {
    useFootballData();
    mockFetch(() => ({ body: fdSeasonBody }));
    await pool.query('DELETE FROM matches');
    seasonMatches = (await footballService.getSeasonMatches()).matches;
    target = seasonMatches.find((m) => m.externalMatchId === 500005); // Club 57 v Club 64, upcoming
  });

  const h2hBody = {
    // Deliberately wrong aggregates (the real API's totals were unreliable): they must be ignored.
    aggregates: { numberOfMatches: 3, homeTeam: { id: 57, wins: 0, draws: 15, losses: 0 }, awayTeam: { id: 64, wins: 0, draws: 15, losses: 0 } },
    matches: [
      fdMatch(400001, 64, 57, '2025-03-01T15:00:00Z', 'FINISHED', 0, 2, { season: { startDate: '2024-08-16' } }),
      fdMatch(400002, 57, 64, '2024-10-05T15:00:00Z', 'FINISHED', 1, 1, { season: { startDate: '2024-08-16' } }),
      fdMatch(500005, 57, 64, '2027-01-10T15:00:00Z', 'TIMED'), // the match itself, not played yet
      fdMatch(400099, 57, 99, '2024-01-01T15:00:00Z', 'FINISHED', 5, 0), // a different pairing must be filtered out
    ],
  };

  test('meetings are counted from the individual match records', async () => {
    useFootballData();
    mockFetch(() => ({ body: h2hBody }));
    const h2h = await footballService.getHeadToHead(target, seasonMatches);
    assert.equal(h2h.source, 'live');
    assert.match(calls[0], /\/matches\/500005\/head2head\?limit=20$/);
    assert.equal(h2h.matches.length, 3);
    const analysis = predictMatch(target, seasonMatches, h2h.matches);
    assert.equal(analysis.headToHead.meetings, 2); // only finished meetings before kickoff
    assert.equal(analysis.headToHead.homeWins, 1);
    assert.equal(analysis.headToHead.draws, 1);
  });

  test('a finished match never sees meetings played after its kickoff', async () => {
    const earlier = { ...target, kickoffAt: '2025-01-01T15:00:00Z' };
    const analysis = predictMatch(earlier, [], h2hBody.matches.slice(0, 3).map((m) => normaliseMatch(m)));
    assert.equal(analysis.headToHead.meetings, 1); // only the 2024-10-05 meeting
  });

  test('repeat lookups come from the cache; concurrent lookups share one request', async () => {
    mockFetch(() => assert.fail('should be cached'));
    assert.equal((await footballService.getHeadToHead(target, seasonMatches)).source, 'cache');

    useFootballData();
    mockFetch(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
      return { body: h2hBody };
    });
    const results = await Promise.all([1, 2, 3].map(() => footballService.getHeadToHead(target, seasonMatches)));
    assert.equal(calls.length, 1);
    assert.ok(results.every((r) => r.source === 'live'));
  });

  test('when head-to-head fails it falls back to same-season meetings, then to "unavailable"', async () => {
    useFootballData();
    mockFetch(() => ({ status: 403, body: { message: 'Restricted', errorCode: 403 } }));
    const withSeason = await footballService.getHeadToHead(target, seasonMatches); // 57 v 64 has not met yet this season
    assert.equal(withSeason.source, 'unavailable');
    assert.equal(withSeason.matches, null);

    const played = seasonMatches.find((m) => m.externalMatchId === 500003); // 61 v 64
    const rematch = { ...played, id: -1, externalMatchId: 777, kickoffAt: '2027-02-01T15:00:00Z', status: 'NS', homeScore: null, awayScore: null };
    const fallback = await footballService.getHeadToHead(rematch, seasonMatches);
    assert.equal(fallback.source, 'season');
    assert.equal(fallback.matches.length, 1);
  });

  test('head-to-head requests keep two requests per minute free for the season sync', async () => {
    useFootballData({ requestsPerMinute: 3 });
    mockFetch(() => ({ body: { matches: [] } }));
    const other = seasonMatches.find((m) => m.externalMatchId === 500006);
    await footballService.getHeadToHead(other, seasonMatches); // 1st request allowed
    const second = await footballService.getHeadToHead({ ...other, homeTeamId: 999, externalMatchId: 888 }, seasonMatches);
    assert.equal(calls.length, 1); // the 2nd is refused locally, leaving 2 for the sync
    assert.equal(second.source, 'unavailable');
  });
});

describe('provider isolation in the database', () => {
  test('the same external id from two providers is stored as two separate matches', async () => {
    const base = normaliseMatch(fdMatch(123456, 57, 61, '2026-09-01T15:00:00Z', 'TIMED'));
    const other = normaliseFixture(afFixture(123456, 33, 34, '2026-09-01T15:00:00+00:00', 'NS', null, null));
    await matchModel.upsertMatches([base, other]);
    await matchModel.upsertMatches([{ ...base, status: 'FT', homeScore: 1, awayScore: 0 }]); // update only the football-data row
    const { rows } = await pool.query('SELECT provider, status FROM matches WHERE external_match_id = 123456 ORDER BY provider');
    assert.deepEqual(rows, [{ provider: 'api-football', status: 'NS' }, { provider: 'football-data', status: 'FT' }]);
  });

  test('season queries return only the requested provider, competition and season', async () => {
    const fd = await matchModel.findMatchesBySeason('football-data', 2021, 2026);
    const af = await matchModel.findMatchesBySeason('api-football', 39, 2026);
    assert.ok(fd.length > 0 && fd.every((m) => m.provider === 'football-data'));
    assert.deepEqual(af.map((m) => m.provider), ['api-football']);
    assert.deepEqual(await matchModel.findMatchesBySeason('football-data', 2021, 2025), []);
  });

  test('switching to fixtures never shows fictional data under the real provider (and vice versa)', async () => {
    Object.assign(config.football, { provider: 'fixtures' });
    footballService._resetStateForTests();
    const dev = await footballService.getSeasonMatches();
    assert.equal(dev.meta.source, 'fixtures');
    assert.ok(dev.matches.every((m) => m.provider === 'fixtures' && m.leagueId === 9999));

    useFootballData();
    mockFetch(() => assert.fail('cache is fresh'));
    const real = await footballService.getSeasonMatches();
    assert.ok(real.matches.every((m) => m.provider === 'football-data'));
  });
});

describe('API-Football adapter (optional provider)', () => {
  beforeEach(() => {
    Object.assign(config.football, { provider: 'api-football', season: 2026, cacheTtlMinutes: 60 });
    Object.assign(config.football.apiFootball, { apiKey: 'test-key', leagueId: 39, requestsPerMinute: 1000 });
  });

  test('normaliseFixture flattens the provider format', () => {
    const m = normaliseFixture(afFixture(1, 33, 34, '2026-08-15T14:00:00+00:00', 'FT', 2, 1));
    assert.equal(m.provider, 'api-football');
    assert.equal(m.externalMatchId, 1);
    assert.equal(m.homeTeam, 'Club 33');
    assert.equal(m.venue, 'Test Stadium, London');
    assert.equal(m.homeScore, 2);
  });

  test('fetches live data and tracks the daily quota', async () => {
    await pool.query("DELETE FROM matches WHERE provider = 'api-football'");
    footballService._resetStateForTests();
    mockFetch(() => ({
      body: { errors: [], response: [afFixture(101, 33, 34, '2026-08-15T14:00:00+00:00', 'FT', 2, 1), afFixture(102, 35, 36, '2027-05-01T14:00:00+00:00', 'NS', null, null)] },
      headers: { 'x-ratelimit-requests-remaining': '97' },
    }));
    const { matches, meta } = await footballService.getSeasonMatches();
    assert.equal(meta.source, 'live');
    assert.equal(meta.provider.name, 'API-Football');
    assert.equal(matches.length, 2);
    assert.equal(footballService.getProviderStatus().rateLimit.dailyRemaining, 97);
  });

  test('errors reported inside an HTTP 200 body fall back to cached data marked stale', async () => {
    await pool.query("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours' WHERE provider = 'api-football'");
    mockFetch(() => ({ body: { errors: { plan: 'Free plans do not have access to this season.' }, response: [] } }));
    const { matches, meta } = await footballService.getSeasonMatches();
    assert.equal(matches.length, 2);
    assert.equal(meta.stale, true);
    assert.match(meta.warning, /Free plans/);
  });

  test('with an empty cache, a rate-limit message surfaces as 429', async () => {
    await pool.query("DELETE FROM matches WHERE provider = 'api-football'");
    footballService._resetStateForTests();
    mockFetch(() => ({ body: { errors: { requests: 'You have reached the request limit for the day.' }, response: [] } }));
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 429);
  });
});

describe('schema upgrade from the single-provider version', () => {
  test('adds provider ids to existing rows, keeps match ids and predictions, and is repeatable', async () => {
    await pool.query('DROP TABLE IF EXISTS predictions, matches, users CASCADE');
    // The previous matches table: external_match_id was globally unique and there was no provider column.
    await pool.query(`
      CREATE TABLE users (id SERIAL PRIMARY KEY, name VARCHAR(60) NOT NULL, email VARCHAR(255) NOT NULL, password_hash VARCHAR(255) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
      CREATE TABLE matches (
        id SERIAL PRIMARY KEY, external_match_id INTEGER NOT NULL UNIQUE, league_id INTEGER NOT NULL, season INTEGER NOT NULL,
        competition VARCHAR(120) NOT NULL, competition_logo TEXT, round VARCHAR(80), venue VARCHAR(160),
        home_team_id INTEGER NOT NULL, home_team VARCHAR(120) NOT NULL, home_team_logo TEXT,
        away_team_id INTEGER NOT NULL, away_team VARCHAR(120) NOT NULL, away_team_logo TEXT,
        kickoff_at TIMESTAMPTZ NOT NULL, status VARCHAR(10) NOT NULL, home_score SMALLINT, away_score SMALLINT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), CHECK (home_team_id <> away_team_id));
      CREATE INDEX matches_league_season_kickoff_idx ON matches (league_id, season, kickoff_at);
      INSERT INTO users (name, email, password_hash) VALUES ('Old User', 'old@example.com', 'x');
      INSERT INTO matches (id, external_match_id, league_id, season, competition, home_team_id, home_team, away_team_id, away_team, kickoff_at, status)
      VALUES (7, 1208021, 39, 2024, 'Premier League', 33, 'A', 34, 'B', '2024-08-16T19:00:00Z', 'FT'),
             (8, 900000, 9999, 2026, 'Development League (sample data)', 9001, 'C', 9002, 'D', '2026-08-15T12:00:00Z', 'NS');
      SELECT setval('matches_id_seq', 8);
      CREATE TABLE predictions (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        match_id INTEGER NOT NULL REFERENCES matches (id) ON DELETE CASCADE, predicted_outcome VARCHAR(4) NOT NULL,
        predicted_home_score SMALLINT, predicted_away_score SMALLINT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
      INSERT INTO predictions (user_id, match_id, predicted_outcome) VALUES (1, 7, 'HOME');
    `);

    await pool.query(schemaSql);
    await pool.query(schemaSql); // running it twice must be harmless

    const { rows: matches } = await pool.query('SELECT id, provider FROM matches ORDER BY id');
    assert.deepEqual(matches, [{ id: 7, provider: 'api-football' }, { id: 8, provider: 'fixtures' }]);
    const { rows: predictions } = await pool.query('SELECT match_id FROM predictions');
    assert.deepEqual(predictions, [{ match_id: 7 }]);

    // The old global unique key is gone: another provider may now reuse the same external id.
    await matchModel.upsertMatches([normaliseMatch(fdMatch(1208021, 57, 61, '2026-09-01T15:00:00Z', 'TIMED'))]);
    const { rows: same } = await pool.query('SELECT COUNT(*)::int AS n FROM matches WHERE external_match_id = 1208021');
    assert.equal(same[0].n, 2);

    // Unknown provider names are rejected by the database.
    await assert.rejects(pool.query(`INSERT INTO matches (provider, external_match_id, league_id, season, competition, home_team_id, home_team, away_team_id, away_team, kickoff_at, status)
      VALUES ('made-up', 1, 1, 2026, 'X', 1, 'A', 2, 'B', NOW(), 'NS')`), /matches_provider_check/);
  });
});

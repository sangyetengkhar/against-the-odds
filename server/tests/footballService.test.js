// Tests the API-Football integration path with a mocked fetch (no real key or network needed):
// normalisation, database caching, and graceful fallback when the provider errors.
import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { pool } from '../src/config/db.js';
import { config } from '../src/config/env.js';
import * as footballService from '../src/services/footballService.js';

const realFetch = globalThis.fetch;
let calls = 0;

const sampleFixture = (id, homeId, awayId, date, status, homeGoals, awayGoals) => ({
  fixture: { id, date, venue: { name: 'Test Stadium', city: 'London' }, status: { short: status } },
  league: { id: 39, name: 'Premier League', logo: 'https://media.api-sports.io/football/leagues/39.png', season: 2026, round: 'Regular Season - 1' },
  teams: {
    home: { id: homeId, name: `Club ${homeId}`, logo: `https://media.api-sports.io/football/teams/${homeId}.png` },
    away: { id: awayId, name: `Club ${awayId}`, logo: `https://media.api-sports.io/football/teams/${awayId}.png` },
  },
  goals: { home: homeGoals, away: awayGoals },
});

function mockFetch(payload, headers = {}) {
  globalThis.fetch = async () => {
    calls += 1;
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json', 'x-ratelimit-requests-remaining': '97', ...headers },
    });
  };
}

before(async () => {
  const schema = await readFile(new URL('../../database/schema.sql', import.meta.url), 'utf8');
  await pool.query('DROP TABLE IF EXISTS predictions, matches, users CASCADE');
  await pool.query(schema);
  Object.assign(config.football, { dataSource: 'api', apiKey: 'test-key', leagueId: 39, season: 2026, cacheTtlMinutes: 60 });
  footballService._resetStateForTests();
});

after(async () => {
  globalThis.fetch = realFetch;
  await pool.end();
});

describe('footballService (API-Football mode)', () => {
  test('normaliseFixture flattens the provider format', () => {
    const m = footballService.normaliseFixture(sampleFixture(1, 33, 34, '2026-08-15T14:00:00+00:00', 'FT', 2, 1));
    assert.equal(m.externalMatchId, 1);
    assert.equal(m.homeTeam, 'Club 33');
    assert.equal(m.venue, 'Test Stadium, London');
    assert.equal(m.homeScore, 2);
  });

  test('first request fetches live data and stores it in PostgreSQL', async () => {
    mockFetch({ errors: [], response: [
      sampleFixture(101, 33, 34, '2026-08-15T14:00:00+00:00', 'FT', 2, 1),
      sampleFixture(102, 35, 36, '2027-05-01T14:00:00+00:00', 'NS', null, null),
    ] });
    const { matches, meta } = await footballService.getSeasonMatches();
    assert.equal(meta.source, 'live');
    assert.equal(matches.length, 2);
    assert.equal(footballService.getProviderStatus().rateLimit.dailyRemaining, 97);
  });

  test('second request within the TTL is served from the database cache (no API call)', async () => {
    const before = calls;
    const { meta } = await footballService.getSeasonMatches();
    assert.equal(meta.source, 'cache');
    assert.equal(calls, before);
  });

  test('provider errors (e.g. plan restrictions) fall back to cached data marked stale', async () => {
    await pool.query("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'");
    mockFetch({ errors: { plan: 'Free plans do not have access to this season.' }, response: [] });
    const { matches, meta } = await footballService.getSeasonMatches();
    assert.equal(matches.length, 2);
    assert.equal(meta.source, 'cache');
    assert.equal(meta.stale, true);
    assert.match(meta.warning, /Free plans/);
  });

  test('with an empty cache, a rate-limit error surfaces as 429', async () => {
    await pool.query('DELETE FROM matches');
    footballService._resetStateForTests();
    mockFetch({ errors: { requests: 'You have reached the request limit for the day.' }, response: [] });
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 429);
  });

  test('network failure with an empty cache surfaces as 503', async () => {
    footballService._resetStateForTests();
    globalThis.fetch = async () => { throw new TypeError('fetch failed'); };
    await assert.rejects(footballService.getSeasonMatches(), (error) => error.statusCode === 503);
  });
});

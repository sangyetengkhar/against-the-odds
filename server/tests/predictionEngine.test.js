// Unit tests for the statistical prediction engine (pure functions, no database).
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  predictMatch,
  toWholePercentages,
  poissonProbability,
  relativeDifference,
  buildTeamProfile,
  leagueAverages,
  summariseHeadToHead,
  scorelineProbabilities,
} from '../src/services/predictionEngine.js';

const day = (n) => new Date(Date.UTC(2026, 7, 1 + n, 15)).toISOString();
let nextId = 1;
const played = (homeTeamId, awayTeamId, homeScore, awayScore, dayNumber) => ({
  id: nextId++,
  homeTeamId,
  awayTeamId,
  homeTeam: `Team ${homeTeamId}`,
  awayTeam: `Team ${awayTeamId}`,
  homeScore,
  awayScore,
  status: 'FT',
  kickoffAt: day(dayNumber),
});
const fixture = (homeTeamId, awayTeamId, dayNumber) => ({
  id: nextId++,
  homeTeamId,
  awayTeamId,
  homeTeam: `Team ${homeTeamId}`,
  awayTeam: `Team ${awayTeamId}`,
  homeScore: null,
  awayScore: null,
  status: 'NS',
  kickoffAt: day(dayNumber),
});

// Team 1 is strong, team 2 is weak, teams 3 and 4 are filler opponents.
const season = [
  played(1, 3, 3, 0, 1), played(4, 2, 2, 0, 1),
  played(3, 1, 0, 2, 8), played(2, 4, 1, 1, 8),
  played(1, 4, 4, 1, 15), played(3, 2, 2, 0, 15),
  played(4, 1, 1, 2, 22), played(2, 3, 0, 1, 22),
];

describe('helper maths', () => {
  test('toWholePercentages always sums to exactly 100', () => {
    for (const fractions of [[1 / 3, 1 / 3, 1 / 3], [0.455, 0.275, 0.27], [0.999, 0.0005, 0.0005], [0, 0, 1]]) {
      const result = toWholePercentages(fractions);
      assert.equal(result.reduce((a, b) => a + b, 0), 100, `failed for ${fractions}`);
    }
    assert.deepEqual(toWholePercentages([1 / 3, 1 / 3, 1 / 3]), [34, 33, 33]);
  });

  test('poissonProbability matches known values and handles lambda 0', () => {
    assert.ok(Math.abs(poissonProbability(0, 1) - Math.exp(-1)) < 1e-12);
    assert.ok(Math.abs(poissonProbability(2, 1.5) - 0.25102) < 1e-4);
    assert.equal(poissonProbability(0, 0), 1);
    assert.equal(poissonProbability(3, 0), 0);
  });

  test('relativeDifference is bounded and safe with zeros', () => {
    assert.equal(relativeDifference(0, 0), 0);
    assert.equal(relativeDifference(2, 0), 1);
    assert.equal(relativeDifference(0, 2), -1);
    assert.equal(relativeDifference(3, 1), 0.5);
  });

  test('scoreline probabilities sum to 1 and equal xG gives symmetric win chances', () => {
    const p = scorelineProbabilities(1.3, 1.3);
    assert.ok(Math.abs(p.home + p.draw + p.away - 1) < 1e-12);
    assert.ok(Math.abs(p.home - p.away) < 1e-12);
  });
});

describe('team profiles', () => {
  test('uses only matches before kickoff and computes form newest first', () => {
    const league = leagueAverages(season, new Date(day(30)).getTime());
    const profile = buildTeamProfile(1, season, new Date(day(30)).getTime(), league);
    assert.equal(profile.matchesPlayed, 4);
    assert.deepEqual(profile.form, ['W', 'W', 'W', 'W']);
    assert.equal(profile.goalsFor, 11);
    assert.equal(profile.goalsAgainst, 2);
    assert.equal(profile.goalsForPerGame, 2.75);

    const earlier = buildTeamProfile(1, season, new Date(day(10)).getTime(), league);
    assert.equal(earlier.matchesPlayed, 2, 'future matches must be ignored');
  });

  test('a team with no matches gets league-average adjusted values, never NaN', () => {
    const league = leagueAverages([], Date.now());
    const profile = buildTeamProfile(99, [], Date.now(), league);
    assert.equal(profile.matchesPlayed, 0);
    assert.equal(profile.goalsForPerGame, null);
    assert.ok(Number.isFinite(profile.adjusted.goalsForPerGame));
    assert.ok(Number.isFinite(profile.adjusted.recentPointsPerGame));
  });
});

describe('head-to-head', () => {
  test('counts results from the home team perspective regardless of venue', () => {
    const meetings = [played(1, 2, 2, 0, 1), played(2, 1, 1, 1, 5), played(2, 1, 3, 1, 9)];
    const h2h = summariseHeadToHead(meetings, 1, 2);
    assert.deepEqual([h2h.meetings, h2h.homeWins, h2h.draws, h2h.awayWins], [3, 1, 1, 1]);
  });
});

describe('predictMatch', () => {
  const match = fixture(1, 2, 30);

  test('probabilities are whole numbers totalling 100', () => {
    const { probabilities } = predictMatch(match, season);
    const total = probabilities.homeWin + probabilities.draw + probabilities.awayWin;
    assert.equal(total, 100);
    for (const value of Object.values(probabilities)) assert.ok(Number.isInteger(value) && value >= 0);
  });

  test('a strong home team is favoured and the predicted score agrees with the likely outcome', () => {
    const result = predictMatch(match, season);
    assert.equal(result.likelyOutcome, 'HOME');
    assert.ok(result.probabilities.homeWin > result.probabilities.awayWin);
    assert.ok(result.predictedScore.home > result.predictedScore.away);
    assert.ok(result.expectedGoals.home > result.expectedGoals.away);
  });

  test('swapping venues favours the strong team as the away side', () => {
    const result = predictMatch(fixture(2, 1, 30), season);
    assert.equal(result.likelyOutcome, 'AWAY');
  });

  test('is deterministic', () => {
    assert.deepEqual(predictMatch(match, season), predictMatch(match, season));
  });

  test('missing head-to-head redistributes its weight so applied weights sum to 1', () => {
    const { factors } = predictMatch(match, season, null);
    const h2h = factors.find((f) => f.key === 'h2h');
    assert.equal(h2h.available, false);
    assert.equal(h2h.appliedWeight, 0);
    const sum = factors.reduce((s, f) => s + f.appliedWeight, 0);
    assert.ok(Math.abs(sum - 1) < 0.005);
  });

  test('head-to-head is used when meetings exist', () => {
    const meetings = [played(1, 2, 2, 0, -300), played(2, 1, 0, 3, -200)];
    const { factors, headToHead } = predictMatch(match, season, meetings);
    assert.equal(headToHead.meetings, 2);
    assert.equal(factors.find((f) => f.key === 'h2h').score, 1);
  });

  test('handles teams with no data at all (start of season) without NaN', () => {
    const result = predictMatch(fixture(50, 51, 0), []);
    const { homeWin, draw, awayWin } = result.probabilities;
    assert.equal(homeWin + draw + awayWin, 100);
    assert.ok(homeWin > awayWin, 'home advantage alone should tip it');
    assert.equal(result.confidence.level, 'low');
    assert.ok(!JSON.stringify(result).includes('NaN'));
  });

  test('returns a human-readable explanation and a disclaimer', () => {
    const result = predictMatch(match, season);
    assert.match(result.summary, /Team 1 win/);
    assert.match(result.disclaimer, /Not machine learning/);
    for (const f of result.factors) assert.ok(f.explanation.length > 10);
  });
});

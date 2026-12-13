// Exports golden outputs from the unchanged JavaScript code, for the Python parity tests.
//
//   node backend/tests/golden/generate_golden.mjs           writes the JSON files next to this script
//   node backend/tests/golden/generate_golden.mjs --check   fails if they differ from a fresh export
//
// Every expected value here is computed by the JavaScript modules in server/src. Functions the
// modules do not export (the random generator, the schedule, the explanation phrases, the
// rounding helper) are read from the module source text unchanged and evaluated as they are.
// All inputs are deterministic, fictional or synthetic: no database, network or real data.
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import {
  MODEL_CONSTANTS,
  WEIGHTS,
  predictMatch,
  toWholePercentages,
  poissonProbability,
  relativeDifference,
  scorelineProbabilities,
  leagueAverages,
  buildTeamProfile,
  summariseHeadToHead,
} from '../../../server/src/services/predictionEngine.js';
import { generateDevelopmentSeason } from '../../../server/src/services/devFixtures.js';
import { createRateLimiter } from '../../../server/src/services/providers/rateLimiter.js';

const SERVER = new URL('../../../server/src/services/', import.meta.url);
const OUT = new URL('./', import.meta.url);

// ---- Reading private helpers from the unchanged sources ----

function extractFunction(source, name) {
  const start = source.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`function ${name} not found`);
  let depth = 0;
  for (let i = source.indexOf('{', start); i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    if (source[i] === '}' && (depth -= 1) === 0) return source.slice(start, i + 1);
  }
  throw new Error(`function ${name} is not closed`);
}

function extractArrow(source, name) {
  const match = source.match(new RegExp(`^const ${name} = .*;$`, 'm'));
  if (!match) throw new Error(`const ${name} not found`);
  return match[0];
}

const evaluate = (code, name) => new Function(`${code}\nreturn ${name};`)();

const engineSource = await readFile(new URL('predictionEngine.js', SERVER), 'utf8');
const fixturesSource = await readFile(new URL('devFixtures.js', SERVER), 'utf8');
const seededRandom = evaluate(extractFunction(fixturesSource, 'seededRandom'), 'seededRandom');
const poissonSample = evaluate(extractFunction(fixturesSource, 'poissonSample'), 'poissonSample');
const buildRounds = evaluate(extractFunction(fixturesSource, 'buildRounds'), 'buildRounds');
const describeFactor = evaluate(extractFunction(engineSource, 'describeFactor'), 'describeFactor');
const engineRound = evaluate(extractArrow(engineSource, 'round'), 'round');

// JSON cannot hold -0, so signed zeros are written as {"negativeZero": true}.
const exactNumber = (value) => (Object.is(value, -0) ? { negativeZero: true } : value);

// ---- Synthetic matches ----

const day = (n, hour = 15) => new Date(Date.UTC(2026, 7, 1 + n, hour)).toISOString();
let nextId = 1;
function played(homeTeamId, awayTeamId, homeScore, awayScore, dayNumber, extra = {}) {
  return {
    id: nextId++,
    homeTeamId,
    awayTeamId,
    homeTeam: `Team ${homeTeamId}`,
    awayTeam: `Team ${awayTeamId}`,
    homeScore,
    awayScore,
    status: 'FT',
    kickoffAt: day(dayNumber),
    ...extra,
  };
}
const fixture = (homeTeamId, awayTeamId, dayNumber, extra = {}) =>
  played(homeTeamId, awayTeamId, null, null, dayNumber, { status: 'NS', ...extra });

// Rows of [home, away, homeScore, awayScore, day] become played matches.
const matchesFrom = (rows, extra = {}) => rows.map(([h, a, hs, as, d]) => played(h, a, hs, as, d, extra));

// The season from the JavaScript engine tests: team 1 strong, team 2 weak, 3 and 4 fillers.
const testSeason = matchesFrom([
  [1, 3, 3, 0, 1], [4, 2, 2, 0, 1], [3, 1, 0, 2, 8], [2, 4, 1, 1, 8],
  [1, 4, 4, 1, 15], [3, 2, 2, 0, 15], [4, 1, 1, 2, 22], [2, 3, 0, 1, 22],
]);

// A round robin between `teams` for `rounds` rounds, scored by a deterministic rule.
function roundRobin(teams, rounds, score, startDay = 1) {
  const matches = [];
  for (let r = 0; r < rounds; r += 1) {
    for (let i = 0; i < teams.length; i += 1) {
      for (let j = i + 1; j < teams.length; j += 1) {
        const [home, away] = (r + i + j) % 2 === 0 ? [teams[i], teams[j]] : [teams[j], teams[i]];
        const [hs, as] = score(home, away, r);
        matches.push(played(home, away, hs, as, startDay + r * 7));
      }
    }
  }
  return matches;
}

function predictionCases() {
  const cases = [];
  const add = (name, match, seasonMatches, headToHead) => cases.push({ name, match, seasonMatches, headToHead });

  // From the JavaScript tests.
  add('js tests: strong home team', fixture(1, 2, 30), testSeason, null);
  add('js tests: strong team away', fixture(2, 1, 30), testSeason, null);
  add('js tests: head-to-head used', fixture(1, 2, 30), testSeason, [played(1, 2, 2, 0, -300), played(2, 1, 0, 3, -200)]);
  add('js tests: no data at all', fixture(50, 51, 0), [], undefined);
  add('early in the season (future matches ignored)', fixture(1, 2, 10), testSeason, null);
  add('kickoff equal to a played match is excluded', fixture(1, 2, 22), testSeason, null);

  // Evenly matched, strong versus weak, extremes.
  const even = roundRobin([10, 11, 12, 13], 4, () => [1, 1]);
  add('evenly matched (every game 1-1)', fixture(10, 11, 40), even, null);
  const mismatch = roundRobin([20, 21, 22, 23], 6, (h, a) => (h === 20 ? [4, 0] : a === 20 ? [0, 3] : h === 21 || a === 21 ? [h === 21 ? 0 : 2, a === 21 ? 0 : 2] : [1, 1]));
  add('dominant home team v weakest team', fixture(20, 21, 50), mismatch, null);
  add('weakest team at home v dominant team', fixture(21, 20, 50), mismatch, null);
  add('mid-table pair', fixture(22, 23, 50), mismatch, null);
  const goalFest = roundRobin([30, 31, 32], 6, (h) => (h === 30 ? [10, 0] : [6, 5]));
  add('extreme attack: total goals clamped at the maximum', fixture(30, 31, 60), goalFest, null);
  const goalless = roundRobin([40, 41, 42], 6, () => [0, 0]);
  add('extreme defence: no goals, total clamped at the minimum', fixture(40, 41, 60), goalless, null);
  const lowDraws = roundRobin([43, 44, 45, 46], 4, (h, a, r) => (r % 2 ? [0, 0] : [1, 1]));
  add('low-scoring draws: a draw is the likely outcome', fixture(43, 44, 40), lowDraws, null);
  add('maximum head-to-head edge', fixture(30, 31, 60), goalFest, matchesFrom([[30, 31, 3, 0, -50], [31, 30, 0, 2, -40], [30, 31, 1, 0, -30]]));

  // Small samples and confidence boundaries.
  const sample = (n, homeScore, awayScore) => {
    const rows = [];
    for (let i = 0; i < n; i += 1) rows.push([60, 90 + i, homeScore, awayScore, i + 1], [91 + n + i, 61, homeScore, awayScore, i + 1]);
    return matchesFrom(rows);
  };
  for (const n of [1, 2, 3, 7, 8, 9]) add(`sample of ${n} matches each, home side strong`, fixture(60, 61, 30), sample(n, 3, 0), null);
  add('sample of 8 each, close teams (medium confidence)', fixture(60, 61, 30), sample(8, 1, 1), null);
  add('only the home team has played', fixture(60, 70, 30), sample(4, 2, 1), null);
  add('only the away team has played', fixture(70, 61, 30), sample(4, 2, 1), null);
  add('no team data but head-to-head exists', fixture(80, 81, 30), [], matchesFrom([[80, 81, 2, 1, 1]]));

  // Head-to-head handling.
  const h2hSeason = testSeason;
  const many = [];
  for (let i = 0; i < 12; i += 1) many.push(i % 3 === 0 ? [1, 2, 2, 0, -400 + i * 10] : i % 3 === 1 ? [2, 1, 1, 1, -400 + i * 10] : [2, 1, 3, 1, -400 + i * 10]);
  add('head-to-head: only the last 10 meetings count', fixture(1, 2, 30), h2hSeason, matchesFrom(many));
  add('head-to-head: empty list', fixture(1, 2, 30), h2hSeason, []);
  add('head-to-head: unfinished, unscored, other teams and future meetings ignored', fixture(1, 2, 30), h2hSeason, [
    played(1, 2, 1, 0, -10, { status: 'AET' }),
    played(2, 1, 2, 2, -20, { status: 'PEN' }),
    played(1, 2, null, null, -30),
    played(1, 2, 2, 0, -35, { status: 'NS' }),
    played(1, 2, 2, 0, -36, { status: 'PST' }),
    played(1, 3, 5, 0, -40),
    played(2, 1, 4, 0, 31),
    played(2, 1, 4, 0, 30),
  ]);
  add('head-to-head: equal kickoffs keep their order', fixture(1, 2, 30), h2hSeason, matchesFrom([[1, 2, 1, 0, -5], [2, 1, 1, 0, -5], [1, 2, 0, 0, -5]]));

  // Statuses, scores and dates.
  add('AET and PEN results count, other statuses do not', fixture(1, 2, 30), [
    ...testSeason,
    played(1, 4, 1, 1, 25, { status: 'AET' }),
    played(2, 3, 0, 0, 25, { status: 'PEN' }),
    played(1, 3, 9, 0, 26, { status: 'CANC' }),
    played(2, 4, null, 2, 26),
    played(1, 2, 0, 9, 40),
  ], null);
  add('matches at the same kickoff keep their order in form', fixture(1, 2, 30), [
    ...testSeason,
    played(1, 5, 0, 1, 25), played(6, 1, 0, 0, 25), played(1, 7, 2, 0, 25),
  ], null);
  add('fractional scores', fixture(1, 2, 30), matchesFrom([[1, 3, 1.5, 0.5, 1], [2, 4, 0.25, 2, 1], [3, 2, 1, 1.75, 8]]), null);
  add('string team ids', { ...fixture(1, 2, 30), homeTeamId: 'north', awayTeamId: 'south' },
    matchesFrom([[1, 3, 2, 1, 1]]).map((m) => ({ ...m, homeTeamId: 'north' })).concat(matchesFrom([[4, 2, 0, 3, 2]]).map((m) => ({ ...m, awayTeamId: 'south' }))), null);
  add('kickoff time formats', fixture(1, 2, 30), [
    { ...testSeason[0], kickoffAt: '2026-08-02T15:00:00Z' },
    { ...testSeason[1], kickoffAt: '2026-08-02T17:00:00+02:00' },
    { ...testSeason[2], kickoffAt: '2026-08-09' },
    { ...testSeason[3], kickoffAt: '2026-08-09T15:00Z' },
    { ...testSeason[4], kickoffAt: '2026-08-16T15:00:00.123456Z' },
    { ...testSeason[5], kickoffAt: 'not a date' },
    { ...testSeason[6], kickoffAt: '' },
    { ...testSeason[7], kickoffAt: null },
  ], null);

  // Names and fields copied into the output.
  const withNames = (m, home, away) => ({ ...m, homeTeam: home, awayTeam: away });
  add('whitespace in team names', withNames(fixture(1, 2, 30), 'North  Bridge\u00a0FC ', '\ufeffSouth\u2003Vale\u001cTown'), testSeason, null);
  add('missing team names', (({ homeTeam, awayTeam, ...rest }) => rest)(fixture(1, 2, 30)), testSeason, null);
  add('logos and competition copied, missing ones left out', fixture(1, 2, 30), testSeason.map((m, i) => (i % 2 ? m : { ...m, homeTeamLogo: `https://example.test/${m.homeTeamId}.png`, awayTeamLogo: null, competition: 'Test League' })),
    matchesFrom([[1, 2, 2, 0, -300]], { competition: 'Test League' }));
  return cases;
}

// ---- The fictional season, as the fixtures provider uses it ----

const SEASON = 2025;
const SEASON_COMPLETE = new Date(Date.UTC(2026, 6, 1));
// Matches get database ids in Express; the external id stands in for them here.
const fictionalSeason = () => generateDevelopmentSeason(SEASON, SEASON_COMPLETE).map((m) => ({ id: m.externalMatchId, ...m, provider: 'fixtures' }));

function seasonPredictions() {
  const season = fictionalSeason();
  // With the fixtures provider, head-to-head meetings come from the generated season itself.
  return season.map((match) => {
    const p = predictMatch(match, season, season);
    return [
      match.id,
      p.probabilities.homeWin, p.probabilities.draw, p.probabilities.awayWin,
      p.expectedGoals.home, p.expectedGoals.away,
      p.predictedScore.home, p.predictedScore.away,
      p.likelyOutcome, p.edge, p.confidence.level,
      p.factors.map((f) => [f.score, f.appliedWeight, f.contribution]),
      p.teams.home.matchesPlayed, p.teams.away.matchesPlayed, p.headToHead.meetings, p.league.goalsPerTeam,
      p.summary,
    ];
  });
}

// Full outputs for a few fixtures across the season.
function seasonDetailCases() {
  const season = fictionalSeason();
  return [0, 1, 19, 40, 95, 190, 191, 300, 379].map((index) => ({
    name: `fictional season ${SEASON}, match ${season[index].externalMatchId} (${season[index].round})`,
    match: season[index],
    seasonMatches: null, // the test regenerates the season (checked against fixtures.json)
    headToHead: 'season',
    expected: predictMatch(season[index], season, season),
  }));
}

// ---- Rate limiter scripts ----

function runLimiterScript({ limit, windowMs, steps }) {
  let time = 1_000_000;
  const limiter = createRateLimiter({ limit, windowMs, now: () => time });
  return steps.map(([op, arg]) => {
    if (op === 'advance') { time += arg; return null; }
    if (op === 'tryAcquire') return arg === undefined ? limiter.tryAcquire() : limiter.tryAcquire({ reserve: arg });
    if (op === 'retryAfterSeconds') return limiter.retryAfterSeconds();
    if (op === 'updateFromProvider') return limiter.updateFromProvider(arg) ?? null;
    if (op === 'blockFor') return limiter.blockFor(arg) ?? null;
    if (op === 'snapshot') return limiter.snapshot();
    if (op === 'reset') return limiter.reset() ?? null;
    throw new Error(`unknown step ${op}`);
  });
}

function limiterScripts() {
  const scripts = [
    { name: 'js tests: limit then slide', limit: 10, steps: [...Array(10).fill(['tryAcquire']), ['tryAcquire'], ['retryAfterSeconds'], ['advance', 60_000], ['tryAcquire']] },
    { name: 'js tests: reserve', limit: 10, steps: [...Array(8).fill(['tryAcquire', 2]), ['tryAcquire', 2], ['tryAcquire'], ['tryAcquire'], ['tryAcquire']] },
    { name: 'js tests: provider headers', limit: 10, steps: [['tryAcquire'], ['updateFromProvider', { remaining: 0, resetSeconds: 30 }], ['tryAcquire'], ['snapshot'], ['advance', 30_000], ['tryAcquire'], ['advance', 30_000], ['tryAcquire']] },
    { name: 'js tests: blockFor', limit: 10, steps: [['blockFor', 45], ['tryAcquire'], ['retryAfterSeconds'], ['advance', 45_000], ['tryAcquire']] },
    { name: 'window edges and fractional times', limit: 2, windowMs: 1000, steps: [['tryAcquire'], ['advance', 999], ['tryAcquire'], ['tryAcquire'], ['retryAfterSeconds'], ['advance', 1], ['snapshot'], ['tryAcquire'], ['advance', 0.5], ['blockFor', 0.0004], ['snapshot'], ['retryAfterSeconds'], ['reset'], ['snapshot']] },
    { name: 'provider values that are ignored', limit: 3, steps: [['updateFromProvider', { remaining: null, resetSeconds: 30 }], ['updateFromProvider', { remaining: 2, resetSeconds: 30 }], ['snapshot'], ['updateFromProvider', {}], ['updateFromProvider'], ['updateFromProvider', { remaining: 0, resetSeconds: 0 }], ['snapshot'], ['updateFromProvider', { remaining: 0, resetSeconds: -5 }], ['tryAcquire'], ['tryAcquire'], ['updateFromProvider', { remaining: 0, resetSeconds: 1.5 }], ['snapshot'], ['retryAfterSeconds']] },
    { name: 'reserve larger than the limit', limit: 2, steps: [['tryAcquire', 5], ['tryAcquire', 5], ['tryAcquire', 1], ['snapshot']] },
  ];
  // Random scripts from a seeded generator, so the sequences are fixed.
  const random = seededRandom(372);
  const pick = (values) => values[Math.floor(random() * values.length)];
  for (let n = 0; n < 6; n += 1) {
    const steps = [];
    for (let i = 0; i < 150; i += 1) {
      const r = random();
      if (r < 0.45) steps.push(['tryAcquire', pick([undefined, 0, 1, 2, 3])]);
      else if (r < 0.65) steps.push(['advance', pick([0, 1, 250, 999, 1000, 5000, 29_999, 30_000, 60_000, 61_000])]);
      else if (r < 0.75) steps.push(['updateFromProvider', { remaining: pick([null, 0, 1, 2, 5, 9]), resetSeconds: pick([null, 0, 1, 12, 30, 61]) }]);
      else if (r < 0.8) steps.push(['blockFor', pick([0, 1, 7, 45, 60])]);
      else if (r < 0.88) steps.push(['retryAfterSeconds']);
      else if (r < 0.98) steps.push(['snapshot']);
      else steps.push(['reset']);
    }
    scripts.push({ name: `seeded random script ${n + 1}`, limit: pick([1, 2, 3, 10]), windowMs: pick([undefined, 60_000, 10_000]), steps });
  }
  return scripts.map((script) => ({ ...script, expected: runLimiterScript(script) }));
}

// ---- Fixtures ----

function compactSeason(matches) {
  const fields = Object.keys(matches[0]);
  const varying = ['externalMatchId', 'round', 'homeTeamId', 'awayTeamId', 'kickoffAt', 'status', 'homeScore', 'awayScore'];
  const constant = Object.fromEntries(fields.filter((f) => !varying.includes(f) && !['venue', 'homeTeam', 'awayTeam'].includes(f)).map((f) => [f, matches[0][f]]));
  const teams = {};
  for (const m of matches) {
    teams[m.homeTeamId] = { name: m.homeTeam, venue: m.venue };
    teams[m.awayTeamId] = { ...teams[m.awayTeamId], name: m.awayTeam };
  }
  return { fields, constant, teams, rows: matches.map((m) => varying.map((f) => m[f])), varying };
}

function fixturesGolden() {
  const iso = (ms) => new Date(ms).toISOString();
  const boundary = Date.parse('2025-08-16T14:00:00.000Z'); // the first kickoff plus two hours
  const statusVariants = [
    ['before the season', Date.UTC(2025, 6, 1)],
    ['exactly two hours after the first kickoff', boundary],
    ['one millisecond later', boundary + 1],
    ['mid-season', Date.UTC(2025, 11, 1, 12)],
  ].map(([name, now]) => ({
    name,
    season: SEASON,
    now: iso(now),
    statuses: generateDevelopmentSeason(SEASON, new Date(now)).map((m) => (m.status === 'FT' ? 'F' : 'N')).join(''),
  }));
  const far = new Date(Date.UTC(9999, 0, 1));
  const otherSeasons = [1, 25, 100, 2024, 2026, 2100, 9998].map((season) => {
    const matches = generateDevelopmentSeason(season, far);
    return {
      season,
      firstKickoff: matches[0].kickoffAt,
      lastKickoff: matches.at(-1).kickoffAt,
      scores: matches.map((m) => `${m.homeScore}-${m.awayScore}`).join(','),
    };
  });
  return {
    complete: { season: SEASON, now: SEASON_COMPLETE.toISOString(), ...compactSeason(generateDevelopmentSeason(SEASON, SEASON_COMPLETE)) },
    statusVariants,
    otherSeasons,
    rounds: { 4: buildRounds(4), 6: buildRounds(6), 20: buildRounds(20) },
    mulberry32: [0, 1, 372, SEASON * 7919, 2 ** 32 - 1, 2 ** 32 + 5, -1, -7919, 2 ** 53].map((seed) => {
      const random = seededRandom(seed);
      return { seed, values: Array.from({ length: 12 }, random) };
    }),
    poissonSamples: (() => {
      const random = seededRandom(42);
      return [0, 0.3, 1.45, 3, 7.5].map((lambda) => ({ lambda, samples: Array.from({ length: 25 }, () => poissonSample(lambda, random)) }));
    })(),
  };
}

// ---- Helpers and JavaScript semantics ----

function helpersGolden() {
  const h2hMeetings = matchesFrom([[1, 2, 2, 0, 1], [2, 1, 1, 1, 5], [2, 1, 3, 1, 9]]);
  const lambdas = [0, -1, 1e-9, 0.25, 1, 1.3, 1.5, 2.4, 3.84, 4.8, 10];
  const xgPairs = [[1.3, 1.3], [0.18, 1.02], [4.08, 0.72], [2.4, 2.4], [0.6, 0.6], [3.84, 0.96], [0.96, 3.84], [1.2 * 0.5, 1.2 * 0.5], [4.8 * 0.85, 4.8 * 0.15]];
  const fractionSets = [
    [1 / 3, 1 / 3, 1 / 3], [0.455, 0.275, 0.27], [0.999, 0.0005, 0.0005], [0, 0, 1], [0.285, 0.285, 0.43], [0.5, 0.5, 0],
    [0.125, 0.375, 0.5], [0.335, 0.335, 0.33], [0.1 + 0.2, 0.3, 0.4], [0.07, 0.57, 0.36], [0.29, 0.29, 0.42], [0.58, 0.14, 0.28],
    [0.565, 0.005, 0.43], [0.2, 0.2, 0.2, 0.2, 0.2], [0.3333, 0.3333, 0.3334], [0.996, 0.002, 0.002],
  ];
  const roundInputs = [0.5, 1.5, 2.5, -0.5, -1.5, -2.5, -0.4, -0, 0, 0.49999999999999994, -0.49999999999999994, 1.005 * 100, 2.675 * 100, 0.285 * 100, 4503599627370495.5, -4503599627370495.5, 2 ** 53 + 2, 0.1 + 0.2, -1e-300, 1e-300];
  const roundToPlaces = [[1.005, 2], [2.675, 2], [-0.0004, 3], [-0.0005, 3], [0.0005, 3], [1.0049999999999999, 2], [0.125, 2], [0.135, 2], [-0.125, 2], [0.3885, 3], [-0.3885, 3], [1, 2], [0, 3], [-0, 3]];
  const dates = ['2026-08-01T15:00:00.000Z', '2026-08-01T15:00:00Z', '2026-08-01T17:00:00+02:00', '2026-08-01', '2026-08-01T15:00Z', '2026-08-01T15:00:00.123456Z', '2024-02-29T23:59:59.999Z', 'not a date', '', '2026-13-01T00:00:00Z'];
  const isoTimes = [0, 1, Date.UTC(2025, 7, 16, 12), Date.UTC(1925, 7, 15, 15), Date.parse('0100-08-21T15:00:00Z'), Date.UTC(2024, 1, 29, 23, 59, 59, 999), Date.UTC(9998, 11, 31, 23, 59, 59, 999)];
  const describeScores = [-1, -0.401, -0.4, -0.151, -0.15, -0.05, -0.049, -0, 0, 0.04, 0.049, 0.05, 0.051, 0.15, 0.151, 0.4, 0.401, 1];
  return {
    weights: WEIGHTS,
    modelConstants: MODEL_CONSTANTS,
    poisson: lambdas.map((lambda) => ({ lambda, values: Array.from({ length: 13 }, (_, k) => poissonProbability(k, lambda)) })),
    relativeDifference: [[0, 0], [2, 0], [0, 2], [3, 1], [1, 3], [-1, 0.5], [1e308, 1e308], [0.1, 0.2], [5, -1], [-3, -1], [Number.NaN, 1]]
      .map(([a, b]) => ({ a: Number.isNaN(a) ? 'NaN' : a, b, value: exactNumber(relativeDifference(a, b)) })),
    scorelines: xgPairs.map(([home, away]) => ({ home, away, value: scorelineProbabilities(home, away) })),
    wholePercentages: fractionSets.map((fractions) => ({ fractions, value: toWholePercentages(fractions) })),
    mathRound: roundInputs.map((x) => ({ x: exactNumber(x), value: exactNumber(Math.round(x)) })),
    roundToPlaces: roundToPlaces.map(([x, places]) => ({ x: exactNumber(x), places, value: exactNumber(engineRound(x, places)) })),
    dateParsing: [...dates.map((input) => ({ input, value: Number.isNaN(new Date(input).getTime()) ? 'NaN' : new Date(input).getTime() })), { input: null, value: new Date(null).getTime() }],
    isoStrings: isoTimes.map((ms) => ({ ms, value: new Date(ms).toISOString() })),
    describeFactor: ['form', 'attack', 'defence', 'home', 'h2h'].flatMap((key) =>
      describeScores.map((score) => ({ key, score: exactNumber(score), value: describeFactor(key, score, 'Home  Side', 'Away\u00a0Side') }))),
    testSeason,
    leagueAverages: [[[], 0], [testSeason, Date.parse(day(30))], [testSeason, Date.parse(day(8))]]
      .map(([matches, before]) => ({ useTestSeason: matches.length > 0, before, value: leagueAverages(matches, before) })),
    teamProfiles: [1, 2, 99].map((teamId) => {
      const before = Date.parse(day(30));
      return { teamId, before, value: buildTeamProfile(teamId, testSeason, before, leagueAverages(testSeason, before)) };
    }),
    headToHead: [h2hMeetings, null].map((meetings) => ({ meetings, value: summariseHeadToHead(meetings, 1, 2) })),
  };
}

// ---- Writing ----

// One case per line keeps the files reviewable and their diffs readable.
const lines = (items) => `[\n${items.map((item) => JSON.stringify(item)).join(',\n')}\n]\n`;

// Match lists used by several cases are stored once, under "inputs", and named by the cases.
function shareInputs(cases) {
  const inputs = {};
  const names = new Map();
  const ref = (list) => {
    if (!Array.isArray(list)) return list;
    const key = JSON.stringify(list);
    if (!names.has(key)) {
      names.set(key, `matches-${names.size + 1}`);
      inputs[names.get(key)] = list;
    }
    return names.get(key);
  };
  const shared = cases.map((c) => ({ ...c, seasonMatches: ref(c.seasonMatches), headToHead: ref(c.headToHead) }));
  return { inputs, cases: shared };
}

function build() {
  // JSON round trip, so the expected values are computed from exactly the inputs Python reads.
  const cases = JSON.parse(JSON.stringify(predictionCases())).map((c) => ({
    ...c,
    expected: predictMatch(c.match, c.seasonMatches, c.headToHead),
  }));
  const { inputs, cases: shared } = shareInputs([...cases, ...seasonDetailCases()]);
  const inputLines = Object.entries(inputs).map(([name, list]) => `${JSON.stringify(name)}: ${JSON.stringify(list)}`);
  return {
    'prediction_cases.json': `{\n"inputs": {\n${inputLines.join(',\n')}\n},\n"cases": ${lines(shared).trimEnd()}\n}\n`,
    'season_predictions.json': lines(seasonPredictions()),
    'helpers.json': `${JSON.stringify(helpersGolden(), null, 1)}\n`,
    'fixtures.json': `${JSON.stringify(fixturesGolden())}\n`,
    'rate_limiter.json': lines(limiterScripts()),
  };
}

const check = process.argv.includes('--check');
let stale = 0;
for (const [file, content] of Object.entries(build())) {
  const path = fileURLToPath(new URL(file, OUT));
  if (check) {
    const current = await readFile(path, 'utf8').catch(() => null);
    if (current !== content) {
      console.error(`${file} is out of date: run node backend/tests/golden/generate_golden.mjs`);
      stale += 1;
    }
  } else {
    await writeFile(path, content);
    console.log(`wrote ${file} (${Math.round(content.length / 1024)} KB)`);
  }
}
if (check) {
  if (stale) process.exit(1);
  console.log('golden files match the JavaScript output');
}

/**
 * Against the Odds — statistical prediction engine.
 *
 * A transparent, deterministic heuristic model. It is NOT machine learning.
 * Same inputs always give the same outputs, so every number can be tested
 * and explained.
 *
 * HOW IT WORKS (four steps)
 * -------------------------
 * 1. Team profiles. For each team we look only at its finished matches that
 *    kicked off BEFORE the match being predicted (no peeking at the future):
 *      - form:     points per game over the last 5 matches (win 3, draw 1)
 *      - attack:   goals scored per game
 *      - defence:  goals conceded per game
 *    Small samples are "shrunk" towards the league average (a Bayesian-style
 *    prior worth PRIOR_GAMES matches), so a team with one 5-0 win is not
 *    treated as unbeatable, and a team with 0 games never divides by zero.
 *
 * 2. Factor scores. Each factor becomes a number from -1 (strongly favours the
 *    away team) to +1 (strongly favours the home team):
 *      form      (ppgHome - ppgAway) / 3
 *      attack    (gfHome - gfAway) / (gfHome + gfAway)
 *      defence   (gaAway - gaHome) / (gaHome + gaAway)
 *      home      +1 (the home side always gets this)
 *      h2h       (homeWins - awayWins) / meetings     (last 10 meetings)
 *    The weighted average of these is the "edge" (-1..+1). If a factor has no
 *    data (usually head-to-head), its weight is shared among the others.
 *
 * 3. Expected goals. Expected total goals in the match come from both teams'
 *    attack and defence rates. The edge decides how that total is split:
 *      homeShare = 0.5 + EDGE_TO_SHARE * edge
 *      xG home = total * homeShare,  xG away = total * (1 - homeShare)
 *
 * 4. Probabilities. Goals are modelled as independent Poisson variables
 *    (a standard football-statistics assumption). We sum the probability of
 *    every scoreline from 0-0 to 10-10 into home win / draw / away win and
 *    normalise so they total exactly 100%. The predicted score is the most
 *    likely scoreline within the most likely outcome.
 */

export const WEIGHTS = Object.freeze({
  form: 0.35,
  attack: 0.25,
  defence: 0.2,
  home: 0.1,
  h2h: 0.1,
});

export const MODEL_CONSTANTS = Object.freeze({
  FORM_WINDOW: 5, // matches used for recent form
  PRIOR_GAMES: 3, // strength of the pull towards league average
  H2H_WINDOW: 10, // most recent meetings considered
  EDGE_TO_SHARE: 0.3, // how strongly the edge shifts expected goals
  MIN_TOTAL_GOALS: 1.2,
  MAX_TOTAL_GOALS: 4.8,
  MAX_GOALS_GRID: 10,
  DEFAULT_GOALS_PER_TEAM: 1.4, // used when a league has no finished matches yet
  DEFAULT_POINTS_PER_GAME: 1.37,
});

const FINISHED_STATUSES = new Set(['FT', 'AET', 'PEN']);

export const isFinished = (match) =>
  FINISHED_STATUSES.has(match.status) && Number.isFinite(match.homeScore) && Number.isFinite(match.awayScore);

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const round = (value, decimals = 2) => Math.round(value * 10 ** decimals) / 10 ** decimals;
const kickoffTime = (match) => new Date(match.kickoffAt).getTime();

/** Safe ratio-difference in [-1, 1]: (a - b) / (a + b), or 0 when both are 0. */
export function relativeDifference(a, b) {
  const total = a + b;
  if (!Number.isFinite(total) || total <= 0) return 0;
  return clamp((a - b) / total, -1, 1);
}

/** Poisson probability of exactly k events when the average is lambda. */
export function poissonProbability(k, lambda) {
  if (lambda <= 0) return k === 0 ? 1 : 0;
  let factorial = 1;
  for (let i = 2; i <= k; i += 1) factorial *= i;
  return (Math.exp(-lambda) * lambda ** k) / factorial;
}

/**
 * Converts fractions to whole percentages that always add up to exactly 100
 * (largest remainder method), e.g. [0.333, 0.333, 0.334] -> [33, 33, 34].
 */
export function toWholePercentages(fractions) {
  const raw = fractions.map((f) => f * 100);
  const floored = raw.map(Math.floor);
  let remaining = 100 - floored.reduce((sum, v) => sum + v, 0);
  const order = raw
    .map((value, index) => ({ index, remainder: value - Math.floor(value) }))
    .sort((a, b) => b.remainder - a.remainder || a.index - b.index);
  for (const { index } of order) {
    if (remaining <= 0) break;
    floored[index] += 1;
    remaining -= 1;
  }
  return floored;
}

/** Average goals per team per match across all finished league matches before `before`. */
export function leagueAverages(matches, before) {
  const finished = matches.filter((m) => isFinished(m) && kickoffTime(m) < before);
  if (finished.length === 0) {
    return {
      goalsPerTeam: MODEL_CONSTANTS.DEFAULT_GOALS_PER_TEAM,
      pointsPerGame: MODEL_CONSTANTS.DEFAULT_POINTS_PER_GAME,
      sampleSize: 0,
    };
  }
  let goals = 0;
  let points = 0;
  for (const m of finished) {
    goals += m.homeScore + m.awayScore;
    points += m.homeScore === m.awayScore ? 2 : 3; // a draw hands out 2 points, a win 3
  }
  return {
    goalsPerTeam: goals / (finished.length * 2),
    pointsPerGame: points / (finished.length * 2),
    sampleSize: finished.length,
  };
}

/** Builds one team's statistical profile from its finished matches before the kickoff time. */
export function buildTeamProfile(teamId, matches, before, league) {
  const played = matches
    .filter((m) => isFinished(m) && kickoffTime(m) < before && (m.homeTeamId === teamId || m.awayTeamId === teamId))
    .sort((a, b) => kickoffTime(b) - kickoffTime(a)); // newest first

  let goalsFor = 0;
  let goalsAgainst = 0;
  const results = [];

  for (const m of played) {
    const isHome = m.homeTeamId === teamId;
    const scored = isHome ? m.homeScore : m.awayScore;
    const conceded = isHome ? m.awayScore : m.homeScore;
    goalsFor += scored;
    goalsAgainst += conceded;
    results.push({
      matchId: m.id,
      opponent: isHome ? m.awayTeam : m.homeTeam,
      opponentLogo: isHome ? m.awayTeamLogo : m.homeTeamLogo,
      venue: isHome ? 'H' : 'A',
      scored,
      conceded,
      result: scored > conceded ? 'W' : scored === conceded ? 'D' : 'L',
      kickoffAt: m.kickoffAt,
    });
  }

  const recent = results.slice(0, MODEL_CONSTANTS.FORM_WINDOW);
  const recentPoints = recent.reduce((sum, r) => sum + (r.result === 'W' ? 3 : r.result === 'D' ? 1 : 0), 0);
  const k = MODEL_CONSTANTS.PRIOR_GAMES;

  return {
    teamId,
    matchesPlayed: played.length,
    wins: results.filter((r) => r.result === 'W').length,
    draws: results.filter((r) => r.result === 'D').length,
    losses: results.filter((r) => r.result === 'L').length,
    goalsFor,
    goalsAgainst,
    // Raw per-game numbers (null when there is no data) for display...
    goalsForPerGame: played.length ? round(goalsFor / played.length) : null,
    goalsAgainstPerGame: played.length ? round(goalsAgainst / played.length) : null,
    recentPointsPerGame: recent.length ? round(recentPoints / recent.length) : null,
    // ...and shrunk values (never null, never divide by zero) for the model.
    adjusted: {
      goalsForPerGame: (goalsFor + league.goalsPerTeam * k) / (played.length + k),
      goalsAgainstPerGame: (goalsAgainst + league.goalsPerTeam * k) / (played.length + k),
      recentPointsPerGame: (recentPoints + league.pointsPerGame * k) / (recent.length + k),
    },
    form: recent.map((r) => r.result), // newest first, e.g. ['W','D','L','W','W']
    recentMatches: recent,
  };
}

/** Summarises head-to-head meetings from the home team's point of view. */
export function summariseHeadToHead(meetings, homeTeamId, awayTeamId) {
  const relevant = (meetings || [])
    .filter(
      (m) =>
        isFinished(m) &&
        ((m.homeTeamId === homeTeamId && m.awayTeamId === awayTeamId) ||
          (m.homeTeamId === awayTeamId && m.awayTeamId === homeTeamId)),
    )
    .sort((a, b) => kickoffTime(b) - kickoffTime(a))
    .slice(0, MODEL_CONSTANTS.H2H_WINDOW);

  let homeWins = 0;
  let awayWins = 0;
  let draws = 0;
  for (const m of relevant) {
    const homeSideGoals = m.homeTeamId === homeTeamId ? m.homeScore : m.awayScore;
    const awaySideGoals = m.homeTeamId === homeTeamId ? m.awayScore : m.homeScore;
    if (homeSideGoals > awaySideGoals) homeWins += 1;
    else if (homeSideGoals < awaySideGoals) awayWins += 1;
    else draws += 1;
  }

  return {
    meetings: relevant.length,
    homeWins,
    awayWins,
    draws,
    recent: relevant.map((m) => ({
      kickoffAt: m.kickoffAt,
      homeTeam: m.homeTeam,
      awayTeam: m.awayTeam,
      homeScore: m.homeScore,
      awayScore: m.awayScore,
      competition: m.competition,
    })),
  };
}

/** Turns two expected-goal values into outcome probabilities and a predicted score. */
export function scorelineProbabilities(homeXg, awayXg) {
  const max = MODEL_CONSTANTS.MAX_GOALS_GRID;
  let home = 0;
  let draw = 0;
  let away = 0;
  const best = { HOME: null, DRAW: null, AWAY: null };

  for (let h = 0; h <= max; h += 1) {
    for (let a = 0; a <= max; a += 1) {
      const p = poissonProbability(h, homeXg) * poissonProbability(a, awayXg);
      const outcome = h > a ? 'HOME' : h === a ? 'DRAW' : 'AWAY';
      if (outcome === 'HOME') home += p;
      else if (outcome === 'DRAW') draw += p;
      else away += p;
      if (!best[outcome] || p > best[outcome].probability) best[outcome] = { home: h, away: a, probability: p };
    }
  }

  // The grid stops at 10 goals, so rescale to make the three outcomes sum to 1.
  const total = home + draw + away;
  return { home: home / total, draw: draw / total, away: away / total, bestScoreByOutcome: best, gridTotal: total };
}

function describeFactor(key, score, homeName, awayName) {
  const favoured = score > 0 ? homeName : awayName;
  const strength = Math.abs(score);
  if (key === 'home') return `${homeName} play at home, which historically adds a small edge.`;
  if (strength < 0.05) {
    const labels = { form: 'Recent form', attack: 'Attacking output', defence: 'Defensive records', h2h: 'Head-to-head history' };
    return `${labels[key]} is evenly matched.`;
  }
  const degree = strength > 0.4 ? 'clearly' : strength > 0.15 ? '' : 'slightly';
  const phrases = {
    form: `${favoured} ${degree} have the better recent form.`,
    attack: `${favoured} ${degree} score more goals per game.`,
    defence: `${favoured} ${degree} concede fewer goals per game.`,
    h2h: `${favoured} ${degree} have the better record in recent meetings.`,
  };
  return phrases[key].replace(/\s+/g, ' ');
}

function confidenceLevel(homeProfile, awayProfile, topProbability) {
  const sample = Math.min(homeProfile.matchesPlayed, awayProfile.matchesPlayed);
  if (sample < 3) return { level: 'low', reason: 'Fewer than 3 matches of data for at least one team.' };
  if (sample >= 8 && topProbability >= 0.5) return { level: 'high', reason: 'Good sample size and a clear favourite.' };
  return { level: 'medium', reason: 'Reasonable data, but the outcome is fairly open.' };
}

/**
 * Main entry point.
 * @param {object} match           The fixture to predict (needs team ids/names and kickoffAt).
 * @param {object[]} seasonMatches All league fixtures we know about (used for form/attack/defence).
 * @param {object[]|null} headToHeadMatches Past meetings between the two teams (null if unavailable).
 */
export function predictMatch(match, seasonMatches, headToHeadMatches = null) {
  const before = kickoffTime(match);
  const league = leagueAverages(seasonMatches, before);
  const home = buildTeamProfile(match.homeTeamId, seasonMatches, before, league);
  const away = buildTeamProfile(match.awayTeamId, seasonMatches, before, league);
  const h2h = summariseHeadToHead(
    (headToHeadMatches || []).filter((m) => kickoffTime(m) < before),
    match.homeTeamId,
    match.awayTeamId,
  );

  // Step 2: factor scores in [-1, 1] from the home team's perspective.
  const hasTeamData = home.matchesPlayed > 0 && away.matchesPlayed > 0;
  const factors = [
    {
      key: 'form',
      label: 'Recent form',
      available: hasTeamData,
      score: (home.adjusted.recentPointsPerGame - away.adjusted.recentPointsPerGame) / 3,
      homeValue: home.recentPointsPerGame,
      awayValue: away.recentPointsPerGame,
      unit: 'pts / game (last 5)',
    },
    {
      key: 'attack',
      label: 'Attack',
      available: hasTeamData,
      score: relativeDifference(home.adjusted.goalsForPerGame, away.adjusted.goalsForPerGame),
      homeValue: home.goalsForPerGame,
      awayValue: away.goalsForPerGame,
      unit: 'goals scored / game',
    },
    {
      key: 'defence',
      label: 'Defence',
      available: hasTeamData,
      score: relativeDifference(away.adjusted.goalsAgainstPerGame, home.adjusted.goalsAgainstPerGame),
      homeValue: home.goalsAgainstPerGame,
      awayValue: away.goalsAgainstPerGame,
      unit: 'goals conceded / game',
    },
    { key: 'home', label: 'Home advantage', available: true, score: 1, homeValue: null, awayValue: null, unit: '' },
    {
      key: 'h2h',
      label: 'Head-to-head',
      available: h2h.meetings > 0,
      score: h2h.meetings > 0 ? (h2h.homeWins - h2h.awayWins) / h2h.meetings : 0,
      homeValue: h2h.homeWins,
      awayValue: h2h.awayWins,
      unit: `wins in last ${h2h.meetings} meetings`,
    },
  ];

  // Redistribute weight from unavailable factors so used weights still sum to 1.
  const availableWeight = factors.filter((f) => f.available).reduce((sum, f) => sum + WEIGHTS[f.key], 0);
  let edge = 0;
  for (const f of factors) {
    f.score = round(clamp(f.score, -1, 1), 3);
    f.baseWeight = WEIGHTS[f.key];
    f.appliedWeight = f.available ? round(WEIGHTS[f.key] / availableWeight, 3) : 0;
    f.contribution = round(f.score * (f.available ? WEIGHTS[f.key] / availableWeight : 0), 3);
    f.explanation = f.available
      ? describeFactor(f.key, f.score, match.homeTeam, match.awayTeam)
      : `${f.label} data is not available, so its weight was shared among the other factors.`;
    edge += f.contribution;
  }
  edge = clamp(edge, -1, 1);

  // Step 3: expected goals.
  const homeExpected = (home.adjusted.goalsForPerGame + away.adjusted.goalsAgainstPerGame) / 2;
  const awayExpected = (away.adjusted.goalsForPerGame + home.adjusted.goalsAgainstPerGame) / 2;
  const totalGoals = clamp(homeExpected + awayExpected, MODEL_CONSTANTS.MIN_TOTAL_GOALS, MODEL_CONSTANTS.MAX_TOTAL_GOALS);
  const homeShare = clamp(0.5 + MODEL_CONSTANTS.EDGE_TO_SHARE * edge, 0.15, 0.85);
  const homeXg = totalGoals * homeShare;
  const awayXg = totalGoals * (1 - homeShare);

  // Step 4: probabilities.
  const probs = scorelineProbabilities(homeXg, awayXg);
  const [homeWin, draw, awayWin] = toWholePercentages([probs.home, probs.draw, probs.away]);
  const ordered = [
    { outcome: 'HOME', p: probs.home },
    { outcome: 'DRAW', p: probs.draw },
    { outcome: 'AWAY', p: probs.away },
  ].sort((a, b) => b.p - a.p);
  const likelyOutcome = ordered[0].outcome;
  const predictedScore = probs.bestScoreByOutcome[likelyOutcome];
  const confidence = confidenceLevel(home, away, ordered[0].p);

  const outcomeText = {
    HOME: `${match.homeTeam} win`,
    DRAW: 'a draw',
    AWAY: `${match.awayTeam} win`,
  }[likelyOutcome];

  const strongest = factors
    .filter((f) => f.available && f.key !== 'home')
    .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution))[0];

  const summary = hasTeamData
    ? `The model leans towards ${outcomeText} (${Math.round(ordered[0].p * 100)}%). ` +
      (strongest ? `The biggest single factor is ${strongest.label.toLowerCase()}: ${strongest.explanation}` : '')
    : `Neither team has played enough matches this season, so this estimate relies on league averages and home advantage.`;

  return {
    probabilities: { homeWin, draw, awayWin },
    expectedGoals: { home: round(homeXg), away: round(awayXg) },
    predictedScore: { home: predictedScore.home, away: predictedScore.away },
    likelyOutcome,
    edge: round(edge, 3),
    confidence,
    factors,
    summary: summary.trim(),
    teams: { home, away },
    headToHead: h2h,
    league: { goalsPerTeam: round(league.goalsPerTeam), matchesSampled: league.sampleSize },
    disclaimer:
      'Statistical estimate from a transparent weighted formula and a Poisson goal model. Not machine learning, and not betting advice.',
  };
}

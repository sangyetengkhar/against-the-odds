/**
 * DEVELOPMENT FIXTURES — NOT REAL FOOTBALL DATA.
 *
 * Used only when no FOOTBALL_API_KEY is configured, so the app can be built
 * and tested before API access is available. Every club is fictional, the
 * competition is labelled "Development League", and the frontend shows a
 * banner whenever this data is in use. Results are generated from a seeded
 * random number generator, so they are the same on every run.
 */

export const DEV_LEAGUE = { id: 9999, name: 'Development League (sample data)' };

const CLUBS = [
  'Northbridge FC', 'Ashford Rovers', 'Kingsmere United', 'Harbour City', 'Redcliffe Athletic',
  'Westvale Town', 'Ironmoor', 'Saltmarsh Wanderers', 'Elmhurst Albion', 'Granite Park',
  'Lowfield Rangers', 'Brackenridge', 'Crown Valley', 'Oakhaven', 'Stormport',
  'Millbrook Vale', 'Thornbury Forest', 'Eastgate Celtic', 'Riverside Harriers', 'Copperhill',
];

// Deterministic pseudo-random generator (mulberry32) so fixtures never change between runs.
function seededRandom(seed) {
  let t = seed >>> 0;
  return () => {
    t = (t + 0x6d2b79f5) >>> 0;
    let x = Math.imul(t ^ (t >>> 15), 1 | t);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

function poissonSample(lambda, random) {
  const limit = Math.exp(-lambda);
  let k = 0;
  let p = 1;
  do {
    k += 1;
    p *= random();
  } while (p > limit);
  return k - 1;
}

/** Double round-robin schedule (circle method): 38 rounds of 10 matches for 20 clubs. */
function buildRounds(teamCount) {
  const ids = [...Array(teamCount).keys()];
  const firstHalf = [];
  for (let round = 0; round < teamCount - 1; round += 1) {
    const pairs = [];
    for (let i = 0; i < teamCount / 2; i += 1) {
      const a = ids[i];
      const b = ids[teamCount - 1 - i];
      pairs.push(round % 2 === 0 ? [a, b] : [b, a]);
    }
    firstHalf.push(pairs);
    ids.splice(1, 0, ids.pop()); // rotate all but the first team
  }
  const secondHalf = firstHalf.map((pairs) => pairs.map(([h, a]) => [a, h]));
  return [...firstHalf, ...secondHalf];
}

export function generateDevelopmentSeason(season, now = new Date()) {
  const random = seededRandom(season * 7919);
  const strength = CLUBS.map(() => 0.75 + random() * 0.6); // fixed hidden team strengths
  const rounds = buildRounds(CLUBS.length);
  // Season starts on the third Saturday of August at 15:00 UTC.
  const start = new Date(Date.UTC(season, 7, 15, 15, 0, 0));
  while (start.getUTCDay() !== 6) start.setUTCDate(start.getUTCDate() + 1);

  const matches = [];
  rounds.forEach((pairs, roundIndex) => {
    pairs.forEach(([homeIndex, awayIndex], slot) => {
      const kickoff = new Date(start);
      kickoff.setUTCDate(start.getUTCDate() + roundIndex * 7 + (slot >= 8 ? 1 : 0)); // two games on Sunday
      kickoff.setUTCHours(slot % 4 === 0 ? 12 : slot % 4 === 1 ? 14 : 17, slot % 2 ? 30 : 0);

      const homeGoals = poissonSample(1.45 * strength[homeIndex] / strength[awayIndex], random);
      const awayGoals = poissonSample(1.15 * strength[awayIndex] / strength[homeIndex], random);
      const played = kickoff.getTime() + 2 * 60 * 60_000 < now.getTime();

      matches.push({
        externalMatchId: 900000 + roundIndex * 10 + slot,
        leagueId: DEV_LEAGUE.id,
        season,
        competition: DEV_LEAGUE.name,
        competitionLogo: null,
        round: `Matchday ${roundIndex + 1}`,
        venue: `${CLUBS[homeIndex].replace(/ (FC|United|Town|City|Athletic|Rovers)$/, '')} Ground`,
        homeTeamId: 9001 + homeIndex,
        homeTeam: CLUBS[homeIndex],
        homeTeamLogo: null,
        awayTeamId: 9001 + awayIndex,
        awayTeam: CLUBS[awayIndex],
        awayTeamLogo: null,
        kickoffAt: kickoff.toISOString(),
        status: played ? 'FT' : 'NS',
        homeScore: played ? homeGoals : null,
        awayScore: played ? awayGoals : null,
      });
    });
  });
  return matches;
}

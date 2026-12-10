// Checks the configured football data provider: token, season coverage and the
// endpoints the app depends on. Tokens are read from server/.env and never printed.
// Usage (from server/):  npm run check:api
//   football-data (default): 2 requests · api-football: 3 requests (1 of them is /status)
import 'dotenv/config';

const provider = (process.env.FOOTBALL_PROVIDER || 'football-data').trim().toLowerCase();
const season = Number(process.env.FOOTBALL_SEASON) || 2026;
const seasonLabel = `${season}/${String(season + 1).slice(-2)}`;

function summarise(label, matches, isFinished, isUpcoming) {
  const finished = matches.filter(isFinished);
  const upcoming = matches.filter(isUpcoming);
  console.log(`✔ ${label}: ${matches.length} matches — ${finished.length} finished, ${upcoming.length} upcoming, ${matches.length - finished.length - upcoming.length} other (live/postponed/cancelled)`);
  if (!finished.length) console.warn('  ⚠ No finished matches: team statistics will fall back to league averages.');
  if (!upcoming.length) console.warn('  ⚠ No upcoming fixtures: users will have nothing to predict while LOCK_STARTED_MATCHES=true.');
  return { finished, upcoming };
}

async function checkFootballData() {
  const token = process.env.FOOTBALL_DATA_ORG_TOKEN;
  const base = (process.env.FOOTBALL_DATA_ORG_BASE_URL || 'https://api.football-data.org/v4').replace(/\/$/, '');
  const competition = (process.env.FOOTBALL_COMPETITION || 'PL').toUpperCase();
  if (!token) throw new Error('FOOTBALL_DATA_ORG_TOKEN is not set in server/.env');

  async function call(path) {
    const response = await fetch(`${base}${path}`, { headers: { 'X-Auth-Token': token } });
    const body = await response.json().catch(() => ({}));
    return { status: response.status, body, perMinuteLeft: response.headers.get('x-requests-available-minute') };
  }

  // 1. Season matches (the app's main data source)
  const seasonCall = await call(`/competitions/${competition}/matches?season=${season}`);
  if (seasonCall.status !== 200) {
    throw new Error(`/competitions/${competition}/matches season ${season} — HTTP ${seasonCall.status}: ${seasonCall.body.message || 'no message'}`);
  }
  const matches = seasonCall.body.matches || [];
  const returnedSeason = matches[0]?.season?.startDate?.slice(0, 4);
  if (returnedSeason && Number(returnedSeason) !== season) throw new Error(`Asked for ${season} but received season ${returnedSeason}`);
  console.log(`✔ Token accepted · ${seasonCall.body.competition?.name} (${competition}, id ${seasonCall.body.competition?.id}) · season ${seasonLabel}`);
  const { upcoming } = summarise(
    'Season matches',
    matches,
    (m) => m.status === 'FINISHED',
    (m) => ['SCHEDULED', 'TIMED'].includes(m.status),
  );
  if (matches.length) {
    const teams = new Set(matches.flatMap((m) => [m.homeTeam.id, m.awayTeam.id])).size;
    console.log(`  First: ${matches[0].utcDate.slice(0, 10)} · last: ${matches.at(-1).utcDate.slice(0, 10)} · teams: ${teams}`);
  }

  // 2. Head-to-head for the next upcoming (or first) match
  const sample = upcoming[0] || matches[0];
  if (sample) {
    const h2h = await call(`/matches/${sample.id}/head2head?limit=20`);
    if (h2h.status !== 200) {
      console.warn(`⚠ head2head not available (HTTP ${h2h.status}: ${h2h.body.message || 'no message'}). The app falls back to same-season meetings.`);
    } else {
      const played = (h2h.body.matches || []).filter((m) => m.status === 'FINISHED');
      const years = played.map((m) => m.utcDate.slice(0, 4)).sort();
      console.log(`✔ head2head ${sample.homeTeam.name} v ${sample.awayTeam.name}: ${played.length} finished meetings${years.length ? ` (${years[0]}–${years.at(-1)})` : ''}`);
    }
    console.log(`  Requests left this minute: ${h2h.perMinuteLeft ?? seasonCall.perMinuteLeft ?? 'unknown'} (free plan: 10/minute)`);
  }
}

async function checkApiFootball() {
  const key = process.env.FOOTBALL_API_KEY;
  const base = process.env.FOOTBALL_API_BASE_URL || 'https://v3.football.api-sports.io';
  const league = process.env.FOOTBALL_LEAGUE_ID || '39';
  if (!key) throw new Error('FOOTBALL_API_KEY is not set in server/.env');

  async function call(path) {
    const response = await fetch(`${base}${path}`, { headers: { 'x-apisports-key': key } });
    const body = await response.json().catch(() => ({}));
    const errors = Object.values(body.errors || {}).map(String);
    return { body, errors, remaining: response.headers.get('x-ratelimit-requests-remaining') };
  }

  const status = await call('/status');
  if (status.errors.length) throw new Error(`Key rejected: ${status.errors.join(' ')}`);
  const account = status.body.response;
  console.log(`✔ Key accepted · plan: ${account?.subscription?.plan} · active: ${account?.subscription?.active} · requests today: ${account?.requests?.current}/${account?.requests?.limit_day}`);

  const fixtures = await call(`/fixtures?league=${league}&season=${season}`);
  if (fixtures.errors.length) throw new Error(`/fixtures season ${season} is NOT available: ${fixtures.errors.join(' ')}`);
  const list = fixtures.body.response;
  const { upcoming } = summarise(
    `League ${league} season ${seasonLabel}`,
    list,
    (f) => ['FT', 'AET', 'PEN'].includes(f.fixture.status.short),
    (f) => ['NS', 'TBD'].includes(f.fixture.status.short),
  );

  const sample = upcoming[0] || list[0];
  if (sample) {
    const { home, away } = sample.teams;
    const h2h = await call(`/fixtures/headtohead?h2h=${home.id}-${away.id}`);
    if (h2h.errors.length) {
      console.warn(`⚠ headtohead not available: ${h2h.errors.join(' ')}`);
    } else {
      const played = h2h.body.response.filter((f) => ['FT', 'AET', 'PEN'].includes(f.fixture.status.short));
      console.log(`✔ headtohead ${home.name} v ${away.name}: ${played.length} finished meetings`);
    }
    console.log(`  Requests left today: ${h2h.remaining ?? fixtures.remaining}`);
  }
}

const checks = { 'football-data': checkFootballData, 'api-football': checkApiFootball };

if (!checks[provider]) {
  console.log(`FOOTBALL_PROVIDER=${provider}: nothing to check (fictional development data needs no API).`);
} else {
  console.log(`Checking ${provider} for season ${seasonLabel}…`);
  try {
    await checks[provider]();
    console.log('\nDone. Restart the API server after changing provider settings.');
  } catch (error) {
    console.error(`✖ ${error.message}`);
    process.exitCode = 1;
  }
}

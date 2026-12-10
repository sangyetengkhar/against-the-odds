// Verifies your API-Football key and which season your plan can access.
// Uses 2 of your daily requests.   Usage (from server/):  npm run check:api
import 'dotenv/config';

const key = process.env.FOOTBALL_API_KEY;
const base = process.env.FOOTBALL_API_BASE_URL || 'https://v3.football.api-sports.io';
const league = process.env.FOOTBALL_LEAGUE_ID || '39';
const season = process.env.FOOTBALL_SEASON || '2026';

if (!key) {
  console.error('FOOTBALL_API_KEY is not set in server/.env');
  process.exit(1);
}

async function call(path) {
  const response = await fetch(`${base}${path}`, { headers: { 'x-apisports-key': key } });
  const body = await response.json();
  return { status: response.status, remaining: response.headers.get('x-ratelimit-requests-remaining'), body };
}

const status = await call('/status');
const account = status.body.response;
const statusErrors = Object.values(status.body.errors || {});
if (statusErrors.length) {
  console.error('Key rejected:', statusErrors.join(' '));
  process.exit(1);
}
console.log(`Plan: ${account?.subscription?.plan}  ·  requests today: ${account?.requests?.current}/${account?.requests?.limit_day}`);

const fixtures = await call(`/fixtures?league=${league}&season=${season}`);
const errors = Object.values(fixtures.body.errors || {});
if (errors.length) {
  console.error(`Season ${season} is NOT available: ${errors.join(' ')}`);
  console.error('See the README section "API-Football plan limits" for options.');
  process.exit(1);
}
const list = fixtures.body.response;
const upcoming = list.filter((f) => ['NS', 'TBD'].includes(f.fixture.status.short)).length;
console.log(`Season ${season}, league ${league}: ${list.length} fixtures (${upcoming} upcoming). Requests left today: ${fixtures.remaining}`);
console.log('Everything looks good — set FOOTBALL_API_KEY on Render too.');

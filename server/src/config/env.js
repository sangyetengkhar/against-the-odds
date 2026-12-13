// Loads environment variables once and exposes a typed, validated config object.
// Every other module imports from here instead of reading process.env directly.
import 'dotenv/config';
import { assertSafeTestDatabase } from './testDatabaseGuard.js';

const isProduction = process.env.NODE_ENV === 'production';
const isTest = process.env.NODE_ENV === 'test';

function required(name) {
  const value = process.env[name];
  if (!value) {
    throw new Error(`Missing required environment variable: ${name}`);
  }
  return value;
}

function toBoolean(value, fallback) {
  if (value === undefined || value === '') return fallback;
  return ['1', 'true', 'yes'].includes(String(value).toLowerCase());
}

// Which football data provider to use. There is no automatic fallback to another provider
// or to fictional data: "fixtures" must be chosen explicitly.
const FOOTBALL_PROVIDERS = ['football-data', 'api-football', 'fixtures'];
const footballProvider = (process.env.FOOTBALL_PROVIDER || 'football-data').trim().toLowerCase();
if (!FOOTBALL_PROVIDERS.includes(footballProvider)) {
  throw new Error(`FOOTBALL_PROVIDER must be one of: ${FOOTBALL_PROVIDERS.join(', ')} (got "${footballProvider}")`);
}

// football-data.org competition codes and their numeric ids (the id is what we store as league_id).
const COMPETITION_IDS = { PL: 2021 };
const competitionCode = (process.env.FOOTBALL_COMPETITION || 'PL').trim().toUpperCase();
const competitionId = Number(process.env.FOOTBALL_COMPETITION_ID) || COMPETITION_IDS[competitionCode];
if (footballProvider === 'football-data' && !competitionId) {
  throw new Error(`Set FOOTBALL_COMPETITION_ID for competition "${competitionCode}"`);
}

// The tests drop and recreate tables, so they need their own local "_test" database.
// This runs before db.js opens any connection.
if (isTest) {
  assertSafeTestDatabase({ testUrl: process.env.TEST_DATABASE_URL, developmentUrl: process.env.DATABASE_URL });
}

export const config = {
  isProduction,
  isTest,
  port: Number(process.env.PORT) || 4000,

  databaseUrl: isTest ? process.env.TEST_DATABASE_URL : required('DATABASE_URL'),

  jwtSecret: isTest ? process.env.JWT_SECRET || 'test-only-secret' : required('JWT_SECRET'),
  jwtExpiresIn: process.env.JWT_EXPIRES_IN || '7d',

  // Comma-separated list of origins allowed to call the API from a browser.
  clientOrigins: (process.env.CLIENT_ORIGIN || 'http://localhost:5173')
    .split(',')
    .map((origin) => origin.trim())
    .filter(Boolean),

  football: {
    provider: footballProvider,
    season: Number(process.env.FOOTBALL_SEASON) || 2026, // the year the season starts: 2026 = 2026/27
    // How long synced fixtures are considered fresh before we call the provider again.
    cacheTtlMinutes: Number(process.env.FOOTBALL_CACHE_TTL_MINUTES) || 60,

    footballData: {
      token: process.env.FOOTBALL_DATA_ORG_TOKEN || '',
      baseUrl: process.env.FOOTBALL_DATA_ORG_BASE_URL || 'https://api.football-data.org/v4',
      competition: competitionCode,
      competitionId,
      requestsPerMinute: Number(process.env.FOOTBALL_DATA_ORG_REQUESTS_PER_MINUTE) || 10, // free plan limit
    },

    apiFootball: {
      apiKey: process.env.FOOTBALL_API_KEY || '',
      baseUrl: process.env.FOOTBALL_API_BASE_URL || 'https://v3.football.api-sports.io',
      leagueId: Number(process.env.FOOTBALL_LEAGUE_ID) || 39, // 39 = English Premier League
      requestsPerMinute: Number(process.env.FOOTBALL_API_REQUESTS_PER_MINUTE) || 10,
    },
  },

  // When true, predictions cannot be created or edited once a match has kicked off.
  lockStartedMatches: toBoolean(process.env.LOCK_STARTED_MATCHES, true),
};

const missingCredential =
  (footballProvider === 'football-data' && !config.football.footballData.token && 'FOOTBALL_DATA_ORG_TOKEN') ||
  (footballProvider === 'api-football' && !config.football.apiFootball.apiKey && 'FOOTBALL_API_KEY');
if (missingCredential && !isTest) {
  console.error(`[config] FOOTBALL_PROVIDER=${footballProvider} but ${missingCredential} is not set. Football data will be unavailable.`);
}
if (isProduction && footballProvider === 'fixtures') {
  console.warn('[config] Production is serving FICTIONAL development fixtures (FOOTBALL_PROVIDER=fixtures).');
}

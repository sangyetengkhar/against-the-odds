// Loads environment variables once and exposes a typed, validated config object.
// Every other module imports from here instead of reading process.env directly.
import 'dotenv/config';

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

const footballApiKey = process.env.FOOTBALL_API_KEY || '';

export const config = {
  isProduction,
  isTest,
  port: Number(process.env.PORT) || 4000,

  databaseUrl: isTest
    ? process.env.TEST_DATABASE_URL || required('DATABASE_URL')
    : required('DATABASE_URL'),

  jwtSecret: isTest ? process.env.JWT_SECRET || 'test-only-secret' : required('JWT_SECRET'),
  jwtExpiresIn: process.env.JWT_EXPIRES_IN || '7d',

  // Comma-separated list of origins allowed to call the API from a browser.
  clientOrigins: (process.env.CLIENT_ORIGIN || 'http://localhost:5173')
    .split(',')
    .map((origin) => origin.trim())
    .filter(Boolean),

  football: {
    apiKey: footballApiKey,
    baseUrl: process.env.FOOTBALL_API_BASE_URL || 'https://v3.football.api-sports.io',
    leagueId: Number(process.env.FOOTBALL_LEAGUE_ID) || 39, // 39 = English Premier League
    season: Number(process.env.FOOTBALL_SEASON) || 2026, // API-Football uses the starting year
    // How long synced fixtures are considered fresh before we call the API again.
    cacheTtlMinutes: Number(process.env.FOOTBALL_CACHE_TTL_MINUTES) || 60,
    // "api" (real data) or "fixtures" (clearly labelled development data).
    // Defaults to "api" when a key is present, "fixtures" otherwise.
    dataSource: process.env.FOOTBALL_DATA_SOURCE || (footballApiKey ? 'api' : 'fixtures'),
  },

  // When true, predictions cannot be created or edited once a match has kicked off.
  lockStartedMatches: toBoolean(process.env.LOCK_STARTED_MATCHES, true),
};

if (isProduction && config.football.dataSource !== 'api') {
  console.warn('[config] Production is running WITHOUT the real football API (FOOTBALL_API_KEY missing).');
}

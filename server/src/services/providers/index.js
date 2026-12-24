/**
 * Picks the football data provider named by FOOTBALL_PROVIDER.
 *
 *   football-data  (default) football-data.org — current-season Premier League on the free plan
 *   api-football   API-Football — optional alternative
 *   fixtures       fictional, clearly labelled development data — only when chosen explicitly
 *
 * Every provider returns matches in the same internal shape, so the controllers,
 * the prediction engine and the frontend never need to know which one is active.
 * There is deliberately no automatic switching between providers.
 */
import { config } from '../../config/env.js';
import { footballDataProvider } from './footballDataOrg.js';
import { apiFootballProvider } from './apiFootball.js';
import { DEV_LEAGUE, generateDevelopmentSeason } from '../devFixtures.js';

export const fixturesProvider = {
  id: 'fixtures',
  name: 'Development sample data',
  url: null,
  attribution: 'Fictional development data — not real football results',
  isConfigured: () => true,
  missingConfigMessage: () => '',
  activeCompetition: () => ({ leagueId: DEV_LEAGUE.id, code: 'DEV', season: config.football.season }),
  fetchSeason: async () => generateDevelopmentSeason(config.football.season).map((m) => ({ ...m, provider: 'fixtures' })),
  fetchHeadToHead: null, // head-to-head comes from the generated season itself
  quota: () => null,
  _reset() {},
};

const PROVIDERS = {
  [footballDataProvider.id]: footballDataProvider,
  [apiFootballProvider.id]: apiFootballProvider,
  [fixturesProvider.id]: fixturesProvider,
};

export const PROVIDER_IDS = Object.keys(PROVIDERS);

export function getProvider(id = config.football.provider) {
  const provider = PROVIDERS[id];
  if (!provider) throw new Error(`Unknown FOOTBALL_PROVIDER "${id}". Use one of: ${PROVIDER_IDS.join(', ')}`);
  return provider;
}

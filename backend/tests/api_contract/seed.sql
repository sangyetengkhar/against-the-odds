-- Synthetic matches for the API contract comparison and the Python match tests. Fictional
-- clubs, made-up scores. Loaded by record_express.mjs (Express) and by the Python tests into
-- freshly reset tables of against_the_odds_test only, so the ids are 1 to 18 in this order.
--
-- updated_at is fixed at 2026-11-30T00:30:00Z: both backends run with the clock at
-- 2026-11-30T00:53:20.123Z, so the stored season is 23 minutes old, fresh for the 60-minute
-- cache, and neither backend tries to synchronise it.
INSERT INTO matches (
  provider, external_match_id, league_id, season, competition, competition_logo, round, venue,
  home_team_id, home_team, home_team_logo, away_team_id, away_team, away_team_logo,
  kickoff_at, status, home_score, away_score, updated_at)
VALUES
  -- The active scope: football-data, competition 2021, season 2026.
  ('football-data', 700001, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 1', 'Northbridge Park',
   9001, 'Northbridge Rovers', 'https://crests.example.test/9001.png', 9002, 'Eastvale United', 'https://crests.example.test/9002.png',
   '2026-08-15T14:00:00Z', 'FT', 2, 1, '2026-11-30T00:30:00Z'),
  ('football-data', 700002, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 1', 'Southport Ground',
   9003, 'Southport Athletic', NULL, 9004, 'Westmoor City', NULL,
   '2026-08-15T16:30:00Z', 'FT', 0, 0, '2026-11-30T00:30:00Z'),
  ('football-data', 700003, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 1', NULL,
   9005, 'Ashford Town', NULL, 9006, E'\u00c9toile Sportive', NULL,
   '2026-08-16T13:00:00Z', 'FT', 1, 3, '2026-11-30T00:30:00Z'),
  ('football-data', 700004, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 2', 'Eastvale Stadium',
   9002, 'Eastvale United', NULL, 9003, 'Southport Athletic', NULL,
   '2026-08-22T14:00:00Z', 'FT', 1, 1, '2026-11-30T00:30:00Z'),
  ('football-data', 700005, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 2', 'Westmoor Lane',
   9004, 'Westmoor City', NULL, 9005, 'Ashford Town', NULL,
   '2026-08-22T14:00:00Z', 'AET', 2, 0, '2026-11-30T00:30:00Z'),
  ('football-data', 700006, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 2', NULL,
   9006, E'\u00c9toile Sportive', NULL, 9001, 'Northbridge Rovers', NULL,
   '2026-08-23T15:00:00Z', 'FT', 0, 2, '2026-11-30T00:30:00Z'),
  ('football-data', 700007, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 3', 'Northbridge Park',
   9001, 'Northbridge Rovers', NULL, 9003, 'Southport Athletic', NULL,
   '2026-08-29T14:00:00Z', 'FT', 3, 1, '2026-11-30T00:30:00Z'),
  ('football-data', 700008, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 3', 'Westmoor Lane',
   9004, 'Westmoor City', NULL, 9006, E'\u00c9toile Sportive', NULL,
   '2026-08-29T16:30:00Z', 'CANC', NULL, NULL, '2026-11-30T00:30:00Z'),
  ('football-data', 700009, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 3', 'Eastvale Stadium',
   9002, 'Eastvale United', NULL, 9005, 'Ashford Town', NULL,
   '2026-11-30T00:00:00Z', '2H', 1, 0, '2026-11-30T00:30:00Z'),
  ('football-data', 700010, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 14', 'Eastvale Stadium',
   9002, 'Eastvale United', NULL, 9001, 'Northbridge Rovers', NULL,
   '2026-12-05T15:00:00Z', 'NS', NULL, NULL, '2026-11-30T00:30:00Z'),
  ('football-data', 700011, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 14', 'Southport Ground',
   9003, 'Southport Athletic', NULL, 9005, 'Ashford Town', NULL,
   '2026-12-05T15:00:00Z', 'TBD', NULL, NULL, '2026-11-30T00:30:00Z'),
  ('football-data', 700012, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', 'Regular Season - 14', NULL,
   9006, E'\u00c9toile Sportive', NULL, 9004, 'Westmoor City', NULL,
   '2026-12-06T13:00:00Z', 'PST', NULL, NULL, '2026-11-30T00:30:00Z'),
  ('football-data', 700013, 2021, 2026, 'Premier League', 'https://crests.example.test/PL.png', NULL, NULL,
   9007, 'Kingsley Albion', NULL, 9005, 'Ashford Town', NULL,
   '2026-12-06T16:00:00Z', 'NS', NULL, NULL, '2026-11-30T00:30:00Z'),
  -- Other scopes: never listed; shown and analysed by id with their own scope's matches.
  ('football-data', 690001, 2021, 2025, 'Premier League', NULL, 'Regular Season - 38', 'Eastvale Stadium',
   9002, 'Eastvale United', NULL, 9001, 'Northbridge Rovers', NULL,
   '2026-05-24T15:00:00Z', 'FT', 0, 1, '2026-11-30T00:30:00Z'),
  ('api-football', 1200001, 39, 2026, 'Premier League', NULL, 'Regular Season - 14', 'Legacy Ground',
   33, 'Legacy Home', NULL, 34, 'Legacy Away', NULL,
   '2026-12-05T15:00:00Z', 'NS', NULL, NULL, '2026-11-30T00:30:00Z'),
  ('fixtures', 1, 9999, 2026, 'Development League', NULL, 'Matchday 1', NULL,
   1, 'Fictional One', NULL, 2, 'Fictional Two', NULL,
   '2026-08-21T19:00:00Z', 'FT', 1, 0, '2026-11-30T00:30:00Z'),
  -- The prediction lock's boundary (season 2024, never listed): kick-off exactly at the fixed
  -- clock (locked: kick-off <= now) and one millisecond later (still open).
  ('football-data', 680001, 2021, 2024, 'Premier League', NULL, 'Regular Season - 1', NULL,
   9001, 'Northbridge Rovers', NULL, 9002, 'Eastvale United', NULL,
   '2026-11-30T00:53:20.123Z', 'NS', NULL, NULL, '2026-11-30T00:30:00Z'),
  ('football-data', 680002, 2021, 2024, 'Premier League', NULL, 'Regular Season - 1', NULL,
   9003, 'Southport Athletic', NULL, 9004, 'Westmoor City', NULL,
   '2026-11-30T00:53:20.124Z', 'NS', NULL, NULL, '2026-11-30T00:30:00Z');

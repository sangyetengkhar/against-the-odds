# Version 2 roadmap

Against the Odds is growing from a university project into a football analytics and prediction
platform. This roadmap states goals, not commitments: each phase is planned in detail, and
approved, before work on it starts. Progress is tracked with
[GitHub milestones](https://github.com/sangyetengkhar/against-the-odds/milestones).

Guiding rules for every phase:

- The live app keeps working. Production changes only happen in planned releases.
- Claims about accuracy are measured (backtesting on past seasons, with calibration) before they
  are published, and the README describes the model as it really is.
- Prefer free-tier infrastructure and licence-friendly data; a paid service is added only when a
  feature needs it.
- One modular application (see [architecture.md](architecture.md)); training runs offline,
  separate from the web app.

## Phase 0: Foundation and preparation (complete; released as v2.0.0)

- Version 1 preserved as the v1.0.0 release; `main`/`develop` branching; branch protection.
- Isolated local development and test databases with strict safeguards for tests.
- Node 26 for the frontend; private development standards.
- Backend rebuilt in Python (FastAPI) with the same API, accounts, data and prediction results as
  version 1, checked against recordings of the Express backend; Express removed from `develop`.
- Alembic migrations with a baseline that can adopt the existing production schema.
- Continuous integration on GitHub Actions.
- Architecture, data provider review, this roadmap and a release checklist.

- Released to production as
  [v2.0.0](https://github.com/sangyetengkhar/against-the-odds/releases/tag/v2.0.0) on 24 December
  2026, following the [release checklist](release-checklist.md): the Python backend is live, and
  every existing account, prediction and match was preserved.

Follow-ups after the release: the login limit now counts each client separately behind Render's
proxies, and team initials replaced the provider's crest images (both 26 December 2026). Football
data synchronisation stays off until the usage rights are clear.

## Phase 1: Football data infrastructure (core complete; not released)

Goal: reliable, well-licensed football data in PostgreSQL that later phases can build on.

- All seven milestones of the core are complete ([summary](phase-1-summary.md)): the [football data foundation](football-data-foundation.md). Sources, permissions, season
  rules, team identity, historical fixtures, standings, ties, managers and grounds exist on local databases and were
  [validated](football-data-validation.md), and [historical data access](historical-data-access.md) answers what was
  known before a match. The application can read all of it internally; its pages and forecasts still use the saved
  matches ([how that changes](application-integration.md)).
- Its [release](phase-1-release.md) is prepared and rehearsed, and put off: the data goes to production together with the
  first forecast of Phase 2 that uses it. Production does not have it.
- Put off: the current season and synchronisation, until a provider permits it or another source fits; players and
  other advanced data; public pages or endpoints for finished seasons; more work on managers and grounds, until Phase 2
  shows whether they help.
- Limits that stay: two disputed results, one missing match, incomplete managers and grounds, and times that are mostly
  reconstructed, so no backtest on this data is proven free of leakage ([known gaps](phase-1-summary.md#known-gaps)).
- Build on openly licensed data first. Contacting football-data.org about its usage rights, API-Football
  and paid plans are postponed ([provider review](football-data-providers.md)). football-data.org stays
  the app's provider, unextended.
- Source-aware ingestion: every row records its source, licence and retrieval time.
- Historical results for several seasons, enough for Elo ratings and backtesting.
- More competitions behind the same API, without mixing provider scopes.
- Teams, players and squads as first-class data where a source allows it. Advanced player data comes
  later; whether any of it is available without a paid plan is still open.
- Data quality checks (duplicates, missing results, changed fixtures) and repeatable imports.

## Phase 2: Advanced prediction engine and machine learning

Goal: better forecasts, proven by measurement.

- A backtesting harness that replays past seasons and scores forecasts (log loss, Brier score,
  calibration) against the current model as the baseline. The harness and its rules exist
  ([How forecasts are evaluated](prediction-evaluation.md)); the current algorithm and simpler
  baselines have been measured with it ([results](baseline-evaluation.md)). Elo ratings forecast clearly better than both in
  that evaluation ([results](elo-evaluation.md)); the application does not use them. Goal models (Poisson,
  Dixon-Coles) are about as good, but not proven better ([results](goal-model-evaluation.md)). Recent
  form beyond Elo and Champions League matches a few days before did not improve the best forecast; new managers and
  relegation were examined as well, without a clear effect ([results](context-evaluation.md)). Next, with approval:
  a small machine learning experiment, or directly the final choice.
- New factors and models (see below), each added only if it improves the backtest.
- Machine learning experiments trained offline; the production app loads results or parameters
  and never trains.
- Versioned models, so every stored forecast says which model produced it.

## Phase 3: Analytics and user interface

Goal: make the analysis useful and readable.

- Richer match, team and player pages built on Phase 1 data.
- Charts that explain each forecast and show model accuracy over time.
- An approved redesign, if wanted, keeping accessibility and mobile support.

## Phase 4: Personalization and community

Goal: give users a reason to come back.

- Personal statistics and history of their predictions against the model.
- Favourite teams and competitions.
- Optional social features such as leagues among friends and leaderboards, with moderation and
  privacy designed in from the start.

## Phase 5: Production readiness and expansion

Goal: run reliably for more users and more competitions.

- Monitoring, error reporting, backups and documented recovery.
- A staging environment and automated release checks.
- Performance and cost review of hosting and data plans; scale only where measured.
- Security review (password hashing beyond 72 bytes, token rotation, dependency updates).

## Future prediction factors

These are research goals for Phase 2 and later, not features of the current model. Each depends
on data that Phase 1 must provide.

| Factor | Data it needs |
| --- | --- |
| Team form and historical performance | Results (have) and multiple seasons of history |
| Elo ratings | Historical results |
| Poisson-based models (refined, for example Dixon-Coles) | Historical scores |
| Expected goals where available | xG data (paid, or offline research data) |
| Injuries and suspensions | Availability data |
| Missing key players | Players, minutes and availability |
| Player ratings | Players and their performances |
| New signings and transfers | Transfer data |
| Team chemistry and lineup continuity | Lineups over time |
| Rotation and minutes played | Lineups and substitutions |
| Tactics and formations | Formations, event data |
| New managers and managerial changes | Manager tenures ([examined](context-evaluation.md#new-managers): no clear effect with three seasons) |
| Stadium changes and travel | Venue per match (grounds usable for models are known for a quarter of the matches) |
| Competition importance | Competition and stage, league tables ([relegation examined](context-evaluation.md#relegation-within-reach): more seasons needed) |
| Competition-specific team strengths | Results by competition |
| Two-leg ties and aggregate-score incentives | Knockout ties, first-leg results |
| Fatigue and rest | Fixture dates of all competitions, cups included |
| Coming fixtures | When each date was published and changed ([why](context-evaluation.md#the-champions-league-match-to-come)) |
| Historical tendencies | Long history (for example head-to-head, venue records) |
| Backtesting and probability calibration | Historical results and stored forecasts |
| Machine learning experiments | All of the above, trained offline |

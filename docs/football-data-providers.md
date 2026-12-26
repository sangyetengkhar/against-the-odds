# Football data providers: feasibility review

Reviewed on 18 December 2026 for Phase 1 (football data infrastructure). Everything here comes from
the providers' public pages. No API requests were made, no accounts were created and nothing was
bought. Prices and limits change often: check them again before any decision.

Each provider's findings are split into **verified** (read on the provider's own page, which is
named) and **not verified** (not stated, contradictory, or the page could not be read). Nothing
under "not verified" should be relied on.

## What the roadmap needs

| Need | Used for |
| --- | --- |
| Live or near-live fixtures and results | The app today; more competitions later |
| Multiple competitions | Expansion beyond the Premier League |
| Historical match data | Elo ratings, backtesting, calibration, training data |
| Players and squads, lineups | Key players, lineup continuity, chemistry |
| Injuries and suspensions | Availability factors |
| Transfers | New signings |
| Manager changes | Managerial change factor |
| Advanced statistics, expected goals (xG) | Shot quality, xG-based models |

## Summary

| Source | Cost to start | Fixtures and results | History | Lineups, squads | Injuries | Transfers | Managers | xG | Storing data |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| football-data.org | Free (12 competitions) | Yes (free: delayed) | Paid tier states 10 seasons | Paid (from €29/month) | Not offered | Not offered | Not stated | Not offered | No explicit rule; attribution required |
| Sportmonks | Free (2 leagues) | Yes | 3 latest seasons; older ones a one-off add-on | Yes, all plans | Yes | Rumours add-on only | Yes | Add-on, from the 2024 season | Terms forbid storage without written consent |
| API-Football | Free plan (unverified) | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified |
| football-data.co.uk | Free CSV files | Results only, twice-weekly updates | From 1993/94 | No | No | No | No | xG columns (seasons not stated) | Private individuals only |
| StatsBomb open data | Free | Selected past competitions only | Selected seasons | Yes (selected matches) | No | No | No | Event data (selected matches) | Research only, no redistribution or commercial use |
| openfootball | Free (CC0) | Results only | 2010/11 onwards | No | No | No | No | No | Public domain |
| TheSportsDB | Free key, heavily limited | Yes | Unverified | Limited on free key | No | No | No | No | Allowed from official endpoints |

## football-data.org (current provider)

Verified ([pricing](https://www.football-data.org/pricing),
[coverage](https://www.football-data.org/coverage),
[API policies](https://docs.football-data.org/general/v4/policies.html), and the General Terms and
Conditions shown on the [registration page](https://www.football-data.org/client/register), dated
1 June 2018):

- Free plan, €0, described as free forever: 12 competitions (including the Premier League,
  Championship, Champions League and the other major European leagues), fixtures, results and
  league tables, scores and schedules delayed, 10 requests per minute.
- Paid plans (per month, VAT may apply): live scores €12 (20/min); "ML Pack Light" €29 with form
  data and 10 seasons of history (20/min); "Deep Data" €29 adding lineups and substitutions, goal
  scorers, bookings and squads (30/min); Standard €49 (30 competitions, 60/min); Advanced €99 (50,
  100/min); Pro €199 (100, 120/min). Add-ons at €15 each, on top of a paid plan: pre-match odds,
  and match statistics (shots, corners, possession and similar).
- Terms: an API key is for a single application (for a website, a single domain name); keys must
  not be stored in open-source code repositories; apps must show the credit "Football data
  provided by the Football-Data.org API"; after a subscription is cancelled the data obtained may
  no longer be referenced; team logos and photos belong to their owners, who must consent to
  their use. Governing law: the Netherlands. Amendments apply when a subscription renews.

Not verified or not offered:

- Injuries, transfers, manager changes and xG are not mentioned on any page read.
- The pricing page and the API policies page give different per-minute limits for paid plans.
- Which competitions sit in which paid tier (the coverage table's tier cells could not be read).
- History depth for plans other than ML Pack Light.

Findings that affect the current app (for review, nothing changed):

- Version 1 shows the club crests whose URLs football-data.org returns. Clause 9.2 says logos
  need their owners' consent.
- Development and production currently share one token. Clause 2.3 ties a key to one application
  and domain; using the same key for the local copy of the same application seems consistent with
  it, but this is an interpretation.

## football-data.org licensing review for the V2 release (24 December 2026)

Read again on 24 December 2026 (registration page with the General Terms and Conditions, API
policies, pricing, coverage); no request to the API, no form submitted, no account created. The
terms still say "Last updated: June 1, 2018". V2 changes nothing about how the data is obtained,
stored or shown: it serves the same cached data, crest URLs and footer credit as V1.

Verified (what the pages say):

| Topic | Clause | What it says |
| --- | --- | --- |
| Attribution | 7.1 | Show "Football data provided by the Football-Data.org API" in the footer, an about section or another visible place. |
| Key scope | 2.3 | A key applies to a single application; for a web app, a subscription applies to a single domain name. |
| Credentials | 6.1 | Keep credentials confidential; never store them in open-source repositories. |
| Logos and photos | 9.2 | Graphics, including team logos, belong to their owners; consent from the owners is needed, and proof of rights is the user's job. |
| After cancellation | 9.1, 4.6 | The data may no longer be referenced on the site; the account and its stored data are deleted. |
| Fair use | 3.2, 3.3 | Use must suit the plan; continued excessive use can end the account without notice. |
| Service | 8.1, 8.2, 4.5 | No availability or accuracy guarantee, no liability for losses; the provider may cancel with 15 days' notice. |
| Changes | 11.1, 11.2 | Terms may change at any time and apply at renewal. |
| Free plan | pricing, policies | EUR 0, 10 requests per minute, scores and schedules delayed. |

Not addressed by any page: storing the data in the application's own database while subscribed
(caching), commercial use, and whether development and production may share one key.

Where the app stands (checked in the code):

- Attribution: the footer shows the exact clause 7.1 wording, served by `/api/provider` (the same
  text in V1 and V2), and the README carries it too. Compliant. If `/api/provider` cannot be
  loaded, the footer falls back to "Football data from a third-party provider."
- Credentials: the token exists only in untracked environment files and Render's dashboard; the
  public repository holds none (CI checks no secrets in; `backend/.env` has no token). Compliant.
- Storage: matches are cached in PostgreSQL for 60 minutes and stored per provider scope, so they
  can be removed if the subscription ends (clause 9.1). Not forbidden; an interpretation.
- Crests (until 26 December 2026): the API returns crest URLs; the browser loads the images directly from football-data.org's
  image host (`TeamCrest.jsx`, with an initials monogram when there is no logo or it fails to load).
  The API only supplies the address, and clause 9.2 says the rights belong to the clubs. Open.
- Key per application: development and production share one token. A local copy of the same
  application probably counts as the same application, but clause 2.3 also ties a web
  subscription to one domain. Open (interpretation).

Recommended resolution (decisions for the owner; nothing has been changed):

1. **Crests (release decision R1).** Safest: show the existing initials monogram instead of crest
   images (a small frontend change: stop passing the logo URL to `TeamCrest`), until the club
   rights question is settled. Alternatives: keep V1's behaviour (crests, unchanged risk, accepted
   by the owner in writing), or ask football-data.org whether its crest images may be displayed.
   This is a product change, so it is not part of the architecture release unless approved.
2. **Key per environment (R2).** Safest: a separate free key for local development, so the
   production key is used only by the production domain (this also gives development its own 10
   requests per minute). Registering one is the owner's action. Until then, local sync stays off
   (`FOOTBALL_SYNC_ENABLED=false`, no token in `backend/.env`), so development never uses the
   production key.
3. **Storage and cancellation (R3).** Keep the provider-scoped cache; if the subscription ever
   ends, delete that provider's rows (clause 9.1). No change needed now.
4. **Terms changes (R4).** Re-read the terms before each release; they apply at renewal.

Owner decisions for v2.0.0 (24 December 2026; R1 resolved two days later, see below):

- R1 remains open. The existing crests are kept temporarily, but showing them today does not
  establish permission to show them.
- Development synchronisation stays disabled (R2).
- Production synchronisation is turned on only after the key's usage rights are confirmed
  (release checklist 4.4, 8.1).

Questions only the provider can answer (contact listed on its pages; not contacted): crest display
rights, a shared development key, and caching in an application database.

## Usage review after the release (24 December 2026)

Read again after v2.0.0: the terms (in the registration page, still "Last updated: June 1,
2018", text unchanged), [pricing](https://www.football-data.org/pricing),
[coverage](https://www.football-data.org/coverage), and the API documentation
([policies](https://docs.football-data.org/general/v4/policies.html),
[errors](https://docs.football-data.org/general/v4/errors.html), resource pages). No API request
was made, and no form was submitted.

**Account and plan: not verified.** The provider's sign-in asks for the API token itself, so only
the owner can sign in. Owner step: [after the release](post-release.md), section 2.

What the app uses: `GET /v4/competitions/PL/matches?season=<current>` (the whole season, at most
once an hour), `GET /v4/matches/{id}/head2head` (previous meetings, for an analysis), and the crest
and emblem URLs in those responses. It does not call the standings, teams, persons or scorers
resources.

| Use | Status | Basis |
| --- | --- | --- |
| Fixtures and results, Premier League, current season | **Confirmed** as the free plan's content | Pricing and registration page: free plan = 12 competitions (Premier League included) with fixtures, results and league tables; scores and schedules delayed; 10 calls per minute |
| League tables (standings) | Included in the free plan; **not used** by the app | Pricing |
| Head-to-head | **Unresolved**: not listed per plan; the errors page says some resources answer 403 "only available to clients with a paid subscription" | Errors page; to be seen in the log ("head-to-head unavailable") once sync is on |
| Earlier seasons (history) | **Unresolved** for the free plan; "10 seasons of history" is a feature of the paid ML Pack Light (EUR 29 per month) | Pricing; matters for Phase 1 |
| Storage in the app's database (60-minute cache) | **Assumption**: not addressed while subscribed; after cancellation the data may no longer be referenced (9.1) | Terms 9.1, 4.6 |
| Predictions and forecasts derived from the data | **Assumption**: not addressed; no clause restricts derived results, but 9.1 also covers them after cancellation | Terms |
| Crest and emblem images | **Not permitted without the clubs' consent**: the terms put the rights and the proof with the user; the provider cannot grant them | Terms 9.2 |
| Attribution | **Compliant**: exact 7.1 wording in the footer (`/api/provider`) and the README | Terms 7.1 |
| Caching and request rate | **Compliant**: 60-minute cache, 10 requests per minute limiter, fair use (3.2, 3.3) | Policies, terms 3 |
| Separate development and production keys | **Unresolved**: 2.3 ties a key to one application and, on the web, one domain; a second key for development is neither allowed nor forbidden | Terms 2.3 |
| Key confidentiality | **Compliant**: no key in the repository; development has none | Terms 6.1 |
| Commercial use | Not addressed; the app is non-commercial | Terms |

Conflicting pages (unchanged): the policies page gives 30 calls per minute for Standard and 60 for
higher plans, while the pricing page gives 60 for Standard and up to 120.

Recommendations of 24 December (decided on 26 December, below):
1. Crests (R1): switch to the text initials the app already has; a small, reviewed frontend change.
2. Ask the provider in writing about storage, derived forecasts, a development key, and
   head-to-head and history on the free plan (draft in [after the release](post-release.md),
   section 2). Keep production sync off (D4) until the answer and the account check are recorded.
3. Keep development without a key (D3) until the provider answers.

Owner decisions (26 December 2026):
- **football-data.org stays the provider for now.** The integration, the cached data and this
  research are kept; nothing is switched, bought or deleted.
- **The provider is contacted later:** only after the alternatives have been evaluated in Phase 1
  planning (issue #4). The message draft is kept in [after the release](post-release.md), section 2.
- **Synchronisation stays off** in production (D4) and development (D3) until the usage rights are
  clear.
- **R1, crests: resolved.** The app shows team initials, no competition emblem, and requests no
  provider images. The API still returns the addresses, and one constant restores the images if the
  app ever has permission.

## Sportmonks

Verified ([plans and pricing](https://www.sportmonks.com/football-api/plans-pricing/),
[football API](https://www.sportmonks.com/football-api/),
[rate limits](https://docs.sportmonks.com/v3/api/rate-limit.md),
[historical data add-on](https://docs.sportmonks.com/v3/tutorials-and-guides/guides/historical-data-add-on.md),
[xG data](https://www.sportmonks.com/football-api/xg-data/),
[terms of service](https://www.sportmonks.com/terms-of-service/)):

- Free plan with no expiry: the Danish Superliga and Scottish Premiership only, 3,000 calls per
  entity per hour.
- Paid plans (EUR per month, excluding VAT; about 20% less when paid yearly): Starter €29 (5
  leagues, 2,000 calls/entity/hour), Growth €99 (30 leagues), Pro €249 (120 leagues), Enterprise
  on request. A 14-day trial; the terms require a payment card for it.
- All plans include the same data features: lineups and formations, injuries and suspensions,
  coach profiles, live scores, events and statistics. Plans differ only in leagues and call
  capacity.
- Without the historical add-on, the three most recent seasons of each subscribed league; the
  add-on is a one-off payment from €29 and its depth varies by competition.
- Add-ons: xG from €15 per month (data from the 2024 season onwards; live xG €159 per month),
  odds and predictions, transfer rumours (€99 per month), news.
- Terms (Dutch law): storing, reproducing or redistributing the data needs Sportmonks' prior
  written consent; use is limited to a single domain; reselling is prohibited. Another clause
  limits Sportmonks materials to personal, non-commercial use; whether it covers API data is
  unclear.

Not verified:

- Whether confirmed transfers exist as data (only the rumours add-on is advertised).
- The homepage lists xG, odds and predictions among features "on every plan", while the pricing
  page lists them as add-ons.
- How the storage clause applies to caching in a database, which the documentation itself
  describes. This needs written confirmation from Sportmonks before adoption.

## API-Football (api-sports.io)

Its pages are behind a bot check that refuses automated readers, so nothing was read on the
provider's own site. From search results only (not verified): a free plan of 100 requests per day
with every endpoint, paid plans from about $19 per month with 7,500 requests per day, a daily quota
reset at 00:00 UTC, and a per-minute limit. Version 1 had an adapter for it; version 2 dropped it
because nothing used it. Read the pricing, coverage and terms pages in a browser before
considering it.

## Free and open sources

**football-data.co.uk** (verified: [data](https://www.football-data.co.uk/data.php),
[notes](https://www.football-data.co.uk/notes.txt),
[disclaimer](https://www.football-data.co.uk/disclaimer.php)): CSV and Excel files for 22 European
divisions from 1993/94, with match statistics for the major leagues from 2000/01 (all divisions
from 2017/18), bookmaker odds, and columns for home and away xG (which seasons have xG is not
stated). Updated at least twice a week. The data page says it is meant for private individuals,
not for commercial products or AI training, and for league match prediction. Suitable for
offline research and backtesting, not for redistribution in the app.

**StatsBomb open data** (verified: [repository](https://github.com/hudl/open-data) and its
user agreement, last updated 8 September 2023): event data and lineups (360 data for some
matches) for selected competitions and seasons, mostly historical. The agreement allows use for
analysis and research, forbids distributing the data to third parties and commercial
exploitation of the data or analysis derived from it, and requires the StatsBomb logo on
published analysis. Useful for offline xG research only.

**openfootball** (verified: [football.json](https://github.com/openfootball/football.json)):
fixtures and full-time results for the main European leagues from 2010/11, dedicated to the
public domain (CC0), updated daily. Safe to store and redistribute; no lineups, events or
statistics.

**TheSportsDB** (verified: [documentation](https://www.thesportsdb.com/documentation),
[pricing](https://www.thesportsdb.com/pricing),
[terms](https://www.thesportsdb.com/docs_terms_of_use.php), updated 14 December 2026): a public
test key with most queries limited (for example 5 lineups), 30 requests per minute; $9 per month
for 100 per minute and full data, $20 for 120. The free key is for development and testing only;
storing data from the official endpoints is allowed; attribution is welcome but optional.
Coverage depth for football was not verified.

**ClubElo**: its API documentation and terms could not be read (the documentation address served
the homepage). Third-party libraries describe a CSV API of club Elo ratings by date. Not verified;
Elo ratings can also be computed from historical results.

**FBref** (verified: Sports Reference [terms](https://www.sports-reference.com/termsofuse.html),
[data use](https://www.sports-reference.com/data_use.html),
[bot traffic](https://www.sports-reference.com/bot-traffic.html)): no API; automated access that
affects the site is prohibited without permission, FBref allows at most 10 requests a minute,
data that competes with their offerings and AI training are prohibited, and some datasets may not
be redistributed. Not a data source for the app.

**Transfermarkt, Understat, Opta / Stats Perform, Sportradar**: not reviewed (Transfermarkt's terms
page could not be fetched). Transfermarkt and Understat are commonly scraped and have no official
public API as far as is known; Opta and Sportradar sell enterprise contracts. Treat all of this as
assumption until checked.

Owner decisions after the football data foundation (26 December 2026, replacing the timing above):
- **Phase 1 continues with openly licensed data** (openfootball and Wikidata; OpenLigaDB for checks
  only). football-data.org's permissions do not block the historical import, which uses none of
  its data.
- **Contacting football-data.org is postponed.** Its integration stays as it is and is not
  extended. Synchronisation stays off.
- **API-Football research and any paid provider are deferred.**
- **Still unresolved**, and to be settled before football-data.org data is used for current-season
  collection, model training or wider publication: long-term storage and storage after a
  cancellation (R3), derived forecasts, model training, display beyond the attribution rule, a key
  for development (R2), and changes to the terms (R4). In the project's own data these operations
  are recorded as `unknown` and refused ([permissions](football-data-foundation.md#permissions)).

## Recommendation for Phase 1

Nothing here is implemented, and paid plans need a separate decision.

1. **Keep football-data.org for current fixtures and results.** It is free, already integrated
   and tested, and covers the competitions most likely to be added next. Its free plan has no
   lineups, injuries, transfers or xG.
2. **Build historical data from licence-friendly sources first.** Results from openfootball (CC0)
   can be stored and used anywhere. football-data.co.uk adds match statistics and odds for
   offline backtesting, within its private-use terms. Elo ratings can be computed from these
   results, so no rating provider is needed.
3. **Use StatsBomb open data only offline** for xG research, never in the app or redistributed.
4. **Decide on one paid provider only when a model needs it.** For lineups, injuries and
   managers, Sportmonks Starter (€29 per month) covers them, but its storage clause must first be
   cleared in writing. football-data.org's Deep Data (€29) adds lineups and squads but no
   injuries. API-Football must be read in a browser before it can be compared.
5. **Design ingestion around sources, not a provider.** Every stored row should record its source,
   licence and retrieval time (the provider scope already does part of this), so that data with
   different terms never mixes and can be removed if a subscription ends (football-data.org
   clause 9.1).
6. **Do not scrape** FBref, Transfermarkt or Understat.

Decisions for the owner: whether development may share the production token, and any paid plan (see
the licensing review above, decisions R2-R4). Crest images (R1) were replaced by team initials.

import { useMemo, useState } from 'react';
import { CalendarX2, Search } from 'lucide-react';
import { api } from '../services/api.js';
import { useApi } from '../hooks/useApi.js';
import MatchCard from '../components/MatchCard.jsx';
import DataSourceBadge from '../components/DataSourceBadge.jsx';
import { CardSkeletonGrid, EmptyState, ErrorState } from '../components/States.jsx';
import { dayHeading } from '../utils/format.js';

const TABS = [
  { value: 'upcoming', label: 'Upcoming' },
  { value: 'live', label: 'Live' },
  { value: 'finished', label: 'Results' },
  { value: 'all', label: 'All' },
];
const PAGE_SIZE = 30;

// Groups matches into [{ heading, matches }] by local calendar day.
function groupByDay(matches) {
  const groups = [];
  for (const match of matches) {
    const heading = dayHeading(match.kickoffAt);
    const last = groups[groups.length - 1];
    if (last && last.heading === heading) last.matches.push(match);
    else groups.push({ heading, matches: [match] });
  }
  return groups;
}

export default function DashboardPage() {
  const [status, setStatus] = useState('upcoming');
  const [round, setRound] = useState('');
  const [search, setSearch] = useState('');
  const [visible, setVisible] = useState(PAGE_SIZE);

  // Status and matchday are filtered by the API; the team search is instant, in the browser.
  const { data, meta, error, loading, reload } = useApi((signal) => api.getMatches({ status, round }, signal), [status, round]);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!data) return [];
    return term ? data.filter((m) => `${m.homeTeam} ${m.awayTeam}`.toLowerCase().includes(term)) : data;
  }, [data, search]);

  const showFeatured = status === 'upcoming' && !round && !search && filtered.length > 3;
  const featured = showFeatured ? filtered.slice(0, 3) : [];
  const rest = showFeatured ? filtered.slice(3) : filtered;
  const groups = groupByDay(rest.slice(0, visible));
  const competition = data?.[0]?.competition;
  const competitionLogo = data?.[0]?.competitionLogo;

  function changeTab(value) {
    setStatus(value);
    setVisible(PAGE_SIZE);
  }

  return (
    <div className="container-page py-8 sm:py-10">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="eyebrow flex items-center gap-2">
            {competitionLogo && <img src={competitionLogo} alt="" className="h-5 w-5 rounded-sm bg-white object-contain p-px" />}
            {competition || 'Fixtures'} {meta?.season && `· ${meta.season}/${String(meta.season + 1).slice(-2)}`}
          </p>
          <h1 className="mt-1 text-5xl sm:text-6xl">Match Centre</h1>
        </div>
        <DataSourceBadge meta={meta} />
      </header>

      {/* Filters */}
      <section aria-label="Filter matches" className="mt-6 flex flex-col gap-3 border-y border-pitch-700 py-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex gap-1 overflow-x-auto rounded-md bg-pitch-800 p-1" role="group" aria-label="Match status">
          {TABS.map((tab) => (
            <button
              key={tab.value}
              type="button"
              aria-pressed={status === tab.value}
              onClick={() => changeTab(tab.value)}
              className={`rounded px-4 py-1.5 text-sm font-semibold whitespace-nowrap transition-colors ${
                status === tab.value ? 'bg-lime text-pitch-900' : 'text-muted hover:text-ink'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <div className="flex flex-col gap-2 sm:flex-row">
          <label className="relative sm:w-64">
            <span className="sr-only">Search teams</span>
            <Search size={16} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden="true" />
            <input
              type="search"
              className="input pl-9"
              placeholder="Search a team"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </label>
          <label className="sm:w-56">
            <span className="sr-only">Matchday</span>
            <select className="input" value={round} onChange={(event) => setRound(event.target.value)}>
              <option value="">All matchdays</option>
              {(meta?.rounds || []).map((r) => (
                <option key={r} value={r}>
                  {r.replace('Regular Season - ', 'Matchday ')}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      <div className="mt-8" aria-live="polite" aria-busy={loading}>
        {loading && <CardSkeletonGrid />}
        {!loading && error && <ErrorState title="Fixtures unavailable" error={error} onRetry={reload} />}
        {!loading && !error && filtered.length === 0 && (
          <EmptyState
            icon={CalendarX2}
            title={status === 'live' ? 'No live matches' : 'No matches found'}
            message={
              search
                ? `Nothing matches “${search}”. Try another team name.`
                : status === 'live'
                  ? 'Nothing is being played right now. Check upcoming fixtures instead.'
                  : 'Try another filter.'
            }
            action={
              status !== 'upcoming' || search || round ? (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setSearch('');
                    setRound('');
                    changeTab('upcoming');
                  }}
                >
                  Show upcoming fixtures
                </button>
              ) : null
            }
          />
        )}

        {!loading && !error && filtered.length > 0 && (
          <div className="space-y-10">
            {featured.length > 0 && (
              <section aria-labelledby="featured-heading">
                <h2 id="featured-heading" className="mb-3 text-2xl">
                  Next up
                </h2>
                <div className="grid gap-3 md:grid-cols-3">
                  {featured.map((match) => (
                    <MatchCard key={match.id} match={match} featured />
                  ))}
                </div>
              </section>
            )}

            {groups.map((group) => (
              <section key={group.heading} aria-label={group.heading}>
                <h2 className="mb-3 flex items-center gap-3 text-xl text-muted">
                  {group.heading}
                  <span className="h-px flex-1 bg-pitch-700" aria-hidden="true" />
                </h2>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {group.matches.map((match) => (
                    <MatchCard key={match.id} match={match} />
                  ))}
                </div>
              </section>
            ))}

            {rest.length > visible && (
              <div className="text-center">
                <button type="button" className="btn-secondary" onClick={() => setVisible((v) => v + PAGE_SIZE)}>
                  Show more matches ({rest.length - visible} remaining)
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

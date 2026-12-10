import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { api } from '../services/api.js';
import { useApi } from '../hooks/useApi.js';
import MatchRow from '../components/MatchRow.jsx';
import DataSourceBadge from '../components/DataSourceBadge.jsx';
import { EmptyState, ErrorState, RowSkeletonList } from '../components/States.jsx';
import { currentRound, dayHeading, isFinished, isLive, isUpcoming, roundLabel, roundNumber } from '../utils/format.js';

const STATUS_FILTERS = [
  { value: 'all', label: 'All' },
  { value: 'upcoming', label: 'Upcoming' },
  { value: 'finished', label: 'Results' },
  { value: 'live', label: 'Live' },
];

const STATUS_TEST = {
  all: () => true,
  upcoming: (m) => isUpcoming(m.status),
  finished: (m) => isFinished(m.status),
  live: (m) => isLive(m.status),
};

// Groups matches into [{ heading, matches }] by local calendar day.
function groupByDay(matches) {
  const groups = [];
  for (const match of matches) {
    const heading = dayHeading(match.kickoffAt);
    const last = groups.at(-1);
    if (last && last.heading === heading) last.matches.push(match);
    else groups.push({ heading, matches: [match] });
  }
  return groups;
}

function dateRange(matches) {
  if (!matches.length) return '';
  const fmt = (iso) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  const first = fmt(matches[0].kickoffAt);
  const last = fmt(matches.at(-1).kickoffAt);
  return first === last ? first : `${first} – ${last}`;
}

function MatchweekStepper({ rounds, value, onChange, range }) {
  const index = rounds.indexOf(value);
  return (
    <div className="flex items-center gap-1">
      <button
        type="button"
        className="btn-ghost h-9 w-9 px-0"
        onClick={() => onChange(rounds[index - 1])}
        disabled={index <= 0}
        aria-label="Previous matchweek"
      >
        <ChevronLeft size={18} aria-hidden="true" />
      </button>
      <label className="relative">
        <span className="sr-only">Matchweek</span>
        <select
          className="h-9 cursor-pointer appearance-none rounded-(--radius-control) bg-transparent px-2 text-center text-[15px] font-semibold text-ink hover:bg-pitch-800"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        >
          {rounds.map((round) => (
            <option key={round} value={round} className="bg-pitch-800">
              {roundLabel(round)}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        className="btn-ghost h-9 w-9 px-0"
        onClick={() => onChange(rounds[index + 1])}
        disabled={index === -1 || index >= rounds.length - 1}
        aria-label="Next matchweek"
      >
        <ChevronRight size={18} aria-hidden="true" />
      </button>
      {range && <span className="meta ml-1 hidden whitespace-nowrap sm:inline">{range}</span>}
    </div>
  );
}

export default function DashboardPage() {
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState('');

  // One request returns the whole season (served from the server's cache); filtering happens here.
  const { data, meta, error, loading, reload } = useApi((signal) => api.getMatches({}, signal), []);
  const matches = useMemo(() => data || [], [data]);

  const rounds = useMemo(
    () => [...new Set(matches.map((m) => m.round).filter(Boolean))].sort((a, b) => roundNumber(a) - roundNumber(b)),
    [matches],
  );
  const defaultRound = useMemo(() => currentRound(matches), [matches]);
  const requestedRound = params.get('week') ? rounds.find((r) => String(roundNumber(r)) === params.get('week')) : null;
  const round = requestedRound || defaultRound;
  const status = STATUS_TEST[params.get('status')] ? params.get('status') : 'all';
  const term = search.trim().toLowerCase();
  const seasonWide = Boolean(term) || status === 'live';

  const visible = useMemo(() => {
    const list = matches.filter(
      (m) =>
        STATUS_TEST[status](m) &&
        (seasonWide || m.round === round) &&
        (!term || `${m.homeTeam} ${m.awayTeam}`.toLowerCase().includes(term)),
    );
    return seasonWide && status === 'finished' ? list.reverse() : list; // latest results first when searching
  }, [matches, status, round, term, seasonWide]);

  const groups = groupByDay(visible);
  const weekMatches = matches.filter((m) => m.round === round);
  const competition = matches[0]?.competition;
  const competitionLogo = matches[0]?.competitionLogo;

  function update(next) {
    const merged = new URLSearchParams(params);
    Object.entries(next).forEach(([key, value]) => (value ? merged.set(key, value) : merged.delete(key)));
    setParams(merged, { replace: true });
  }
  const setRound = (value) => update({ week: value === defaultRound ? null : String(roundNumber(value)) });
  const setStatus = (value) => update({ status: value === 'all' ? null : value });

  return (
    <div className="container-page py-6 sm:py-8">
      <div className="mx-auto max-w-3xl">
        <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="page-title">Matches</h1>
            <p className="meta mt-1 flex items-center gap-2">
              {competitionLogo && <img src={competitionLogo} alt="" className="h-4 w-4 rounded-sm bg-white object-contain p-px" />}
              {competition || 'Premier League'}
              {meta?.season && ` · ${meta.season}/${String(meta.season + 1).slice(-2)}`}
            </p>
          </div>
          <DataSourceBadge meta={meta} className="sm:text-right" />
        </header>

        {/* Toolbar */}
        <section aria-label="Filter matches" className="mt-5 flex flex-col gap-3 border-y border-pitch-700 py-3 md:flex-row md:items-center md:justify-between">
          <div className={seasonWide ? 'opacity-40' : ''}>
            {rounds.length > 0 && (
              <MatchweekStepper rounds={rounds} value={round} onChange={setRound} range={dateRange(weekMatches)} />
            )}
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <div className="segmented overflow-x-auto" role="group" aria-label="Match status">
              {STATUS_FILTERS.map((filter) => (
                <button key={filter.value} type="button" aria-pressed={status === filter.value} onClick={() => setStatus(filter.value)}>
                  {filter.label}
                </button>
              ))}
            </div>
            <label className="relative sm:w-52">
              <span className="sr-only">Search teams</span>
              <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-subtle" aria-hidden="true" />
              <input type="search" className="input py-1.5 pl-8" placeholder="Search teams" value={search} onChange={(event) => setSearch(event.target.value)} />
            </label>
          </div>
        </section>

        {seasonWide && !loading && !error && (
          <p className="meta mt-3" role="status">
            {visible.length} {visible.length === 1 ? 'match' : 'matches'} across the season
            {term && <> for “{search.trim()}”</>}
          </p>
        )}

        <div className="mt-5 space-y-5" aria-live="polite" aria-busy={loading}>
          {loading && <RowSkeletonList count={10} />}
          {!loading && error && <ErrorState title="Matches unavailable" error={error} onRetry={reload} />}
          {!loading && !error && visible.length === 0 && (
            <EmptyState
              title={status === 'live' ? 'No live matches' : 'No matches found'}
              message={
                term
                  ? `Nothing matches “${search.trim()}”. Try another team name.`
                  : status === 'live'
                    ? 'Nothing is being played right now.'
                    : `No ${status === 'finished' ? 'results' : 'upcoming matches'} in ${roundLabel(round).toLowerCase()}.`
              }
              action={
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setSearch('');
                    setParams({}, { replace: true });
                  }}
                >
                  Back to this week’s matches
                </button>
              }
            />
          )}

          {!loading &&
            !error &&
            groups.map((group) => (
              <section key={group.heading} aria-labelledby={`day-${group.matches[0].id}`}>
                <h2 id={`day-${group.matches[0].id}`} className="mb-2 px-1 text-[13px] font-medium text-muted">
                  {group.heading}
                  {seasonWide && group.matches[0].round && <span className="text-subtle"> · {roundLabel(group.matches[0].round)}</span>}
                </h2>
                <div className="list-panel">
                  {group.matches.map((match) => (
                    <MatchRow key={match.id} match={match} />
                  ))}
                </div>
              </section>
            ))}
        </div>
      </div>
    </div>
  );
}

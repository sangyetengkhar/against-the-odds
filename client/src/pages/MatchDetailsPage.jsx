import { useEffect, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, Info, MapPin, XCircle } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Cell, Legend, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api } from '../services/api.js';
import { useApi } from '../hooks/useApi.js';
import { useAuth } from '../context/AuthContext.jsx';
import TeamCrest from '../components/TeamCrest.jsx';
import StatusBadge from '../components/StatusBadge.jsx';
import ProbabilityBar from '../components/ProbabilityBar.jsx';
import FormGuide from '../components/FormGuide.jsx';
import PredictionForm from '../components/PredictionForm.jsx';
import DataSourceBadge from '../components/DataSourceBadge.jsx';
import { ErrorState, Skeleton, Spinner } from '../components/States.jsx';
import { actualOutcome, formatDate, formatDateTime, formatTime, isFinished, isLive, isUpcoming, outcomeLabel } from '../utils/format.js';

const LIME = '#C7FA54';
const SKY = '#7DD3FC';
const GRID = '#22362b';
const MUTED = '#94A39A';

const tooltipStyle = {
  contentStyle: { background: '#101914', border: '1px solid #2f4739', borderRadius: 6, fontSize: 12 },
  labelStyle: { color: '#F5F7F5', fontWeight: 600 },
  itemStyle: { color: '#F5F7F5' },
  cursor: { fill: 'rgba(199,250,84,0.05)' },
};

function Section({ title, eyebrow, children, className = '' }) {
  return (
    <section className={`card p-5 sm:p-6 ${className}`}>
      {eyebrow && <p className="eyebrow">{eyebrow}</p>}
      <h2 className="mt-0.5 mb-5 text-3xl">{title}</h2>
      {children}
    </section>
  );
}

function Scoreboard({ match }) {
  const showScore = isFinished(match.status) || isLive(match.status);
  return (
    <section className="pitch-lines relative overflow-hidden border-b border-pitch-700 bg-pitch-950" aria-label="Match summary">
      <div className="container-page py-8 sm:py-12">
        <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-center text-sm text-muted">
          {match.competitionLogo && <img src={match.competitionLogo} alt="" className="h-5 w-5 rounded-sm bg-white object-contain p-px" />}
          <span className="font-medium text-ink">{match.competition}</span>
          {match.round && <span>· {match.round.replace('Regular Season - ', 'Matchday ')}</span>}
        </div>

        <div className="mt-6 grid grid-cols-[1fr_auto_1fr] items-center gap-3 sm:gap-8">
          <div className="flex flex-col items-center gap-3 text-center">
            <TeamCrest name={match.homeTeam} logo={match.homeTeamLogo} size="xl" />
            <h1 className="text-2xl leading-none sm:text-4xl lg:text-5xl">{match.homeTeam}</h1>
            <span className="text-xs tracking-widest text-muted uppercase">Home</span>
          </div>

          <div className="flex min-w-24 flex-col items-center gap-2 text-center">
            {showScore ? (
              <>
                <div className="stat-number text-5xl leading-none sm:text-7xl">
                  {match.homeScore}
                  <span className="mx-2 text-muted">–</span>
                  {match.awayScore}
                </div>
                <StatusBadge status={match.status} />
              </>
            ) : (
              <>
                <div className="stat-number text-3xl leading-none whitespace-nowrap text-lime sm:text-6xl">{formatTime(match.kickoffAt)}</div>
                <div className="text-sm text-muted">{formatDate(match.kickoffAt)}</div>
                <StatusBadge status={match.status} />
              </>
            )}
          </div>

          <div className="flex flex-col items-center gap-3 text-center">
            <TeamCrest name={match.awayTeam} logo={match.awayTeamLogo} size="xl" />
            <h2 className="text-2xl leading-none sm:text-4xl lg:text-5xl">{match.awayTeam}</h2>
            <span className="text-xs tracking-widest text-muted uppercase">Away</span>
          </div>
        </div>

        <div className="mt-6 flex flex-wrap justify-center gap-x-5 gap-y-1 text-xs text-muted">
          <span>{formatDateTime(match.kickoffAt)}</span>
          {match.venue && (
            <span className="flex items-center gap-1">
              <MapPin size={13} aria-hidden="true" /> {match.venue}
            </span>
          )}
        </div>
      </div>
    </section>
  );
}

function StatTile({ label, value, hint }) {
  return (
    <div className="rounded-md border border-pitch-700 bg-pitch-900 p-4">
      <p className="eyebrow">{label}</p>
      <p className="stat-number mt-1 text-3xl leading-none">{value}</p>
      {hint && <p className="mt-1.5 text-xs text-muted">{hint}</p>}
    </div>
  );
}

function Forecast({ match, analysis }) {
  const actual = actualOutcome(match);
  const modelWasRight = actual && actual === analysis.likelyOutcome;
  return (
    <Section eyebrow="Statistical estimate" title="Match forecast">
      <ProbabilityBar probabilities={analysis.probabilities} homeTeam={match.homeTeam} awayTeam={match.awayTeam} size="lg" />

      <div className="mt-6 grid gap-3 sm:grid-cols-3">
        <StatTile
          label="Predicted score"
          value={`${analysis.predictedScore.home} – ${analysis.predictedScore.away}`}
          hint="Most likely scoreline for the favoured outcome"
        />
        <StatTile
          label="Expected goals"
          value={`${analysis.expectedGoals.home.toFixed(1)} – ${analysis.expectedGoals.away.toFixed(1)}`}
          hint="Average goals the model expects"
        />
        <StatTile label="Data confidence" value={<span className="capitalize">{analysis.confidence.level}</span>} hint={analysis.confidence.reason} />
      </div>

      <p className="mt-6 text-[15px] leading-relaxed text-ink/90">{analysis.summary}</p>

      {actual && (
        <p
          className={`mt-4 flex items-center gap-2 rounded-md border px-3 py-2 text-sm ${
            modelWasRight ? 'border-lime/30 bg-lime/5 text-lime' : 'border-pitch-600 text-muted'
          }`}
        >
          {modelWasRight ? <CheckCircle2 size={16} aria-hidden="true" /> : <XCircle size={16} aria-hidden="true" />}
          Result: {outcomeLabel(actual, match)}. The model {modelWasRight ? 'called it correctly' : `leaned towards ${outcomeLabel(analysis.likelyOutcome, match).toLowerCase()}`}.
        </p>
      )}

      <p className="mt-4 flex items-start gap-2 text-xs text-muted">
        <Info size={14} className="mt-px shrink-0" aria-hidden="true" />
        {analysis.disclaimer}
      </p>
    </Section>
  );
}

function FactorBreakdown({ match, analysis }) {
  const chartData = analysis.factors.map((f) => ({
    name: f.label,
    value: Math.round(f.contribution * 1000) / 10, // percentage points of edge
    available: f.available,
  }));
  // Symmetric axis rounded up to a multiple of 5 so zero sits in the middle.
  const max = Math.ceil(Math.max(5, ...chartData.map((d) => Math.abs(d.value))) / 5) * 5;
  const ticks = [-max, -max / 2, 0, max / 2, max];

  return (
    <Section eyebrow="Why the model thinks this" title="Factor breakdown">
      <div className="mb-2 flex justify-between text-xs font-medium">
        <span className="text-sky">← Favours {match.awayTeam}</span>
        <span className="text-lime">Favours {match.homeTeam} →</span>
      </div>
      <div className="h-56" aria-hidden="true">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={chartData} layout="vertical" margin={{ top: 0, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid horizontal={false} stroke={GRID} />
            <XAxis type="number" domain={[-max, max]} ticks={ticks} tick={{ fill: MUTED, fontSize: 11 }} tickFormatter={(v) => `${v > 0 ? '+' : ''}${v}`} stroke={GRID} />
            <YAxis type="category" dataKey="name" width={112} tick={{ fill: '#F5F7F5', fontSize: 12 }} stroke={GRID} />
            <ReferenceLine x={0} stroke={MUTED} />
            <Tooltip {...tooltipStyle} formatter={(v) => [`${v > 0 ? '+' : ''}${v} pts`, 'Contribution']} />
            <Bar dataKey="value" radius={[2, 2, 2, 2]} barSize={18}>
              {chartData.map((d) => (
                <Cell key={d.name} fill={!d.available ? GRID : d.value >= 0 ? LIME : SKY} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>

      <ul className="mt-5 divide-y divide-pitch-700 border-t border-pitch-700">
        {analysis.factors.map((f) => (
          <li key={f.key} className="grid gap-1 py-3 sm:grid-cols-[9rem_1fr_auto] sm:items-center sm:gap-4">
            <span className="text-sm font-semibold">{f.label}</span>
            <span className="text-sm text-muted">{f.explanation}</span>
            <span className="text-xs whitespace-nowrap text-muted tabular-nums">
              weight {Math.round(f.appliedWeight * 100)}%
              {f.appliedWeight !== f.baseWeight && <span className="opacity-60"> (base {Math.round(f.baseWeight * 100)}%)</span>}
            </span>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function TeamComparison({ match, analysis }) {
  const { home, away } = analysis.teams;
  const chartData = [
    { name: 'Scored / game', home: home.goalsForPerGame ?? 0, away: away.goalsForPerGame ?? 0 },
    { name: 'Conceded / game', home: home.goalsAgainstPerGame ?? 0, away: away.goalsAgainstPerGame ?? 0 },
    { name: 'Pts / game (last 5)', home: home.recentPointsPerGame ?? 0, away: away.recentPointsPerGame ?? 0 },
  ];
  const rows = [
    { label: 'Played', home: home.matchesPlayed, away: away.matchesPlayed },
    { label: 'Won – Drawn – Lost', home: `${home.wins}–${home.draws}–${home.losses}`, away: `${away.wins}–${away.draws}–${away.losses}` },
    { label: 'Goals for', home: home.goalsFor, away: away.goalsFor },
    { label: 'Goals against', home: home.goalsAgainst, away: away.goalsAgainst },
  ];

  return (
    <Section eyebrow="This season, before kickoff" title="Team comparison">
      <div className="h-60" aria-hidden="true">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={chartData} margin={{ top: 4, right: 4, bottom: 0, left: -20 }}>
            <CartesianGrid vertical={false} stroke={GRID} />
            <XAxis dataKey="name" tick={{ fill: MUTED, fontSize: 11 }} stroke={GRID} interval={0} />
            <YAxis tick={{ fill: MUTED, fontSize: 11 }} stroke={GRID} allowDecimals />
            <Tooltip {...tooltipStyle} />
            <Legend wrapperStyle={{ fontSize: 12, color: MUTED }} />
            <Bar dataKey="home" name={match.homeTeam} fill={LIME} radius={[2, 2, 0, 0]} />
            <Bar dataKey="away" name={match.awayTeam} fill={SKY} radius={[2, 2, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </div>

      <table className="mt-5 w-full text-sm">
        <caption className="sr-only">Season statistics for both teams</caption>
        <thead>
          <tr className="border-b border-pitch-700 text-xs text-muted">
            <th scope="col" className="py-2 text-left font-semibold text-lime">{match.homeTeam}</th>
            <th scope="col" className="py-2 text-center font-normal">Stat</th>
            <th scope="col" className="py-2 text-right font-semibold text-sky">{match.awayTeam}</th>
          </tr>
        </thead>
        <tbody>
          <tr className="border-b border-pitch-700">
            <td className="py-2.5"><FormGuide form={home.form} /></td>
            <th scope="row" className="py-2.5 text-center text-xs font-normal text-muted">Form</th>
            <td className="py-2.5"><div className="flex justify-end"><FormGuide form={away.form} /></div></td>
          </tr>
          {rows.map((row) => (
            <tr key={row.label} className="border-b border-pitch-700 last:border-0">
              <td className="stat-number py-2.5 text-lg">{row.home}</td>
              <th scope="row" className="py-2.5 text-center text-xs font-normal text-muted">{row.label}</th>
              <td className="stat-number py-2.5 text-right text-lg">{row.away}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}

function RecentMatches({ title, team }) {
  return (
    <div>
      <h3 className="mb-3 text-xl">{title}</h3>
      {team.recentMatches.length === 0 ? (
        <p className="text-sm text-muted">No finished matches yet this season.</p>
      ) : (
        <ul className="space-y-2">
          {team.recentMatches.map((m) => (
            <li key={m.matchId} className="flex items-center gap-3 rounded-md bg-pitch-900 px-3 py-2 text-sm">
              <span
                className={`grid h-6 w-6 shrink-0 place-items-center rounded-sm font-display text-xs font-bold ${
                  m.result === 'W' ? 'bg-lime text-pitch-900' : m.result === 'D' ? 'bg-draw' : 'bg-danger/80 text-pitch-900'
                }`}
              >
                {m.result}
              </span>
              <span className="w-5 text-xs text-muted">{m.venue === 'H' ? 'vs' : '@'}</span>
              <TeamCrest name={m.opponent} logo={m.opponentLogo} size="sm" />
              <span className="flex-1 truncate">{m.opponent}</span>
              <span className="stat-number text-base">
                {m.scored}–{m.conceded}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function HeadToHead({ match, analysis, source }) {
  const h2h = analysis.headToHead;
  return (
    <Section eyebrow={`Last ${h2h.meetings || 0} meetings`} title="Head to head">
      {h2h.meetings === 0 ? (
        <p className="text-sm text-muted">
          {source === 'unavailable'
            ? 'Head-to-head history could not be loaded from the data provider, so this factor was left out of the forecast.'
            : 'These teams have no recorded meetings in the available data.'}
        </p>
      ) : (
        <>
          <div className="grid grid-cols-3 text-center">
            <div>
              <p className="stat-number text-4xl text-lime">{h2h.homeWins}</p>
              <p className="truncate text-xs text-muted">{match.homeTeam} wins</p>
            </div>
            <div>
              <p className="stat-number text-4xl text-muted">{h2h.draws}</p>
              <p className="text-xs text-muted">Draws</p>
            </div>
            <div>
              <p className="stat-number text-4xl text-sky">{h2h.awayWins}</p>
              <p className="truncate text-xs text-muted">{match.awayTeam} wins</p>
            </div>
          </div>
          <ul className="mt-5 divide-y divide-pitch-700 border-t border-pitch-700">
            {h2h.recent.map((m) => (
              <li key={m.kickoffAt} className="grid grid-cols-[5.5rem_1fr_auto_1fr] items-center gap-2 py-2.5 text-sm">
                <span className="text-xs text-muted">{formatDate(m.kickoffAt, { weekday: undefined, year: 'numeric' })}</span>
                <span className="truncate text-right">{m.homeTeam}</span>
                <span className="stat-number rounded bg-pitch-900 px-2 text-base">
                  {m.homeScore}–{m.awayScore}
                </span>
                <span className="truncate">{m.awayTeam}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Section>
  );
}

function YourPrediction({ match }) {
  const { isAuthenticated } = useAuth();
  const location = useLocation();
  const [prediction, setPrediction] = useState(undefined); // undefined = loading
  const [loadError, setLoadError] = useState(null);
  const [flash, setFlash] = useState('');
  const locked = !isUpcoming(match.status) || new Date(match.kickoffAt) <= new Date();

  useEffect(() => {
    if (!isAuthenticated) return undefined;
    const controller = new AbortController();
    api
      .getPredictionForMatch(match.id, controller.signal)
      .then(({ data }) => setPrediction(data[0] || null))
      .catch((error) => error.name !== 'AbortError' && setLoadError(error));
    return () => controller.abort();
  }, [isAuthenticated, match.id]);

  let body;
  if (!isAuthenticated) {
    body = (
      <div>
        <p className="text-sm text-muted">Log in to save your own prediction for this match and track how you do.</p>
        <div className="mt-4 flex gap-2">
          <Link to="/login" state={{ from: location.pathname }} className="btn-primary flex-1">Log in</Link>
          <Link to="/register" state={{ from: location.pathname }} className="btn-secondary flex-1">Sign up</Link>
        </div>
      </div>
    );
  } else if (loadError) {
    body = <p role="alert" className="text-sm text-danger">{loadError.message}</p>;
  } else if (prediction === undefined) {
    body = <Spinner label="Loading your prediction" />;
  } else {
    body = (
      <PredictionForm
        key={prediction?.id ?? 'new'}
        match={match}
        prediction={prediction}
        locked={locked}
        onSaved={(saved) => {
          setFlash(prediction ? 'Prediction updated.' : 'Prediction saved.');
          setPrediction(saved);
        }}
        onDeleted={() => {
          setFlash('Prediction deleted.');
          setPrediction(null);
        }}
      />
    );
  }

  return (
    <section className="card relative overflow-hidden p-5 sm:p-6" aria-labelledby="your-prediction">
      <span className="absolute inset-x-0 top-0 h-0.5 bg-lime" aria-hidden="true" />
      <p className="eyebrow">Your call</p>
      <h2 id="your-prediction" className="mt-0.5 mb-5 text-3xl">Make a prediction</h2>
      {body}
      {flash && (
        <p role="status" className="mt-3 flex items-center gap-1.5 text-sm text-lime">
          <CheckCircle2 size={15} aria-hidden="true" /> {flash}
        </p>
      )}
      {isAuthenticated && (
        <Link to="/predictions" className="mt-5 inline-block text-xs font-medium text-muted hover:text-lime">
          View all my predictions →
        </Link>
      )}
    </section>
  );
}

function LoadingView() {
  return (
    <div role="status" aria-label="Loading match analysis">
      <div className="border-b border-pitch-700 bg-pitch-950">
        <div className="container-page flex items-center justify-center gap-8 py-14">
          <Skeleton className="h-24 w-24 rounded-full" />
          <Skeleton className="h-14 w-28" />
          <Skeleton className="h-24 w-24 rounded-full" />
        </div>
      </div>
      <div className="container-page mt-8 grid gap-6 lg:grid-cols-3">
        <Skeleton className="h-96 lg:col-span-2" />
        <Skeleton className="h-72" />
      </div>
    </div>
  );
}

export default function MatchDetailsPage() {
  const { id } = useParams();
  const { data, meta, error, loading, reload } = useApi((signal) => api.getAnalysis(id, signal), [id]);

  if (loading) return <LoadingView />;
  if (error) {
    return (
      <div className="container-page py-12">
        <ErrorState title={error.status === 404 ? 'Match not found' : 'Analysis unavailable'} error={error} onRetry={error.status === 404 ? undefined : reload} />
        <div className="mt-6 text-center">
          <Link to="/dashboard" className="btn-ghost"><ArrowLeft size={16} aria-hidden="true" /> Back to fixtures</Link>
        </div>
      </div>
    );
  }

  const { match, analysis } = data;

  return (
    <div className="animate-fade-up">
      <div className="container-page flex flex-wrap items-center justify-between gap-3 py-4">
        <Link to="/dashboard" className="btn-ghost -ml-3"><ArrowLeft size={16} aria-hidden="true" /> All fixtures</Link>
        <DataSourceBadge meta={meta} />
      </div>
      <Scoreboard match={match} />

      <div className="container-page mt-8 grid items-start gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Forecast match={match} analysis={analysis} />
          <FactorBreakdown match={match} analysis={analysis} />
          <TeamComparison match={match} analysis={analysis} />
          <Section eyebrow="Last five league matches" title="Recent results">
            <div className="grid gap-6 md:grid-cols-2">
              <RecentMatches title={match.homeTeam} team={analysis.teams.home} />
              <RecentMatches title={match.awayTeam} team={analysis.teams.away} />
            </div>
          </Section>
          <HeadToHead match={match} analysis={analysis} source={meta?.headToHeadSource} />
        </div>

        <aside className="space-y-6 lg:sticky lg:top-24">
          <YourPrediction match={match} />
          <section className="card p-5 text-sm">
            <h2 className="mb-3 text-xl">How the model works</h2>
            <p className="text-muted">
              Five weighted factors give one side an edge. That edge splits the expected goals, and a Poisson goal model turns them
              into win, draw and loss probabilities. Missing data is skipped and its weight shared out.
            </p>
            <ul className="mt-4 space-y-2">
              {analysis.factors.map((f) => (
                <li key={f.key} className="flex items-center gap-3">
                  <span className="w-28 text-xs text-muted">{f.label}</span>
                  <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-pitch-700">
                    <span className="block h-full bg-lime" style={{ width: `${f.baseWeight * 100 * 2.5}%` }} />
                  </span>
                  <span className="w-9 text-right text-xs tabular-nums">{Math.round(f.baseWeight * 100)}%</span>
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}

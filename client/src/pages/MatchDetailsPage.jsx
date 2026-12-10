import { useEffect, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, XCircle } from 'lucide-react';
import { api } from '../services/api.js';
import { useApi } from '../hooks/useApi.js';
import { useAuth } from '../context/AuthContext.jsx';
import TeamCrest from '../components/TeamCrest.jsx';
import StatusBadge from '../components/StatusBadge.jsx';
import ProbabilityBar from '../components/ProbabilityBar.jsx';
import FormGuide from '../components/FormGuide.jsx';
import PredictionForm from '../components/PredictionForm.jsx';
import DataSourceBadge from '../components/DataSourceBadge.jsx';
import ModelExplainer from '../components/ModelExplainer.jsx';
import { ErrorState, Skeleton, Spinner } from '../components/States.jsx';
import { actualOutcome, formatDate, formatTime, hasScore, isUpcoming, outcomeLabel, roundLabel } from '../utils/format.js';

const capitalise = (text = '') => text.replace(/^./, (c) => c.toUpperCase());
const signed = (value) => (value > 0 ? `+${value}` : value < 0 ? `−${Math.abs(value)}` : '0');
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// A page section: heading plus content, separated from the previous one by a thin rule (no boxes).
function Section({ title, note, children, first = false, labelId }) {
  return (
    <section className={first ? '' : 'border-t border-pitch-700 pt-6'} aria-labelledby={labelId}>
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id={labelId} className="section-title">
          {title}
        </h2>
        {note && <p className="meta">{note}</p>}
      </div>
      {children}
    </section>
  );
}

function HeaderTeam({ name, logo, side }) {
  return (
    <div className="flex min-w-0 flex-col items-center gap-2.5 text-center">
      <TeamCrest name={name} logo={logo} size="xl" />
      <p className="text-lg leading-tight font-semibold sm:text-xl">{name}</p>
      <p className="meta -mt-1.5">{side}</p>
    </div>
  );
}

function MatchHeader({ match }) {
  const scored = hasScore(match);
  return (
    <header className="border-b border-pitch-700 pb-7">
      <p className="meta flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-center">
        {match.competitionLogo && <img src={match.competitionLogo} alt="" className="h-4 w-4 rounded-sm bg-white object-contain p-px" />}
        <span className="text-muted">{match.competition}</span>
        {match.round && <span>· {roundLabel(match.round)}</span>}
        <span>· {formatDate(match.kickoffAt)}</span>
        {match.venue && <span>· {match.venue}</span>}
      </p>

      <div className="mt-6 grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-3 sm:gap-8">
        <HeaderTeam name={match.homeTeam} logo={match.homeTeamLogo} side="Home" />
        <div className="flex min-w-24 flex-col items-center gap-2 text-center">
          {scored ? (
            <p className="stat-number text-[3.25rem] leading-none whitespace-nowrap sm:text-[3.75rem]">
              {match.homeScore}
              <span className="mx-2 text-subtle">–</span>
              {match.awayScore}
            </p>
          ) : (
            <p className="stat-number text-[2.5rem] leading-none whitespace-nowrap sm:text-[3rem]">
              {match.status === 'TBD' ? 'TBC' : formatTime(match.kickoffAt)}
            </p>
          )}
          <StatusBadge status={match.status} />
        </div>
        <HeaderTeam name={match.awayTeam} logo={match.awayTeamLogo} side="Away" />
      </div>
    </header>
  );
}

function Figure({ label, value, hint, display = false }) {
  return (
    <div>
      <dt className="meta">{label}</dt>
      <dd className={`mt-1 leading-none text-ink ${display ? 'stat-number text-[1.75rem]' : 'text-[15px] font-medium'}`}>{value}</dd>
      {hint && <p className="mt-1.5 text-[13px] leading-snug text-subtle">{hint}</p>}
    </div>
  );
}

function Forecast({ match, analysis }) {
  const actual = actualOutcome(match);
  const modelWasRight = actual && actual === analysis.likelyOutcome;
  return (
    <Section first title="Forecast" labelId="forecast" note="Statistical estimate">
      <ProbabilityBar
        probabilities={analysis.probabilities}
        homeTeam={match.homeTeam}
        awayTeam={match.awayTeam}
        size="lg"
        pick={analysis.likelyOutcome}
      />

      <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3">
        <Figure display label="Predicted score" value={`${analysis.predictedScore.home} – ${analysis.predictedScore.away}`} />
        <Figure
          display
          label="Expected goals"
          value={`${analysis.expectedGoals.home.toFixed(1)} – ${analysis.expectedGoals.away.toFixed(1)}`}
        />
        <div className="col-span-2 sm:col-span-1">
          <Figure label="Data confidence" value={capitalise(analysis.confidence.level)} hint={analysis.confidence.reason} />
        </div>
      </dl>

      <p className="mt-5 text-[15px] text-ink">{analysis.summary}</p>

      {actual && (
        <p className={`mt-3 flex items-center gap-2 text-sm ${modelWasRight ? 'text-lime' : 'text-muted'}`}>
          {modelWasRight ? <CheckCircle2 size={16} aria-hidden="true" /> : <XCircle size={16} aria-hidden="true" />}
          Result: {outcomeLabel(actual, match)}. The model{' '}
          {modelWasRight ? 'called it correctly' : `leaned towards ${analysis.likelyOutcome === 'DRAW' ? 'a draw' : outcomeLabel(analysis.likelyOutcome, match)}`}.
        </p>
      )}
      <p className="meta mt-3">{analysis.disclaimer}</p>
      {/* Room reserved for a future scoreline-probability heatmap. */}
    </Section>
  );
}

/** Each factor's contribution as a bar growing left (favours away) or right (favours home) from the centre. */
function FactorBreakdown({ match, analysis }) {
  const rows = analysis.factors.map((f) => ({ ...f, points: Math.round(f.contribution * 1000) / 10 }));
  const max = Math.max(5, ...rows.map((r) => Math.abs(r.points)));

  return (
    <Section title="Why the model leans this way" labelId="factors" note="Contribution to the edge, in points">
      <div className="mb-1 grid grid-cols-2 gap-3 text-[13px]" aria-hidden="true">
        <span className="truncate text-sky">← {match.awayTeam}</span>
        <span className="truncate text-right text-lime">{match.homeTeam} →</span>
      </div>
      <ul className="divide-y divide-pitch-700">
        {rows.map((f) => {
          const favours = f.points > 0 ? match.homeTeam : f.points < 0 ? match.awayTeam : null;
          return (
            <li key={f.key} className="py-3">
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className="font-medium text-ink">{f.label}</span>
                <span className="meta tabular text-right">
                  {f.available ? signed(f.points) : 'No data'} · weight {Math.round(f.appliedWeight * 100)}%
                  {f.appliedWeight !== f.baseWeight && <span> (base {Math.round(f.baseWeight * 100)}%)</span>}
                </span>
              </div>
              <div className="relative mt-2 h-1.5 rounded-full bg-pitch-700" aria-hidden="true">
                <span className="absolute -inset-y-[3px] left-1/2 w-px bg-subtle" />
                {f.available && f.points !== 0 && (
                  <span
                    className={`absolute inset-y-0 ${f.points > 0 ? 'left-1/2 rounded-r-full bg-lime' : 'right-1/2 rounded-l-full bg-sky'}`}
                    style={{ width: `${(Math.abs(f.points) / max) * 50}%` }}
                  />
                )}
              </div>
              <p className="mt-2 text-[13px] text-muted">
                {f.explanation}
                {favours && <span className="sr-only">{` Favours ${favours} by ${Math.abs(f.points)} points.`}</span>}
              </p>
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

/** Paired comparison bars: home grows left from the centre, away grows right, scaled to the larger value. */
function ComparisonRow({ label, home, away, format = (v) => v, bars = true }) {
  const max = Math.max(Number(home) || 0, Number(away) || 0);
  const pct = (value) => (max > 0 ? `${((Number(value) || 0) / max) * 100}%` : '0%');
  return (
    <div className="py-2.5">
      <div className="grid grid-cols-[4.5rem_minmax(0,1fr)_4.5rem] items-baseline gap-2 text-sm">
        <span className="tabular font-medium text-ink">{home == null ? '–' : format(home)}</span>
        <span className="text-center text-[13px] text-muted">{label}</span>
        <span className="tabular text-right font-medium text-ink">{away == null ? '–' : format(away)}</span>
      </div>
      {bars && (
        <div className="mt-1.5 grid grid-cols-2 gap-1" aria-hidden="true">
          <div className="flex h-1 justify-end overflow-hidden rounded-full bg-pitch-700">
            <span className="h-full rounded-full bg-lime" style={{ width: pct(home) }} />
          </div>
          <div className="flex h-1 overflow-hidden rounded-full bg-pitch-700">
            <span className="h-full rounded-full bg-sky" style={{ width: pct(away) }} />
          </div>
        </div>
      )}
    </div>
  );
}

function TeamComparison({ match, analysis }) {
  const { home, away } = analysis.teams;
  const oneDecimal = (v) => Number(v).toFixed(1);
  return (
    <Section title="This season" labelId="season" note="League matches before kickoff">
      <div className="grid grid-cols-2 gap-3 pb-2 text-[13px] font-medium">
        <span className="flex min-w-0 items-center gap-2">
          <TeamCrest name={match.homeTeam} logo={match.homeTeamLogo} size="xs" />
          <span className="truncate">{match.homeTeam}</span>
        </span>
        <span className="flex min-w-0 items-center justify-end gap-2">
          <span className="truncate">{match.awayTeam}</span>
          <TeamCrest name={match.awayTeam} logo={match.awayTeamLogo} size="xs" />
        </span>
      </div>
      <div className="divide-y divide-pitch-700 border-t border-pitch-700">
        <div className="flex items-center justify-between gap-2 py-2.5">
          <FormGuide form={home.form} />
          <span className="text-[13px] text-muted">Form</span>
          <FormGuide form={away.form} />
        </div>
        <ComparisonRow label="Played" home={home.matchesPlayed} away={away.matchesPlayed} bars={false} />
        <ComparisonRow
          label="Won – drawn – lost"
          home={`${home.wins}–${home.draws}–${home.losses}`}
          away={`${away.wins}–${away.draws}–${away.losses}`}
          bars={false}
        />
        <ComparisonRow label="Goals scored per game" home={home.goalsForPerGame} away={away.goalsForPerGame} format={oneDecimal} />
        <ComparisonRow label="Goals conceded per game" home={home.goalsAgainstPerGame} away={away.goalsAgainstPerGame} format={oneDecimal} />
        <ComparisonRow label="Points per game, last five" home={home.recentPointsPerGame} away={away.recentPointsPerGame} format={oneDecimal} />
        <ComparisonRow
          label="Goals for – against"
          home={`${home.goalsFor}–${home.goalsAgainst}`}
          away={`${away.goalsFor}–${away.goalsAgainst}`}
          bars={false}
        />
      </div>
    </Section>
  );
}

const RESULT_STYLES = { W: 'bg-lime text-pitch-900', D: 'bg-pitch-600 text-ink', L: 'bg-danger/85 text-pitch-900' };
const RESULT_WORDS = { W: 'Win', D: 'Draw', L: 'Loss' };

function RecentMatches({ name, logo, team }) {
  return (
    <div>
      <h3 className="mb-1 flex items-center gap-2 text-sm font-medium">
        <TeamCrest name={name} logo={logo} size="xs" /> {name}
      </h3>
      {team.recentMatches.length === 0 ? (
        <p className="py-2 text-sm text-muted">No finished matches yet this season.</p>
      ) : (
        <ul className="divide-y divide-pitch-700">
          {team.recentMatches.map((m) => (
            <li key={m.matchId} className="flex items-center gap-3 py-2 text-sm">
              <span className={`grid h-5 w-5 shrink-0 place-items-center rounded-[4px] text-[11px] font-semibold ${RESULT_STYLES[m.result]}`}>
                <span className="sr-only">{RESULT_WORDS[m.result]}: </span>
                <span aria-hidden="true">{m.result}</span>
              </span>
              <span className="w-5 text-[13px] text-subtle">{m.venue === 'H' ? 'vs' : 'at'}</span>
              <TeamCrest name={m.opponent} logo={m.opponentLogo} size="xs" />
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
    <Section title="Head to head" labelId="h2h" note={h2h.meetings ? `Last ${h2h.meetings} meetings` : null}>
      {h2h.meetings === 0 ? (
        <p className="text-sm text-muted">
          {source === 'unavailable'
            ? 'Head-to-head history couldn’t be loaded from the data provider, so this factor was left out of the forecast.'
            : 'No previous meetings in the available data, so this factor was left out of the forecast.'}
        </p>
      ) : (
        <>
          <p className="text-sm text-muted">
            <span className="text-ink">{match.homeTeam}</span> {plural(h2h.homeWins, 'win')} · {plural(h2h.draws, 'draw')} ·{' '}
            <span className="text-ink">{match.awayTeam}</span> {plural(h2h.awayWins, 'win')}
          </p>
          <ul className="mt-3 divide-y divide-pitch-700 border-t border-pitch-700">
            {h2h.recent.map((m) => (
              <li key={m.kickoffAt} className="grid grid-cols-[5.5rem_minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-3 py-2.5 text-sm">
                <span className="meta">{formatDate(m.kickoffAt, { weekday: undefined, year: 'numeric' })}</span>
                <span className="truncate text-right">{m.homeTeam}</span>
                <span className="stat-number text-base">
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
          <Link to="/login" state={{ from: location.pathname }} className="btn-primary flex-1">
            Log in
          </Link>
          <Link to="/register" state={{ from: location.pathname }} className="btn-secondary flex-1">
            Sign up
          </Link>
        </div>
      </div>
    );
  } else if (loadError) {
    body = (
      <p role="alert" className="text-sm text-danger">
        {loadError.message}
      </p>
    );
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
    <section className="card border-t-2 border-t-lime p-5" aria-labelledby="your-prediction">
      <h2 id="your-prediction" className="section-title mb-4">
        Your prediction
      </h2>
      {body}
      {flash && (
        <p role="status" className="mt-3 flex items-center gap-1.5 text-sm text-lime">
          <CheckCircle2 size={15} aria-hidden="true" /> {flash}
        </p>
      )}
      {isAuthenticated && (
        <Link to="/predictions" className="mt-4 inline-block text-[13px] text-muted hover:text-ink">
          All my predictions →
        </Link>
      )}
    </section>
  );
}

function LoadingView() {
  return (
    <div className="container-page py-6" role="status" aria-label="Loading match analysis">
      <div className="flex items-center justify-center gap-10 border-b border-pitch-700 py-10">
        <Skeleton className="h-16 w-16 rounded-full" />
        <Skeleton className="h-12 w-24" />
        <Skeleton className="h-16 w-16 rounded-full" />
      </div>
      <div className="mt-8 grid gap-10 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Skeleton className="h-80" />
        <Skeleton className="h-56" />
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
        <ErrorState
          title={error.status === 404 ? 'Match not found' : 'Analysis unavailable'}
          error={error}
          onRetry={error.status === 404 ? undefined : reload}
        />
        <div className="mt-6 text-center">
          <Link to="/dashboard" className="btn-ghost">
            <ArrowLeft size={16} aria-hidden="true" /> Back to matches
          </Link>
        </div>
      </div>
    );
  }

  const { match, analysis } = data;

  return (
    <div className="container-page py-4 sm:py-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <Link to="/dashboard" className="btn-ghost -ml-3 px-3">
          <ArrowLeft size={16} aria-hidden="true" /> Matches
        </Link>
        <DataSourceBadge meta={meta} />
      </div>

      <MatchHeader match={match} />

      {/* The prediction panel follows the forecast on small screens and sits in a sticky side column on desktop. */}
      <div className="mt-8 grid items-start gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 lg:col-start-1 lg:row-start-1">
          <Forecast match={match} analysis={analysis} />
        </div>
        <aside className="lg:sticky lg:top-20 lg:col-start-2 lg:row-span-2 lg:row-start-1">
          <YourPrediction match={match} />
        </aside>
        <div className="min-w-0 space-y-8 lg:col-start-1 lg:row-start-2">
          <FactorBreakdown match={match} analysis={analysis} />
          <TeamComparison match={match} analysis={analysis} />
          <Section title="Recent form" labelId="recent" note="Last five league matches">
            <div className="grid gap-6 md:grid-cols-2">
              <RecentMatches name={match.homeTeam} logo={match.homeTeamLogo} team={analysis.teams.home} />
              <RecentMatches name={match.awayTeam} logo={match.awayTeamLogo} team={analysis.teams.away} />
            </div>
          </Section>
          <HeadToHead match={match} analysis={analysis} source={meta?.headToHeadSource} />
          <ModelExplainer title="How this forecast is calculated" />
        </div>
      </div>
    </div>
  );
}

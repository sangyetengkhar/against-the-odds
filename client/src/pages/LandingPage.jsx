import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { api } from '../services/api.js';
import { useAuth } from '../context/AuthContext.jsx';
import TeamCrest from '../components/TeamCrest.jsx';
import ProbabilityBar from '../components/ProbabilityBar.jsx';
import FormGuide from '../components/FormGuide.jsx';
import MatchRow from '../components/MatchRow.jsx';
import ModelExplainer from '../components/ModelExplainer.jsx';
import { RowSkeletonList, Skeleton } from '../components/States.jsx';
import { formatDateTime, roundLabel } from '../utils/format.js';

/**
 * Loads upcoming fixtures, then the analysis for the next one only.
 * Two requests to our own API; the following fixtures are listed without analyses.
 */
function useHomeData() {
  const [state, setState] = useState({ loading: true, upcoming: [], featured: null, error: null });
  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      try {
        const { data: upcoming } = await api.getMatches({ status: 'upcoming' }, controller.signal);
        const featured = upcoming.length ? (await api.getAnalysis(upcoming[0].id, controller.signal)).data : null;
        setState({ loading: false, upcoming, featured, error: null });
      } catch (error) {
        if (error.name !== 'AbortError') setState({ loading: false, upcoming: [], featured: null, error });
      }
    })();
    return () => controller.abort();
  }, []);
  return state;
}

function Figure({ label, value }) {
  return (
    <div>
      <dt className="meta">{label}</dt>
      <dd className="mt-0.5 text-[15px] font-medium text-ink">{value}</dd>
    </div>
  );
}

function FeaturedTeam({ name, logo, form }) {
  return (
    <div className="flex min-w-0 flex-col items-center gap-2 text-center">
      <TeamCrest name={name} logo={logo} size="lg" />
      <span className="text-[15px] leading-tight font-semibold">{name}</span>
      <FormGuide form={form} />
    </div>
  );
}

function FeaturedForecast({ data }) {
  const { match, analysis } = data;
  return (
    <article className="card p-5 sm:p-6" aria-labelledby="featured-title">
      <p className="meta">
        Next match · {roundLabel(match.round)} · {formatDateTime(match.kickoffAt)}
      </p>
      <h2 id="featured-title" className="sr-only">
        {match.homeTeam} versus {match.awayTeam}
      </h2>

      <div className="mt-5 grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-start gap-3">
        <FeaturedTeam name={match.homeTeam} logo={match.homeTeamLogo} form={analysis.teams.home.form} />
        <div className="pt-2 text-center">
          <p className="stat-number text-[2.5rem] leading-none whitespace-nowrap">
            {analysis.predictedScore.home}
            <span className="mx-1 text-subtle">–</span>
            {analysis.predictedScore.away}
          </p>
          <p className="meta mt-1.5">Model score</p>
        </div>
        <FeaturedTeam name={match.awayTeam} logo={match.awayTeamLogo} form={analysis.teams.away.form} />
      </div>

      <div className="mt-6">
        <ProbabilityBar probabilities={analysis.probabilities} homeTeam={match.homeTeam} awayTeam={match.awayTeam} pick={analysis.likelyOutcome} />
      </div>

      <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-pitch-700 pt-4">
        <Figure label="Expected goals" value={`${analysis.expectedGoals.home.toFixed(1)} – ${analysis.expectedGoals.away.toFixed(1)}`} />
        <Figure label="Data confidence" value={analysis.confidence.level.replace(/^./, (c) => c.toUpperCase())} />
      </dl>
      <p className="mt-4 text-sm text-muted">{analysis.summary}</p>

      <Link to={`/matches/${match.id}`} className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-lime hover:underline">
        Full analysis <ArrowRight size={15} aria-hidden="true" />
      </Link>
    </article>
  );
}

function FeaturedSkeleton() {
  return (
    <div className="card space-y-5 p-6" role="status" aria-label="Loading next match">
      <Skeleton className="h-3 w-48" />
      <div className="flex justify-between">
        <Skeleton className="h-12 w-12 rounded-full" />
        <Skeleton className="h-10 w-20" />
        <Skeleton className="h-12 w-12 rounded-full" />
      </div>
      <Skeleton className="h-12 w-full" />
      <Skeleton className="h-8 w-full" />
    </div>
  );
}

export default function LandingPage() {
  const { isAuthenticated } = useAuth();
  const { loading, upcoming, featured, error } = useHomeData();
  const following = upcoming.slice(1, 6);

  return (
    <div className="container-page py-8 sm:py-12">
      <div className="grid gap-x-12 gap-y-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:grid-rows-[auto_1fr]">
        {/* Introduction */}
        <section className="lg:col-start-1 lg:row-start-1" aria-labelledby="home-title">
          <h1 id="home-title" className="display-title">
            Predict the <span className="text-lime">unpredictable.</span>
          </h1>
          <p className="mt-3 max-w-md text-muted">
            Premier League forecasts built from this season’s results. See why the model leans one way, make your own call, and keep score.
          </p>
          <div className="mt-5 flex flex-wrap gap-2">
            <Link to="/dashboard" className="btn-primary">
              Browse matches
            </Link>
            <Link to={isAuthenticated ? '/predictions' : '/register'} className="btn-secondary">
              {isAuthenticated ? 'My predictions' : 'Create an account'}
            </Link>
          </div>
        </section>

        {/* Featured match */}
        <div className="lg:col-start-2 lg:row-span-2 lg:row-start-1">
          {loading && <FeaturedSkeleton />}
          {!loading && featured && <FeaturedForecast data={featured} />}
          {!loading && !featured && (
            <div className="card p-6">
              <p className="section-title">{error ? 'Matches are unavailable right now' : 'No upcoming matches'}</p>
              <p className="mt-1 text-sm text-muted">{error ? error.message : 'Check back when the next fixtures are announced.'}</p>
              <Link to="/dashboard" className="btn-secondary mt-4">
                Open matches
              </Link>
            </div>
          )}
        </div>

        {/* Following fixtures */}
        <section className="lg:col-start-1 lg:row-start-2" aria-labelledby="coming-up">
          <div className="mb-2 flex items-baseline justify-between px-1">
            <h2 id="coming-up" className="section-title">
              Coming up
            </h2>
            <Link to="/dashboard" className="text-sm text-muted hover:text-ink">
              All matches
            </Link>
          </div>
          {loading && <RowSkeletonList count={5} label="Loading upcoming matches" />}
          {!loading && following.length > 0 && (
            <div className="list-panel">
              {following.map((match) => (
                <MatchRow key={match.id} match={match} showDate stacked />
              ))}
            </div>
          )}
          {!loading && !error && following.length === 0 && <p className="px-1 text-sm text-muted">No further fixtures scheduled.</p>}
        </section>
      </div>

      <ModelExplainer className="mt-12" />
    </div>
  );
}

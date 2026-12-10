import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, BarChart3, CalendarDays, Scale, Target } from 'lucide-react';
import { api } from '../services/api.js';
import { useAuth } from '../context/AuthContext.jsx';
import TeamCrest from '../components/TeamCrest.jsx';
import ProbabilityBar from '../components/ProbabilityBar.jsx';
import FormGuide from '../components/FormGuide.jsx';
import { Skeleton } from '../components/States.jsx';
import { formatDateTime } from '../utils/format.js';
import { useProvider } from '../hooks/useProvider.js';

// Model weights shown in the "how it works" section — mirrors server/src/services/predictionEngine.js.
const WEIGHTS = [
  { label: 'Recent form', value: 35 },
  { label: 'Attack', value: 25 },
  { label: 'Defence', value: 20 },
  { label: 'Home advantage', value: 10 },
  { label: 'Head-to-head', value: 10 },
];

const FEATURES = [
  { icon: CalendarDays, title: 'Real fixtures', text: (source) => `Premier League fixtures, kickoff times, crests and results from ${source}, refreshed on a schedule.` },
  { icon: Scale, title: 'Transparent model', text: 'Every forecast shows its five factors, their weights and a plain-English reason. No black box.' },
  { icon: Target, title: 'Your predictions', text: 'Call the outcome and the exact score before kickoff. Edit your pick any time until the whistle.' },
  { icon: BarChart3, title: 'Track your record', text: 'See which calls landed, your accuracy and your exact-score hits once results come in.' },
];

// Loads the next upcoming fixture and its analysis to show a real preview in the hero.
function useFeaturedMatch() {
  const [state, setState] = useState({ loading: true, data: null });
  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      try {
        const { data: upcoming } = await api.getMatches({ status: 'upcoming' }, controller.signal);
        if (!upcoming.length) return setState({ loading: false, data: null });
        const { data } = await api.getAnalysis(upcoming[0].id, controller.signal);
        setState({ loading: false, data });
      } catch (error) {
        if (error.name !== 'AbortError') setState({ loading: false, data: null });
      }
    })();
    return () => controller.abort();
  }, []);
  return state;
}

function FeaturedPreview() {
  const { loading, data } = useFeaturedMatch();

  if (loading) {
    return (
      <div className="card space-y-5 p-6" role="status" aria-label="Loading featured match">
        <Skeleton className="h-3 w-32" />
        <div className="flex justify-between"><Skeleton className="h-16 w-16 rounded-full" /><Skeleton className="h-10 w-20" /><Skeleton className="h-16 w-16 rounded-full" /></div>
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-10 w-full" />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="card p-6">
        <p className="eyebrow">Match analysis</p>
        <p className="mt-3 text-muted">Live fixtures are loading slowly right now. Open the match centre to browse every fixture and its forecast.</p>
        <Link to="/dashboard" className="btn-primary mt-5">Open match centre <ArrowRight size={16} aria-hidden="true" /></Link>
      </div>
    );
  }

  const { match, analysis } = data;
  return (
    <Link to={`/matches/${match.id}`} className="group card relative block overflow-hidden p-5 transition-colors hover:border-pitch-600 sm:p-6">
      <span className="absolute inset-x-0 top-0 h-0.5 bg-lime" aria-hidden="true" />
      <div className="flex items-center justify-between text-xs">
        <span className="eyebrow">Next up · {match.competition}</span>
        <span className="text-muted">{formatDateTime(match.kickoffAt)}</span>
      </div>

      <div className="mt-5 grid grid-cols-[1fr_auto_1fr] items-center gap-3">
        <div className="flex flex-col items-center gap-2 text-center">
          <TeamCrest name={match.homeTeam} logo={match.homeTeamLogo} size="lg" />
          <span className="font-display text-xl leading-tight font-bold uppercase">{match.homeTeam}</span>
          <FormGuide form={analysis.teams.home.form} />
        </div>
        <div className="text-center">
          <p className="eyebrow">Model score</p>
          <p className="stat-number text-5xl leading-none whitespace-nowrap">
            {analysis.predictedScore.home}<span className="mx-1 text-muted">–</span>{analysis.predictedScore.away}
          </p>
        </div>
        <div className="flex flex-col items-center gap-2 text-center">
          <TeamCrest name={match.awayTeam} logo={match.awayTeamLogo} size="lg" />
          <span className="font-display text-xl leading-tight font-bold uppercase">{match.awayTeam}</span>
          <FormGuide form={analysis.teams.away.form} />
        </div>
      </div>

      <div className="mt-6 border-t border-pitch-700 pt-5">
        <ProbabilityBar probabilities={analysis.probabilities} homeTeam={match.homeTeam} awayTeam={match.awayTeam} />
      </div>
      <p className="mt-4 line-clamp-2 text-sm text-muted">{analysis.summary}</p>
      <span className="mt-4 inline-flex items-center gap-1 text-sm font-semibold text-lime">
        See the full breakdown <ArrowRight size={15} className="transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
      </span>
    </Link>
  );
}

export default function LandingPage() {
  const { isAuthenticated } = useAuth();
  const provider = useProvider();

  return (
    <>
      {/* Hero */}
      <section className="pitch-lines relative overflow-hidden border-b border-pitch-700 bg-pitch-950">
        <div className="container-page grid items-center gap-12 py-14 sm:py-20 lg:py-24 xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
          <div className="animate-fade-up">
            <p className="eyebrow flex items-center gap-2">
              <span className="h-px w-8 bg-lime" aria-hidden="true" /> Football intelligence
            </p>
            <h1 className="mt-5 text-[3.4rem] leading-[0.88] sm:text-8xl xl:text-[6.6rem]">
              Predict the <span className="text-lime">unpredictable.</span>
            </h1>
            <p className="mt-6 max-w-xl text-lg text-muted">
              Against the Odds turns real Premier League data into clear, explainable match forecasts — then lets you make your own
              call and see how you stack up.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <Link to="/dashboard" className="btn-primary px-6 py-3 text-base">
                Explore fixtures <ArrowRight size={18} aria-hidden="true" />
              </Link>
              {!isAuthenticated && (
                <Link to="/register" className="btn-secondary px-6 py-3 text-base">Create free account</Link>
              )}
            </div>
            <dl className="mt-12 grid max-w-md grid-cols-3 gap-6 border-t border-pitch-700 pt-6">
              <div>
                <dt className="text-xs text-muted">Weighted factors</dt>
                <dd className="stat-number text-4xl">5</dd>
              </div>
              <div>
                <dt className="text-xs text-muted">Scorelines simulated</dt>
                <dd className="stat-number text-4xl">121</dd>
              </div>
              <div>
                <dt className="text-xs text-muted">Black boxes</dt>
                <dd className="stat-number text-4xl text-lime">0</dd>
              </div>
            </dl>
          </div>
          <div className="w-full max-w-xl animate-fade-up [animation-delay:120ms] xl:max-w-none">
            <FeaturedPreview />
          </div>
        </div>
      </section>

      {/* Features */}
      <section className="container-page py-16 sm:py-24" aria-labelledby="features-heading">
        <p className="eyebrow">What you get</p>
        <h2 id="features-heading" className="mt-2 max-w-2xl text-5xl leading-none sm:text-6xl">
          Everything you need before kickoff
        </h2>
        <div className="mt-10 grid gap-px overflow-hidden rounded-lg border border-pitch-700 bg-pitch-700 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <article key={title} className="bg-pitch-900 p-6">
              <Icon className="text-lime" size={26} aria-hidden="true" />
              <h3 className="mt-5 text-2xl">{title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted">
                {typeof text === 'function' ? text(provider?.name || 'a live football data provider') : text}
              </p>
            </article>
          ))}
        </div>
      </section>

      {/* How it works */}
      <section className="border-y border-pitch-700 bg-pitch-950" aria-labelledby="how-heading">
        <div className="container-page grid gap-12 py-16 sm:py-24 lg:grid-cols-2">
          <div>
            <p className="eyebrow">Under the hood</p>
            <h2 id="how-heading" className="mt-2 text-5xl leading-none sm:text-6xl">A model you can explain</h2>
            <ol className="mt-8 space-y-6">
              {[
                ['Collect', 'Every finished league match before kickoff is used to measure each team’s form, attack and defence.'],
                ['Weigh', 'Five factors are combined with fixed weights into a single edge for the home or away side.'],
                ['Simulate', 'The edge splits the expected goals, and a Poisson model scores all 121 scorelines from 0–0 to 10–10.'],
              ].map(([title, text], index) => (
                <li key={title} className="flex gap-5">
                  <span className="stat-number text-5xl leading-none text-pitch-600">0{index + 1}</span>
                  <div>
                    <h3 className="text-2xl">{title}</h3>
                    <p className="mt-1 text-sm leading-relaxed text-muted">{text}</p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
          <div className="card self-center p-6 sm:p-8">
            <h3 className="text-2xl">Factor weights</h3>
            <p className="mt-1 text-sm text-muted">If a factor has no data (for example, no previous meetings), its weight is shared among the rest.</p>
            <ul className="mt-6 space-y-4">
              {WEIGHTS.map((w) => (
                <li key={w.label}>
                  <div className="mb-1.5 flex justify-between text-sm">
                    <span>{w.label}</span>
                    <span className="stat-number text-lg text-lime">{w.value}%</span>
                  </div>
                  <div className="h-2 overflow-hidden rounded-full bg-pitch-700">
                    <div className="h-full bg-lime" style={{ width: `${w.value * 2.5}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      {/* Final call to action */}
      <section className="container-page py-16 text-center sm:py-24">
        <h2 className="mx-auto max-w-3xl text-5xl leading-none sm:text-7xl">
          Think you can beat <span className="text-lime">the model?</span>
        </h2>
        <p className="mx-auto mt-5 max-w-lg text-muted">Make your picks for this matchday and find out.</p>
        <div className="mt-8 flex flex-col justify-center gap-3 sm:flex-row">
          <Link to={isAuthenticated ? '/dashboard' : '/register'} className="btn-primary px-6 py-3 text-base">
            {isAuthenticated ? 'Make a prediction' : 'Get started'} <ArrowRight size={18} aria-hidden="true" />
          </Link>
        </div>
      </section>
    </>
  );
}

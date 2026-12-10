import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Clock, Pencil, Target, Trash2, XCircle } from 'lucide-react';
import { api } from '../services/api.js';
import { useApi } from '../hooks/useApi.js';
import { useAuth } from '../context/AuthContext.jsx';
import TeamCrest from '../components/TeamCrest.jsx';
import StatusBadge from '../components/StatusBadge.jsx';
import PredictionForm from '../components/PredictionForm.jsx';
import ConfirmDialog from '../components/ConfirmDialog.jsx';
import { EmptyState, ErrorState, Skeleton } from '../components/States.jsx';
import { actualOutcome, formatDateTime, isFinished, isUpcoming, outcomeLabel } from '../utils/format.js';

const FILTERS = [
  { value: 'all', label: 'All' },
  { value: 'pending', label: 'Pending' },
  { value: 'settled', label: 'Settled' },
];

// Works out whether a prediction was right once the match is over.
function grade(prediction) {
  const actual = actualOutcome(prediction.match);
  if (!actual) return { state: 'pending' };
  const exact =
    prediction.predictedHomeScore !== null &&
    prediction.predictedHomeScore === prediction.match.homeScore &&
    prediction.predictedAwayScore === prediction.match.awayScore;
  return { state: actual === prediction.predictedOutcome ? 'correct' : 'wrong', exact };
}

function isEditable(match) {
  return isUpcoming(match.status) && new Date(match.kickoffAt) > new Date();
}

function Stat({ label, value, accent }) {
  return (
    <div className="card p-4">
      <p className="eyebrow">{label}</p>
      <p className={`stat-number mt-1 text-4xl leading-none ${accent ? 'text-lime' : ''}`}>{value}</p>
    </div>
  );
}

function ResultChip({ result }) {
  if (result.state === 'pending') {
    return (
      <span className="inline-flex items-center gap-1 text-xs font-medium text-muted">
        <Clock size={14} aria-hidden="true" /> Pending
      </span>
    );
  }
  if (result.state === 'correct') {
    return (
      <span className="inline-flex items-center gap-1 text-xs font-semibold text-lime">
        <CheckCircle2 size={14} aria-hidden="true" /> {result.exact ? 'Exact score!' : 'Correct'}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-xs font-medium text-danger">
      <XCircle size={14} aria-hidden="true" /> Missed
    </span>
  );
}

function PredictionRow({ prediction, onUpdated, onDeleteRequest }) {
  const [editing, setEditing] = useState(false);
  const { match } = prediction;
  const result = grade(prediction);
  const editable = isEditable(match);
  const played = isFinished(match.status);

  return (
    <li className="card p-4 sm:p-5">
      <div className="grid gap-4 md:grid-cols-[1fr_auto] md:items-center">
        <div className="min-w-0">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted">
            <StatusBadge status={match.status} />
            <span>{formatDateTime(match.kickoffAt)}</span>
            {match.round && <span className="hidden sm:inline">· {match.round.replace('Regular Season - ', 'Matchday ')}</span>}
          </div>
          <Link to={`/matches/${match.id}`} className="group flex items-center gap-2 sm:gap-3">
            <TeamCrest name={match.homeTeam} logo={match.homeTeamLogo} size="sm" />
            <span className="truncate font-semibold group-hover:text-lime">{match.homeTeam}</span>
            <span className="stat-number shrink-0 rounded bg-pitch-900 px-2 text-lg">
              {played ? `${match.homeScore}–${match.awayScore}` : 'vs'}
            </span>
            <span className="truncate font-semibold group-hover:text-lime">{match.awayTeam}</span>
            <TeamCrest name={match.awayTeam} logo={match.awayTeamLogo} size="sm" />
          </Link>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-pitch-700 pt-3 md:justify-end md:border-0 md:pt-0">
          <div className="md:text-right">
            <p className="text-xs text-muted">Your pick</p>
            <p className="font-display text-xl font-bold uppercase">
              {outcomeLabel(prediction.predictedOutcome, match)}
              {prediction.predictedHomeScore !== null && (
                <span className="ml-1.5 text-lime">
                  {prediction.predictedHomeScore}–{prediction.predictedAwayScore}
                </span>
              )}
            </p>
            <ResultChip result={result} />
          </div>
          <div className="flex gap-1">
            {editable && (
              <button
                type="button"
                className="btn-ghost px-3"
                onClick={() => setEditing((v) => !v)}
                aria-expanded={editing}
                aria-label={`Edit prediction for ${match.homeTeam} vs ${match.awayTeam}`}
              >
                <Pencil size={16} aria-hidden="true" />
                <span className="hidden sm:inline">Edit</span>
              </button>
            )}
            <button
              type="button"
              className="btn-ghost px-3 hover:text-danger"
              onClick={() => onDeleteRequest(prediction)}
              aria-label={`Delete prediction for ${match.homeTeam} vs ${match.awayTeam}`}
            >
              <Trash2 size={16} aria-hidden="true" />
              <span className="hidden sm:inline">Delete</span>
            </button>
          </div>
        </div>
      </div>

      {editing && (
        <div className="mt-4 border-t border-pitch-700 pt-4 md:max-w-md">
          <PredictionForm
            match={match}
            prediction={prediction}
            startEditing
            onSaved={(updated) => {
              onUpdated(updated);
              setEditing(false);
            }}
            onCancel={() => setEditing(false)}
          />
        </div>
      )}
    </li>
  );
}

export default function PredictionsPage() {
  const { user } = useAuth();
  const { data, error, loading, reload, setData } = useApi((signal) => api.getPredictions(signal), []);
  const [filter, setFilter] = useState('all');
  const [toDelete, setToDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [notice, setNotice] = useState(null);

  const predictions = useMemo(() => data || [], [data]);
  const stats = useMemo(() => {
    const graded = predictions.map(grade);
    const settled = graded.filter((g) => g.state !== 'pending');
    const correct = settled.filter((g) => g.state === 'correct');
    return {
      total: predictions.length,
      pending: graded.length - settled.length,
      correct: correct.length,
      exact: correct.filter((g) => g.exact).length,
      accuracy: settled.length ? `${Math.round((correct.length / settled.length) * 100)}%` : '—',
    };
  }, [predictions]);

  const visible = predictions.filter((p) => {
    if (filter === 'all') return true;
    const pending = grade(p).state === 'pending';
    return filter === 'pending' ? pending : !pending;
  });

  async function confirmDelete() {
    setDeleting(true);
    try {
      await api.deletePrediction(toDelete.id);
      setData((list) => list.filter((p) => p.id !== toDelete.id));
      setNotice({ type: 'success', text: 'Prediction deleted.' });
    } catch (err) {
      setNotice({ type: 'error', text: err.message });
    } finally {
      setDeleting(false);
      setToDelete(null);
    }
  }

  return (
    <div className="container-page py-8 sm:py-10">
      <header>
        <p className="eyebrow">{user?.name}</p>
        <h1 className="mt-1 text-5xl sm:text-6xl">My predictions</h1>
      </header>

      {loading && (
        <div className="mt-8 space-y-3" role="status" aria-label="Loading predictions">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-24" />)}
          </div>
          {[0, 1, 2].map((i) => <Skeleton key={i} className="h-28" />)}
        </div>
      )}

      {!loading && error && <div className="mt-8"><ErrorState title="Could not load predictions" error={error} onRetry={reload} /></div>}

      {!loading && !error && (
        <>
          <section aria-label="Your record" className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Predictions" value={stats.total} />
            <Stat label="Awaiting result" value={stats.pending} />
            <Stat label="Correct outcomes" value={stats.correct} />
            <Stat label="Accuracy" value={stats.accuracy} accent />
          </section>

          {notice && (
            <p role="status" className={`mt-4 text-sm ${notice.type === 'error' ? 'text-danger' : 'text-lime'}`}>{notice.text}</p>
          )}

          {predictions.length === 0 ? (
            <div className="mt-8">
              <EmptyState
                icon={Target}
                title="No predictions yet"
                message="Pick an upcoming match, check the statistical analysis, then make your own call."
                action={<Link to="/dashboard" className="btn-primary">Browse fixtures</Link>}
              />
            </div>
          ) : (
            <>
              <div className="mt-8 mb-4 flex gap-1 rounded-md bg-pitch-800 p-1 sm:w-fit" role="group" aria-label="Filter predictions">
                {FILTERS.map((f) => (
                  <button
                    key={f.value}
                    type="button"
                    aria-pressed={filter === f.value}
                    onClick={() => setFilter(f.value)}
                    className={`flex-1 rounded px-4 py-1.5 text-sm font-semibold transition-colors sm:flex-none ${
                      filter === f.value ? 'bg-lime text-pitch-900' : 'text-muted hover:text-ink'
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              {visible.length === 0 ? (
                <p className="card px-4 py-10 text-center text-sm text-muted">No {filter} predictions.</p>
              ) : (
                <ul className="space-y-3">
                  {visible.map((p) => (
                    <PredictionRow
                      key={p.id}
                      prediction={p}
                      onDeleteRequest={setToDelete}
                      onUpdated={(updated) => {
                        setData((list) => list.map((item) => (item.id === updated.id ? updated : item)));
                        setNotice({ type: 'success', text: 'Prediction updated.' });
                      }}
                    />
                  ))}
                </ul>
              )}
            </>
          )}
        </>
      )}

      <ConfirmDialog
        open={Boolean(toDelete)}
        title="Delete prediction?"
        message={toDelete ? `Your pick for ${toDelete.match.homeTeam} vs ${toDelete.match.awayTeam} will be permanently removed.` : ''}
        confirmLabel="Delete"
        busy={deleting}
        onConfirm={confirmDelete}
        onCancel={() => setToDelete(null)}
      />
    </div>
  );
}

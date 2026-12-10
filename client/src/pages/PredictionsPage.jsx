import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Pencil, Trash2 } from 'lucide-react';
import { api } from '../services/api.js';
import { useApi } from '../hooks/useApi.js';
import TeamCrest from '../components/TeamCrest.jsx';
import PredictionForm from '../components/PredictionForm.jsx';
import ConfirmDialog from '../components/ConfirmDialog.jsx';
import { EmptyState, ErrorState, RowSkeletonList, Skeleton } from '../components/States.jsx';
import { actualOutcome, formatDate, formatTime, hasScore, isUpcoming, outcomeLabel, shortStatus } from '../utils/format.js';

const FILTERS = [
  { value: 'all', label: 'All' },
  { value: 'pending', label: 'Awaiting result' },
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

const RESULT_TEXT = {
  pending: { text: 'Awaiting result', className: 'text-subtle' },
  correct: { text: 'Correct', className: 'text-accent-strong' },
  exact: { text: 'Exact score', className: 'text-accent-strong' },
  wrong: { text: 'Missed', className: 'text-danger' },
};

function ResultLabel({ result }) {
  const key = result.state === 'correct' && result.exact ? 'exact' : result.state;
  const { text, className } = RESULT_TEXT[key];
  return <span className={`text-[13px] font-medium ${className}`}>{text}</span>;
}

function RecordSummary({ stats }) {
  const items = [
    { label: 'Predictions', value: stats.total },
    { label: 'Awaiting result', value: stats.pending },
    { label: 'Correct', value: stats.correct },
    { label: 'Exact scores', value: stats.exact },
    { label: 'Accuracy', value: stats.accuracy, accent: stats.accuracy !== '—' },
  ];
  return (
    <dl aria-label="Your record" className="mt-5 flex flex-wrap gap-x-8 gap-y-3 border-y border-line py-4">
      {items.map((item) => (
        <div key={item.label} className="flex items-baseline gap-2">
          <dt className="meta">{item.label}</dt>
          <dd className={`stat-number order-first text-[1.625rem] leading-none ${item.accent ? 'text-accent-strong' : ''}`}>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function PredictionRow({ prediction, onUpdated, onDeleteRequest }) {
  const [editing, setEditing] = useState(false);
  const { match } = prediction;
  const result = grade(prediction);
  const editable = isEditable(match);
  const scored = hasScore(match);
  const fixture = `${match.homeTeam} vs ${match.awayTeam}`;

  return (
    <li>
      <div className="grid gap-x-4 gap-y-3 px-4 py-3.5 sm:grid-cols-[minmax(0,1fr)_14rem_auto] sm:items-center">
        {/* Fixture */}
        <Link to={`/matches/${match.id}`} className="group -m-1 min-w-0 rounded-md p-1" aria-label={`Open analysis for ${fixture}`}>
          <p className="meta mb-1.5">
            {formatDate(match.kickoffAt)} · {shortStatus(match.status) || formatTime(match.kickoffAt)}
          </p>
          <div className="space-y-1 text-[15px]">
            {[
              [match.homeTeam, match.homeTeamLogo, match.homeScore],
              [match.awayTeam, match.awayTeamLogo, match.awayScore],
            ].map(([name, logo, score]) => (
              <div key={name} className="flex items-center gap-2.5">
                <TeamCrest name={name} logo={logo} size="xs" />
                <span className="truncate group-hover:text-accent-strong">{name}</span>
                {scored && <span className="stat-number ml-auto pl-2 text-base sm:ml-2">{score}</span>}
              </div>
            ))}
          </div>
        </Link>

        {/* Pick and result */}
        <div className="flex items-baseline justify-between gap-3 sm:block">
          <div>
            <p className="meta">Your pick</p>
            <p className="mt-0.5 text-sm font-medium text-ink">
              {outcomeLabel(prediction.predictedOutcome, match)}
              {prediction.predictedHomeScore !== null && (
                <span className="tabular ml-1.5 whitespace-nowrap text-muted">
                  {prediction.predictedHomeScore}–{prediction.predictedAwayScore}
                </span>
              )}
            </p>
          </div>
          <ResultLabel result={result} />
        </div>

        {/* Actions */}
        <div className="-mr-2 flex justify-end gap-1">
          {editable && (
            <button
              type="button"
              className="btn-ghost h-9 px-2.5"
              onClick={() => setEditing((v) => !v)}
              aria-expanded={editing}
              aria-label={`Edit prediction for ${fixture}`}
            >
              <Pencil size={15} aria-hidden="true" />
              <span className="sm:sr-only">Edit</span>
            </button>
          )}
          <button
            type="button"
            className="btn-ghost h-9 px-2.5 hover:text-danger"
            onClick={() => onDeleteRequest(prediction)}
            aria-label={`Delete prediction for ${fixture}`}
          >
            <Trash2 size={15} aria-hidden="true" />
            <span className="sm:sr-only">Delete</span>
          </button>
        </div>
      </div>

      {editing && (
        <div className="border-t border-line bg-canvas px-4 py-4">
          <div className="max-w-sm">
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
        </div>
      )}
    </li>
  );
}

export default function PredictionsPage() {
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
      <div className="mx-auto max-w-3xl">
        <header>
          <h1 className="page-title">My predictions</h1>
          <p className="mt-1 text-sm text-muted">Your calls are locked at kickoff and graded when the final whistle goes.</p>
        </header>

        {loading && (
          <div className="mt-6 space-y-6" role="status" aria-label="Loading predictions">
            <Skeleton className="h-14 w-full" />
            <RowSkeletonList count={4} label="Loading predictions" />
          </div>
        )}

        {!loading && error && (
          <div className="mt-8">
            <ErrorState title="Couldn’t load your predictions" error={error} onRetry={reload} />
          </div>
        )}

        {!loading && !error && (
          <>
            <RecordSummary stats={stats} />

            {notice && (
              <p role="status" className={`mt-4 text-sm ${notice.type === 'error' ? 'text-danger' : 'text-accent-strong'}`}>
                {notice.text}
              </p>
            )}

            {predictions.length === 0 ? (
              <div className="mt-8">
                <EmptyState
                  title="No predictions yet"
                  message="Open an upcoming match, read the forecast, then make your own call."
                  action={
                    <Link to="/dashboard" className="btn-primary">
                      Browse matches
                    </Link>
                  }
                />
              </div>
            ) : (
              <>
                <div className="segmented mt-6 mb-3 flex w-full sm:inline-flex sm:w-auto [&>button]:flex-1 sm:[&>button]:flex-none" role="group" aria-label="Filter predictions">
                  {FILTERS.map((f) => (
                    <button key={f.value} type="button" aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}>
                      {f.label}
                    </button>
                  ))}
                </div>
                {visible.length === 0 ? (
                  <p className="list-panel px-4 py-10 text-center text-sm text-muted">
                    {filter === 'pending' ? 'Nothing awaiting a result.' : 'No settled predictions yet.'}
                  </p>
                ) : (
                  <ul className="list-panel">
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
      </div>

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

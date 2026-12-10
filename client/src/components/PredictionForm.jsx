import { useState } from 'react';
import { Check, Pencil, Trash2 } from 'lucide-react';
import TeamCrest from './TeamCrest.jsx';
import ConfirmDialog from './ConfirmDialog.jsx';
import { api } from '../services/api.js';
import { outcomeLabel } from '../utils/format.js';

const toInput = (value) => (value === null || value === undefined ? '' : String(value));

function outcomeFromScores(home, away) {
  if (home === '' || away === '') return null;
  const h = Number(home);
  const a = Number(away);
  if (!Number.isInteger(h) || !Number.isInteger(a)) return null;
  return h > a ? 'HOME' : h < a ? 'AWAY' : 'DRAW';
}

/**
 * Create / edit / delete the user's prediction for one match.
 * - With no `prediction`, it creates one (POST).
 * - With a `prediction`, it shows a summary, and Edit switches to the form (PUT).
 */
export default function PredictionForm({ match, prediction, locked = false, onSaved, onDeleted, startEditing = false, onCancel }) {
  const [editing, setEditing] = useState(!prediction || startEditing);
  const [outcome, setOutcome] = useState(prediction?.predictedOutcome || '');
  const [homeScore, setHomeScore] = useState(toInput(prediction?.predictedHomeScore));
  const [awayScore, setAwayScore] = useState(toInput(prediction?.predictedAwayScore));
  const [errors, setErrors] = useState({});
  const [message, setMessage] = useState(null);
  const [saving, setSaving] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  function handleScore(setter, otherValue, isHome) {
    return (event) => {
      const value = event.target.value.replace(/[^0-9]/g, '').slice(0, 2);
      setter(value);
      // Picking a score automatically selects the matching outcome.
      const inferred = isHome ? outcomeFromScores(value, otherValue) : outcomeFromScores(otherValue, value);
      if (inferred) setOutcome(inferred);
    };
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setErrors({});
    setMessage(null);
    if (!outcome) {
      setErrors({ predictedOutcome: 'Pick an outcome first' });
      return;
    }
    const body = {
      predictedOutcome: outcome,
      predictedHomeScore: homeScore === '' ? null : Number(homeScore),
      predictedAwayScore: awayScore === '' ? null : Number(awayScore),
    };

    setSaving(true);
    try {
      const { data } = prediction
        ? await api.updatePrediction(prediction.id, body)
        : await api.createPrediction({ matchId: match.id, ...body });
      setMessage({ type: 'success', text: prediction ? 'Prediction updated.' : 'Prediction saved.' });
      setEditing(false);
      onSaved?.(data);
    } catch (error) {
      setErrors(error.details || {});
      setMessage({ type: 'error', text: error.message });
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    setDeleting(true);
    try {
      await api.deletePrediction(prediction.id);
      setConfirmOpen(false);
      onDeleted?.(prediction.id);
    } catch (error) {
      setMessage({ type: 'error', text: error.message });
      setConfirmOpen(false);
    } finally {
      setDeleting(false);
    }
  }

  const deleteDialog = prediction && (
    <ConfirmDialog
      open={confirmOpen}
      title="Delete prediction?"
      message={`Your pick for ${match.homeTeam} vs ${match.awayTeam} will be permanently removed.`}
      confirmLabel="Delete"
      busy={deleting}
      onConfirm={handleDelete}
      onCancel={() => setConfirmOpen(false)}
    />
  );

  // Summary view of an existing prediction.
  if (prediction && !editing) {
    return (
      <div>
        <p className="meta">Your pick</p>
        <p className="mt-1 flex flex-wrap items-baseline gap-x-2 text-lg font-semibold">
          {outcomeLabel(prediction.predictedOutcome, match)}
          {prediction.predictedHomeScore !== null && (
            <span className="stat-number text-2xl leading-none text-accent-strong">
              {prediction.predictedHomeScore}–{prediction.predictedAwayScore}
            </span>
          )}
        </p>
        {message?.type === 'success' && (
          <p role="status" className="mt-2 flex items-center gap-1.5 text-sm text-accent-strong">
            <Check size={16} aria-hidden="true" /> {message.text}
          </p>
        )}
        {message?.type === 'error' && <p role="alert" className="mt-2 text-sm text-danger">{message.text}</p>}
        <div className="mt-4 flex flex-wrap gap-2">
          {!locked && (
            <button type="button" className="btn-secondary" onClick={() => setEditing(true)}>
              <Pencil size={15} aria-hidden="true" /> Edit
            </button>
          )}
          <button type="button" className="btn-danger" onClick={() => setConfirmOpen(true)}>
            <Trash2 size={15} aria-hidden="true" /> Delete
          </button>
        </div>
        {locked && <p className="meta mt-3">This match has kicked off, so the prediction can no longer be edited.</p>}
        {deleteDialog}
      </div>
    );
  }

  if (locked) {
    return <p className="text-sm text-muted">Predictions close at kickoff, so this match can no longer be predicted.</p>;
  }

  const options = [
    { value: 'HOME', label: match.homeTeam, sub: 'Home win', crest: <TeamCrest name={match.homeTeam} logo={match.homeTeamLogo} size="sm" /> },
    { value: 'DRAW', label: 'Draw', sub: 'Level', crest: <span className="text-base font-semibold text-subtle">=</span> },
    { value: 'AWAY', label: match.awayTeam, sub: 'Away win', crest: <TeamCrest name={match.awayTeam} logo={match.awayTeamLogo} size="sm" /> },
  ];

  return (
    <form onSubmit={handleSubmit} noValidate>
      <fieldset>
        <legend className="mb-2 text-[13px] font-medium text-muted">Result</legend>
        <div className="grid grid-cols-3 gap-2">
          {options.map((option) => (
            <label
              key={option.value}
              className={`flex cursor-pointer flex-col items-center gap-1.5 rounded-md border px-2 py-3 text-center transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent ${
                outcome === option.value
                  ? 'border-accent bg-accent/[0.07] text-ink'
                  : 'border-line-strong text-muted hover:border-subtle hover:text-ink'
              }`}
            >
              <input
                type="radio"
                name={`outcome-${match.id}`}
                value={option.value}
                checked={outcome === option.value}
                onChange={() => setOutcome(option.value)}
                aria-label={option.value === 'DRAW' ? 'Draw' : `${option.label} win`}
                className="sr-only"
              />
              <span className="grid h-6 place-items-center">{option.crest}</span>
              <span className="w-full text-[13px] leading-tight font-medium break-words">{option.label}</span>
              <span className="text-[11px] text-subtle">{option.sub}</span>
            </label>
          ))}
        </div>
        {errors.predictedOutcome && <p className="mt-2 text-sm text-danger">{errors.predictedOutcome}</p>}
      </fieldset>

      <fieldset className="mt-5">
        <legend className="mb-2 text-[13px] font-medium text-muted">
          Score <span className="text-subtle">(optional)</span>
        </legend>
        <div className="flex items-center gap-3">
          <label className="flex-1">
            <span className="sr-only">{match.homeTeam} goals</span>
            <input
              className="input stat-number py-1.5 text-center text-2xl"
              inputMode="numeric"
              placeholder="0"
              value={homeScore}
              onChange={handleScore(setHomeScore, awayScore, true)}
              aria-label={`${match.homeTeam} goals`}
              aria-invalid={Boolean(errors.predictedScore)}
            />
          </label>
          <span className="text-xl text-subtle" aria-hidden="true">
            –
          </span>
          <label className="flex-1">
            <span className="sr-only">{match.awayTeam} goals</span>
            <input
              className="input stat-number py-1.5 text-center text-2xl"
              inputMode="numeric"
              placeholder="0"
              value={awayScore}
              onChange={handleScore(setAwayScore, homeScore, false)}
              aria-label={`${match.awayTeam} goals`}
              aria-invalid={Boolean(errors.predictedScore)}
            />
          </label>
        </div>
        {errors.predictedScore && <p className="mt-2 text-sm text-danger">{errors.predictedScore}</p>}
      </fieldset>

      {message?.type === 'error' && !Object.keys(errors).length && (
        <p role="alert" className="mt-4 text-sm text-danger">{message.text}</p>
      )}

      <div className="mt-5 flex flex-wrap gap-2">
        <button type="submit" className="btn-primary flex-1 sm:flex-none" disabled={saving}>
          {saving ? 'Saving…' : prediction ? 'Update prediction' : 'Save prediction'}
        </button>
        {prediction && (
          <button
            type="button"
            className="btn-ghost"
            onClick={() => {
              setEditing(false);
              setErrors({});
              setMessage(null);
              onCancel?.();
            }}
          >
            Cancel
          </button>
        )}
      </div>
      {deleteDialog}
    </form>
  );
}

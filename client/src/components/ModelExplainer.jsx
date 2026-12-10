import { MODEL_WEIGHTS } from '../utils/model.js';

// Collapsible plain-language explanation of the prediction model (homepage and match page).
export default function ModelExplainer({ title = 'How the model works', className = '' }) {
  return (
    <details className={`disclosure border-y border-pitch-700 ${className}`}>
      <summary>{title}</summary>
      <div className="grid gap-8 pt-1 pb-6 md:grid-cols-2">
        <div className="space-y-3 text-sm text-muted">
          <p>
            For each match, the model looks only at league games played <em>before</em> kickoff and measures both teams on five factors.
            Small samples are pulled towards the league average, so early-season numbers stay sensible.
          </p>
          <p>
            The weighted factors give one side an edge. That edge splits the expected goals between the teams, and a Poisson goal model
            turns them into the probability of every scoreline from 0–0 to 10–10. Adding those up gives the win, draw and loss chances.
            The predicted score is the most likely scoreline for the favoured result.
          </p>
          <p>
            When a factor has no data — for example, two teams that haven’t met recently — its weight is shared among the others. It’s a
            transparent statistical formula, not machine learning, and not betting advice.
          </p>
        </div>
        <ul className="space-y-3" aria-label="Factor weights">
          {MODEL_WEIGHTS.map((w) => (
            <li key={w.label}>
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className="text-ink">
                  {w.label} <span className="text-subtle">· {w.detail}</span>
                </span>
                <span className="tabular font-medium text-ink">{w.value}%</span>
              </div>
              <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-pitch-700">
                <div className="h-full bg-muted" style={{ width: `${(w.value / 35) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      </div>
    </details>
  );
}

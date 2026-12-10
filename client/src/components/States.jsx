// Shared loading, error and empty states so every page handles them consistently.
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react';

export function Spinner({ label = 'Loading' }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-muted">
      <Loader2 size={16} className="animate-spin" aria-hidden="true" />
      {label}…
    </span>
  );
}

export function Skeleton({ className = '' }) {
  return <div className={`animate-pulse rounded bg-pitch-700/70 ${className}`} aria-hidden="true" />;
}

/** Placeholder rows shaped like the fixture list. */
export function RowSkeletonList({ count = 6, label = 'Loading matches' }) {
  return (
    <div className="list-panel" role="status" aria-label={label}>
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="flex items-center gap-4 px-4 py-3.5">
          <Skeleton className="h-4 w-10" />
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="hidden h-4 w-10 sm:block" />
          <Skeleton className="hidden h-4 flex-1 sm:block" />
        </div>
      ))}
    </div>
  );
}

export function ErrorState({ title = 'Something went wrong', error, onRetry }) {
  return (
    <div role="alert" className="flex flex-col items-center gap-2 rounded-(--radius-panel) border border-pitch-700 px-6 py-10 text-center">
      <AlertTriangle className="text-danger" size={22} aria-hidden="true" />
      <h2 className="section-title">{title}</h2>
      <p className="max-w-md text-sm text-muted">{error?.message || 'Please try again.'}</p>
      {onRetry && (
        <button type="button" className="btn-secondary mt-2" onClick={onRetry}>
          <RefreshCw size={15} aria-hidden="true" /> Try again
        </button>
      )}
    </div>
  );
}

export function EmptyState({ title, message, action }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-(--radius-panel) border border-dashed border-pitch-600 px-6 py-10 text-center">
      <h2 className="section-title">{title}</h2>
      {message && <p className="max-w-md text-sm text-muted">{message}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

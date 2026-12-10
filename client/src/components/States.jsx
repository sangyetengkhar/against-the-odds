// Shared loading, error and empty states so every page handles them consistently.
import { AlertTriangle, Inbox, Loader2, RefreshCw } from 'lucide-react';

export function Spinner({ label = 'Loading' }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-muted">
      <Loader2 size={18} className="animate-spin" aria-hidden="true" />
      {label}…
    </span>
  );
}

export function Skeleton({ className = '' }) {
  return <div className={`animate-pulse rounded-md bg-pitch-700/60 ${className}`} aria-hidden="true" />;
}

export function CardSkeletonGrid({ count = 6 }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" role="status" aria-label="Loading fixtures">
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="card space-y-3 p-4">
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-6 w-full" />
          <Skeleton className="h-6 w-4/5" />
        </div>
      ))}
    </div>
  );
}

export function ErrorState({ title = 'Something went wrong', error, onRetry }) {
  return (
    <div role="alert" className="card flex flex-col items-center gap-3 px-6 py-12 text-center">
      <AlertTriangle className="text-danger" size={28} aria-hidden="true" />
      <h2 className="text-2xl">{title}</h2>
      <p className="max-w-md text-sm text-muted">{error?.message || 'Please try again.'}</p>
      {onRetry && (
        <button type="button" className="btn-secondary mt-2" onClick={onRetry}>
          <RefreshCw size={16} aria-hidden="true" /> Try again
        </button>
      )}
    </div>
  );
}

export function EmptyState({ icon: Icon = Inbox, title, message, action }) {
  return (
    <div className="card flex flex-col items-center gap-3 border-dashed px-6 py-14 text-center">
      <Icon className="text-muted" size={30} aria-hidden="true" />
      <h2 className="text-2xl">{title}</h2>
      {message && <p className="max-w-md text-sm text-muted">{message}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

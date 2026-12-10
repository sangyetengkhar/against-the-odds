import { AlertTriangle } from 'lucide-react';
import { relativeTime } from '../utils/format.js';

// One quiet line saying where the football data on screen came from, plus a clear warning when it's stale.
export default function DataSourceBadge({ meta, className = '' }) {
  if (!meta) return null;
  const providerName = meta.provider?.name || 'football data provider';
  const isDev = meta.source === 'fixtures';

  return (
    <div className={`space-y-1.5 ${className}`}>
      <p className="meta">
        {isDev ? (
          <span className="text-amber-300">Development sample data — fictional clubs, not real results</span>
        ) : (
          <>
            {meta.source === 'live' ? 'Live from' : 'Data from'} {providerName}
            {meta.lastSyncedAt && <> · updated {relativeTime(meta.lastSyncedAt)}</>}
          </>
        )}
      </p>
      {meta.stale && (
        <p role="status" className="flex items-start gap-1.5 text-[13px] text-amber-200">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          {meta.warning}
        </p>
      )}
    </div>
  );
}

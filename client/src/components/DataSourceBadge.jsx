import { AlertTriangle, Database, FlaskConical, Radio } from 'lucide-react';
import { relativeTime } from '../utils/format.js';

// Tells the user exactly where the football data on screen came from.
export default function DataSourceBadge({ meta }) {
  if (!meta) return null;

  const providerName = meta.provider?.name || 'football data provider';
  const variants = {
    live: { icon: Radio, text: `Live from ${providerName}`, className: 'text-lime border-lime/30 bg-lime/5' },
    cache: { icon: Database, text: `${providerName} · cached`, className: 'text-muted border-pitch-600 bg-pitch-800' },
    fixtures: { icon: FlaskConical, text: 'Development sample data', className: 'text-amber-300 border-amber-300/30 bg-amber-300/5' },
  };
  const variant = variants[meta.source] || variants.cache;
  const Icon = variant.icon;

  return (
    <div className="flex flex-col gap-2">
      <span className={`inline-flex w-fit items-center gap-1.5 rounded border px-2 py-1 text-xs font-medium ${variant.className}`}>
        <Icon size={13} aria-hidden="true" />
        {variant.text}
        {meta.lastSyncedAt && meta.source !== 'fixtures' && (
          <span className="text-muted">· updated {relativeTime(meta.lastSyncedAt)}</span>
        )}
      </span>
      {meta.source === 'fixtures' && (
        <p className="text-xs text-amber-200/80">
          Fictional clubs used for local development only — the server is set to FOOTBALL_PROVIDER=fixtures.
        </p>
      )}
      {meta.stale && (
        <p role="status" className="flex items-start gap-1.5 text-xs text-amber-200/90">
          <AlertTriangle size={14} className="mt-px shrink-0" aria-hidden="true" />
          {meta.warning}
        </p>
      )}
    </div>
  );
}

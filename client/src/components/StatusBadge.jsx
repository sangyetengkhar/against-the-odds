import { statusLabel, statusTone } from '../utils/format.js';

const TONES = {
  live: 'text-accent-strong',
  finished: 'text-muted',
  cancelled: 'text-danger',
  scheduled: 'text-muted',
};

// Plain-text match status; live matches get a green dot.
export default function StatusBadge({ status, className = '' }) {
  const tone = statusTone(status);
  return (
    <span className={`inline-flex items-center gap-1.5 text-[13px] font-medium ${TONES[tone]} ${className}`}>
      {tone === 'live' && <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />}
      {statusLabel(status)}
    </span>
  );
}

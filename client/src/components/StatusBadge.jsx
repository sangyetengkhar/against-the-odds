import { statusLabel, statusTone } from '../utils/format.js';

const TONES = {
  live: 'bg-danger/15 text-danger',
  finished: 'bg-pitch-700 text-muted',
  cancelled: 'bg-pitch-700 text-muted line-through',
  scheduled: 'bg-lime/10 text-lime',
};

export default function StatusBadge({ status }) {
  const tone = statusTone(status);
  return (
    <span className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] font-semibold tracking-wide uppercase ${TONES[tone]}`}>
      {tone === 'live' && <span className="h-1.5 w-1.5 animate-pulse-dot rounded-full bg-danger" aria-hidden="true" />}
      {statusLabel(status)}
    </span>
  );
}

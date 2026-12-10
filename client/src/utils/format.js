// Formatting helpers for dates, match statuses and prediction outcomes.

const LIVE_STATUSES = new Set(['1H', 'HT', '2H', 'ET', 'BT', 'P', 'LIVE', 'INT', 'SUSP']);
const FINISHED_STATUSES = new Set(['FT', 'AET', 'PEN', 'AWD', 'WO']);
const CANCELLED_STATUSES = new Set(['PST', 'CANC', 'ABD']);

export const isLive = (status) => LIVE_STATUSES.has(status);
export const isFinished = (status) => FINISHED_STATUSES.has(status);
export const isUpcoming = (status) => status === 'NS' || status === 'TBD';

export function statusLabel(status) {
  if (isLive(status)) return status === 'HT' ? 'Half-time' : 'Live';
  if (status === 'FT') return 'Full-time';
  if (status === 'AET') return 'After extra time';
  if (status === 'PEN') return 'After penalties';
  if (status === 'PST') return 'Postponed';
  if (status === 'CANC') return 'Cancelled';
  if (status === 'ABD') return 'Abandoned';
  if (status === 'TBD') return 'Time TBC';
  return 'Scheduled';
}

export function statusTone(status) {
  if (isLive(status)) return 'live';
  if (isFinished(status)) return 'finished';
  if (CANCELLED_STATUSES.has(status)) return 'cancelled';
  return 'scheduled';
}

export const formatTime = (iso) =>
  new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });

export const formatDate = (iso, options = {}) =>
  new Date(iso).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', ...options });

export const formatDateTime = (iso) => `${formatDate(iso)} · ${formatTime(iso)}`;

/** "Today", "Tomorrow", or a full date — used as headings in fixture lists. */
export function dayHeading(iso) {
  const date = new Date(iso);
  const today = new Date();
  const startOf = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diffDays = Math.round((startOf(date) - startOf(today)) / 86_400_000);
  if (diffDays === 0) return 'Today';
  if (diffDays === 1) return 'Tomorrow';
  if (diffDays === -1) return 'Yesterday';
  return date.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: date.getFullYear() !== today.getFullYear() ? 'numeric' : undefined });
}

export function relativeTime(iso) {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.round(hours / 24)} d ago`;
}

export function outcomeLabel(outcome, match) {
  if (outcome === 'HOME') return `${match.homeTeam} win`;
  if (outcome === 'AWAY') return `${match.awayTeam} win`;
  return 'Draw';
}

export function actualOutcome(match) {
  if (!isFinished(match.status) || match.homeScore == null) return null;
  if (match.homeScore > match.awayScore) return 'HOME';
  if (match.homeScore < match.awayScore) return 'AWAY';
  return 'DRAW';
}

export const initials = (name = '') =>
  name
    .replace(/\b(FC|AFC|CF)\b/g, '')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0])
    .join('')
    .toUpperCase();

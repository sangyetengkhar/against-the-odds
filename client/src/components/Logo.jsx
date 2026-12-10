import { Link } from 'react-router-dom';

// Original wordmark: an angular "A" monogram plus condensed type.
export function LogoMark({ className = 'h-8 w-8' }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <rect width="32" height="32" rx="6" fill="#192820" />
      <path d="M6 25 L14.5 7 h3 L26 25 h-4.2 l-1.7-3.9 h-8.2 L10.2 25 Z M13.4 17.6 h5.2 L16 11.4 Z" fill="#C7FA54" />
    </svg>
  );
}

export default function Logo() {
  return (
    <Link to="/" className="group flex items-center gap-2.5 rounded-md" aria-label="Against the Odds home">
      <LogoMark />
      <span className="font-display text-xl leading-none font-bold tracking-tight uppercase">
        Against <span className="text-lime">the</span> Odds
      </span>
    </Link>
  );
}

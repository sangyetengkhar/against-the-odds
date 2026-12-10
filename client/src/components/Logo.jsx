import { Link } from 'react-router-dom';

// Monochrome "A" monogram (also used as the favicon). Takes the current text colour.
export function LogoMark({ className = 'h-7 w-7' }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <rect width="32" height="32" rx="6" fill="currentColor" />
      <path d="M6 25 L14.5 7 h3 L26 25 h-4.2 l-1.7-3.9 h-8.2 L10.2 25 Z M13.4 17.6 h5.2 L16 11.4 Z" fill="var(--color-canvas)" />
    </svg>
  );
}

// Wordmark: one colour, uppercase, no split styling. Colour comes from the parent.
export default function Logo() {
  return (
    <Link to="/" className="wordmark whitespace-nowrap text-white" aria-label="Against the Odds home">
      Against the Odds
    </Link>
  );
}

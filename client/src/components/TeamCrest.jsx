import { useState } from 'react';
import { initials } from '../utils/format.js';

const SIZES = {
  sm: 'h-6 w-6 text-[10px]',
  md: 'h-9 w-9 text-xs',
  lg: 'h-14 w-14 text-base',
  xl: 'h-20 w-20 text-xl sm:h-24 sm:w-24 sm:text-2xl',
};

// Shows the club crest from the API, or a monogram if there is no logo (or it fails to load).
export default function TeamCrest({ name, logo, size = 'md' }) {
  const [failed, setFailed] = useState(false);
  const sizeClass = SIZES[size];

  if (logo && !failed) {
    return (
      <img
        src={logo}
        alt=""
        loading="lazy"
        onError={() => setFailed(true)}
        className={`${sizeClass} shrink-0 object-contain`}
      />
    );
  }

  return (
    <span
      aria-hidden="true"
      className={`${sizeClass} grid shrink-0 place-items-center rounded-full border border-pitch-600 bg-pitch-700 font-display font-bold tracking-wide text-ink`}
    >
      {initials(name)}
    </span>
  );
}

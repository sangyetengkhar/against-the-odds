import { useState } from 'react';
import { initials } from '../utils/format.js';
import { SHOW_LICENSED_IMAGES } from '../utils/licensedImages.js';

const SIZES = {
  xs: 'h-5 w-5 text-[9px]',
  sm: 'h-6 w-6 text-[10px]',
  md: 'h-8 w-8 text-xs',
  lg: 'h-12 w-12 text-sm',
  xl: 'h-16 w-16 text-base sm:h-[72px] sm:w-[72px]',
};

// Shows the team's initials, or its crest once the app may use one (see licensedImages.js). The
// initials also stand in for a missing crest or one that fails to load.
export default function TeamCrest({ name, logo, size = 'md' }) {
  const [failed, setFailed] = useState(false);
  const sizeClass = SIZES[size];

  if (SHOW_LICENSED_IMAGES && logo && !failed) {
    return <img src={logo} alt="" loading="lazy" onError={() => setFailed(true)} className={`${sizeClass} shrink-0 object-contain`} />;
  }

  return (
    <span
      aria-hidden="true"
      className={`${sizeClass} grid shrink-0 place-items-center rounded-full border border-line-strong bg-surface font-semibold text-muted`}
    >
      {initials(name)}
    </span>
  );
}

import { SHOW_LICENSED_IMAGES } from '../utils/licensedImages.js';

// Decorative competition emblem beside the competition's name; nothing without image rights.
export default function CompetitionEmblem({ logo }) {
  if (!SHOW_LICENSED_IMAGES || !logo) return null;
  return <img src={logo} alt="" className="h-4 w-4 rounded-sm bg-white object-contain p-px" />;
}

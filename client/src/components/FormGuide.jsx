const STYLES = {
  W: 'bg-lime text-pitch-900',
  D: 'bg-draw text-ink',
  L: 'bg-danger/80 text-pitch-900',
};
const WORDS = { W: 'Win', D: 'Draw', L: 'Loss' };

// Recent results as small W / D / L tiles, oldest on the left.
export default function FormGuide({ form = [] }) {
  if (form.length === 0) return <span className="text-xs text-muted">No matches yet</span>;
  const ordered = [...form].reverse();
  return (
    <ol className="flex gap-1" aria-label={`Recent form, oldest to newest: ${ordered.map((r) => WORDS[r]).join(', ')}`}>
      {ordered.map((result, index) => (
        <li
          key={index}
          className={`grid h-6 w-6 place-items-center rounded-sm font-display text-xs font-bold ${STYLES[result]}`}
          aria-hidden="true"
        >
          {result}
        </li>
      ))}
    </ol>
  );
}

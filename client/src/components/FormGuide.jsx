const STYLES = {
  W: 'bg-lime text-pitch-900',
  D: 'bg-pitch-600 text-ink',
  L: 'bg-danger/85 text-pitch-900',
};
const WORDS = { W: 'Win', D: 'Draw', L: 'Loss' };

// Recent results as small W / D / L tiles, oldest on the left.
export default function FormGuide({ form = [] }) {
  if (form.length === 0) return <span className="text-[13px] text-subtle">No matches yet</span>;
  const ordered = [...form].reverse();
  return (
    <ol className="flex gap-1" aria-label={`Recent form, oldest to newest: ${ordered.map((r) => WORDS[r]).join(', ')}`}>
      {ordered.map((result, index) => (
        <li key={index} className={`grid h-5 w-5 place-items-center rounded-[4px] text-[11px] font-semibold ${STYLES[result]}`} aria-hidden="true">
          {result}
        </li>
      ))}
    </ol>
  );
}

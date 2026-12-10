// Home / draw / away probabilities: three figures above one segmented bar.
// `size="lg"` is used for the headline forecast; the default is for compact previews.
export default function ProbabilityBar({ probabilities, homeTeam, awayTeam, size = 'md', pick }) {
  const { homeWin, draw, awayWin } = probabilities;
  const segments = [
    { key: 'HOME', value: homeWin, label: `${homeTeam} win`, bar: 'bg-bar' },
    { key: 'DRAW', value: draw, label: 'Draw', bar: 'bg-draw' },
    { key: 'AWAY', value: awayWin, label: `${awayTeam} win`, bar: 'bg-bar' },
  ];
  const big = size === 'lg';

  return (
    <div>
      <div className="grid grid-cols-3 gap-3">
        {segments.map((s, index) => (
          <div key={s.key} className={index === 1 ? 'text-center' : index === 2 ? 'text-right' : ''}>
            <div className={`stat-number leading-none ${big ? 'text-[2.5rem]' : 'text-2xl'} ${pick === s.key ? 'text-ink' : 'text-muted'}`}>
              {s.value}
              <span className="ml-0.5 text-[0.5em] text-subtle">%</span>
            </div>
            <div className="mt-1 text-[13px] leading-snug text-subtle">{s.label}</div>
          </div>
        ))}
      </div>
      <div
        className={`mt-3 flex ${big ? 'h-2' : 'h-1.5'} gap-0.5 overflow-hidden rounded-full`}
        role="img"
        aria-label={`${homeTeam} win ${homeWin} percent, draw ${draw} percent, ${awayTeam} win ${awayWin} percent`}
      >
        {segments.map((s) => (
          <div key={s.key} className={pick === s.key ? 'bg-accent' : s.bar} style={{ width: `${s.value}%` }} />
        ))}
      </div>
    </div>
  );
}

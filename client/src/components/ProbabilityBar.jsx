// Three-part horizontal bar showing home / draw / away probabilities.
export default function ProbabilityBar({ probabilities, homeTeam, awayTeam, size = 'md' }) {
  const { homeWin, draw, awayWin } = probabilities;
  const height = size === 'lg' ? 'h-3' : 'h-2';
  const segments = [
    { key: 'home', value: homeWin, label: homeTeam, color: 'bg-lime', text: 'text-lime' },
    { key: 'draw', value: draw, label: 'Draw', color: 'bg-draw', text: 'text-muted' },
    { key: 'away', value: awayWin, label: awayTeam, color: 'bg-sky', text: 'text-sky' },
  ];

  return (
    <div>
      <div className="grid grid-cols-3 gap-2">
        {segments.map((s, index) => (
          <div key={s.key} className={index === 1 ? 'text-center' : index === 2 ? 'text-right' : ''}>
            <div className={`stat-number leading-none ${s.text} ${size === 'lg' ? 'text-4xl sm:text-5xl' : 'text-2xl'}`}>
              {s.value}
              <span className="text-[0.55em]">%</span>
            </div>
            <div className="mt-1 truncate text-xs text-muted">{s.key === 'draw' ? 'Draw' : `${s.label} win`}</div>
          </div>
        ))}
      </div>
      <div
        className={`mt-3 flex ${height} gap-0.5 overflow-hidden rounded-full`}
        role="img"
        aria-label={`${homeTeam} win ${homeWin} percent, draw ${draw} percent, ${awayTeam} win ${awayWin} percent`}
      >
        {segments.map((s) => (
          <div key={s.key} className={`${s.color} transition-[width] duration-700 ease-out`} style={{ width: `${s.value}%` }} />
        ))}
      </div>
    </div>
  );
}

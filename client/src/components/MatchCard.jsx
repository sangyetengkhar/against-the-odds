import { Link } from 'react-router-dom';
import TeamCrest from './TeamCrest.jsx';
import StatusBadge from './StatusBadge.jsx';
import { formatDate, formatTime, isFinished, isLive } from '../utils/format.js';

function TeamRow({ name, logo, score, isWinner, showScore }) {
  return (
    <div className="flex items-center gap-3">
      <TeamCrest name={name} logo={logo} />
      <span className={`flex-1 truncate text-sm sm:text-[15px] ${isWinner ? 'font-semibold text-ink' : 'text-ink/90'}`}>
        {name}
      </span>
      {showScore && (
        <span className={`stat-number w-6 text-right text-xl ${isWinner ? 'text-ink' : 'text-muted'}`}>{score ?? '–'}</span>
      )}
    </div>
  );
}

// A compact fixture card used in lists. The whole card links to the match page.
export default function MatchCard({ match, featured = false }) {
  const showScore = isFinished(match.status) || isLive(match.status);
  const homeWins = showScore && match.homeScore > match.awayScore;
  const awayWins = showScore && match.awayScore > match.homeScore;

  return (
    <Link
      to={`/matches/${match.id}`}
      className={`group card relative block p-4 transition-colors hover:border-pitch-600 hover:bg-[#1d2e25] ${
        featured ? 'sm:p-5' : ''
      }`}
      aria-label={`${match.homeTeam} versus ${match.awayTeam}`}
    >
      {featured && <span className="absolute inset-x-0 top-0 h-0.5 rounded-t-lg bg-lime" aria-hidden="true" />}
      <div className="mb-3 flex items-center justify-between gap-2">
        <span className="truncate text-xs text-muted">{match.round}</span>
        {showScore ? (
          <StatusBadge status={match.status} />
        ) : (
          <span className="stat-number text-base whitespace-nowrap text-lime">
            {featured && <span className="mr-1.5 font-sans text-xs font-medium text-muted">{formatDate(match.kickoffAt)}</span>}
            {formatTime(match.kickoffAt)}
          </span>
        )}
      </div>
      <div className="space-y-2.5">
        <TeamRow name={match.homeTeam} logo={match.homeTeamLogo} score={match.homeScore} isWinner={homeWins} showScore={showScore} />
        <TeamRow name={match.awayTeam} logo={match.awayTeamLogo} score={match.awayScore} isWinner={awayWins} showScore={showScore} />
      </div>
      <span className="mt-3 flex items-center gap-1 text-xs font-medium text-muted transition-colors group-hover:text-lime">
        View analysis <span aria-hidden="true">→</span>
      </span>
    </Link>
  );
}

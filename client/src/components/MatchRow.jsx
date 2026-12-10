import { Link } from 'react-router-dom';
import { ChevronRight } from 'lucide-react';
import TeamCrest from './TeamCrest.jsx';
import { formatDate, formatTime, hasScore, isLive, matchSummary, shortStatus } from '../utils/format.js';

/** Left-hand column: kickoff time for scheduled games, otherwise a short status. */
export function MatchStatusCell({ match, showDate = false }) {
  const status = shortStatus(match.status);
  const live = isLive(match.status);
  return (
    <div className="text-[13px] leading-tight tabular">
      {showDate && <div className="mb-0.5 whitespace-nowrap text-subtle">{formatDate(match.kickoffAt)}</div>}
      {status ? (
        <span className={`inline-flex items-center gap-1.5 font-medium ${live ? 'text-accent-strong' : 'text-subtle'}`}>
          {live && <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />}
          {status}
        </span>
      ) : (
        <span className="font-medium whitespace-nowrap text-ink">{match.status === 'TBD' ? 'TBC' : formatTime(match.kickoffAt)}</span>
      )}
    </div>
  );
}

function Score({ value, strong, live }) {
  return (
    <span className={`stat-number w-5 text-center text-lg leading-none ${live ? 'text-accent-strong' : strong ? 'text-ink' : 'text-subtle'}`}>
      {value}
    </span>
  );
}

/**
 * Both teams, with scores when there are any.
 * Mobile: two stacked lines with scores on the right. Desktop: home – score – away on one line.
 */
export function MatchTeams({ match, stacked = false }) {
  const scored = hasScore(match);
  const live = isLive(match.status);
  const homeWon = scored && match.homeScore > match.awayScore;
  const awayWon = scored && match.awayScore > match.homeScore;
  const nameClass = (won) => `truncate text-sm ${!scored || won || live ? 'text-ink' : 'text-muted'} ${won ? 'font-medium' : ''}`;

  return (
    <>
      {/* Stacked: mobile, or narrow columns */}
      <div className={stacked ? 'space-y-1.5' : 'space-y-1.5 sm:hidden'}>
        {[
          [match.homeTeam, match.homeTeamLogo, match.homeScore, homeWon],
          [match.awayTeam, match.awayTeamLogo, match.awayScore, awayWon],
        ].map(([name, logo, score, won]) => (
          <div key={name} className="flex items-center gap-2.5">
            <TeamCrest name={name} logo={logo} size="xs" />
            <span className={`flex-1 ${nameClass(won)}`}>{name}</span>
            {scored && <Score value={score} strong={won || match.homeScore === match.awayScore} live={live} />}
          </div>
        ))}
      </div>

      {/* One line: desktop */}
      {!stacked && (
      <div className="hidden grid-cols-[minmax(0,1fr)_4.5rem_minmax(0,1fr)] items-center gap-3 sm:grid">
        <div className="flex min-w-0 items-center justify-end gap-2.5">
          <span className={nameClass(homeWon)}>{match.homeTeam}</span>
          <TeamCrest name={match.homeTeam} logo={match.homeTeamLogo} size="sm" />
        </div>
        <div className="flex items-center justify-center gap-1">
          {scored ? (
            <>
              <Score value={match.homeScore} strong={!awayWon} live={live} />
              <span className="text-subtle">–</span>
              <Score value={match.awayScore} strong={!homeWon} live={live} />
            </>
          ) : (
            <span className="text-[13px] text-subtle">v</span>
          )}
        </div>
        <div className="flex min-w-0 items-center gap-2.5">
          <TeamCrest name={match.awayTeam} logo={match.awayTeamLogo} size="sm" />
          <span className={nameClass(awayWon)}>{match.awayTeam}</span>
        </div>
      </div>
      )}
    </>
  );
}

// One clickable fixture row. The whole row links to the match page.
export default function MatchRow({ match, showDate = false, stacked = false }) {
  return (
    <Link
      to={`/matches/${match.id}`}
      aria-label={matchSummary(match)}
      className={`group grid items-center gap-3 px-4 py-3 transition-colors hover:bg-canvas focus-visible:-outline-offset-2 ${
        showDate ? 'grid-cols-[5.5rem_minmax(0,1fr)_1rem]' : 'grid-cols-[4rem_minmax(0,1fr)_1rem] sm:grid-cols-[4.25rem_minmax(0,1fr)_1rem]'
      }`}
    >
      <MatchStatusCell match={match} showDate={showDate} />
      <MatchTeams match={match} stacked={stacked} />
      <ChevronRight size={16} className="text-line-strong transition-colors group-hover:text-muted" aria-hidden="true" />
    </Link>
  );
}

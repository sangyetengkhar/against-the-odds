/**
 * Client-side request throttle for the football data providers.
 *
 * Both free plans allow roughly 10 requests per minute. We count our own
 * requests in a sliding one-minute window, and also obey the provider's own
 * "requests left" / "reset in N seconds" headers when it sends them. When the
 * budget is used up we refuse the call locally (HTTP 429) instead of sending a
 * request that the provider would reject.
 *
 * `reserve` keeps a few slots free for important calls: head-to-head lookups
 * ask with a reserve so they can never starve the season sync.
 */
export function createRateLimiter({ limit, windowMs = 60_000, now = Date.now }) {
  const sentAt = [];
  let blockedUntil = 0;
  let providerRemaining = null;

  function prune(time) {
    while (sentAt.length && time - sentAt[0] >= windowMs) sentAt.shift();
  }

  return {
    /** Records a request and returns true if it may be sent now; returns false if the budget is used up. */
    tryAcquire({ reserve = 0 } = {}) {
      const time = now();
      prune(time);
      if (time < blockedUntil) return false;
      if (sentAt.length >= Math.max(1, limit - reserve)) return false;
      if (providerRemaining !== null && providerRemaining <= reserve) {
        // The provider says we're out; allow one probe per window so we notice when it resets.
        if (sentAt.length > 0) return false;
      }
      sentAt.push(time);
      return true;
    },

    /** Seconds until another request could be sent. */
    retryAfterSeconds() {
      const time = now();
      prune(time);
      const untilBlockEnds = Math.max(0, blockedUntil - time);
      const untilSlotFrees = sentAt.length ? Math.max(0, windowMs - (time - sentAt[0])) : 0;
      return Math.max(1, Math.ceil(Math.max(untilBlockEnds, untilSlotFrees) / 1000));
    },

    /** Applies the provider's own quota headers (either value may be null). */
    updateFromProvider({ remaining = null, resetSeconds = null } = {}) {
      if (Number.isFinite(remaining)) providerRemaining = remaining;
      if (remaining === 0 && Number.isFinite(resetSeconds) && resetSeconds > 0) {
        blockedUntil = Math.max(blockedUntil, now() + resetSeconds * 1000);
      }
    },

    /** Stops all requests for a while, e.g. after the provider answered HTTP 429. */
    blockFor(seconds) {
      blockedUntil = Math.max(blockedUntil, now() + seconds * 1000);
      providerRemaining = 0;
    },

    snapshot() {
      const time = now();
      prune(time);
      return {
        limitPerMinute: limit,
        usedThisMinute: sentAt.length,
        providerRemainingThisMinute: providerRemaining,
        blockedForSeconds: time < blockedUntil ? Math.ceil((blockedUntil - time) / 1000) : 0,
      };
    },

    reset() {
      sentAt.length = 0;
      blockedUntil = 0;
      providerRemaining = null;
    },
  };
}

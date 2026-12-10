// Shared HTTP helper for the provider adapters: throttling, timeout and network-error handling.
import { AppError } from '../../utils/AppError.js';

const REQUEST_TIMEOUT_MS = 10_000;

/**
 * Sends a throttled GET request and returns the raw Response.
 * Throws AppError 429 if the local request budget is used up, or 503 if the provider can't be reached.
 */
export async function throttledGet(url, { headers, limiter, providerName, reserve = 0 }) {
  if (!limiter.tryAcquire({ reserve })) {
    const error = new AppError(
      429,
      `${providerName} request limit reached (${limiter.snapshot().limitPerMinute} per minute). Try again in about ${limiter.retryAfterSeconds()} seconds`,
    );
    error.retryAfterSeconds = limiter.retryAfterSeconds();
    throw error;
  }

  try {
    return await fetch(url, { headers, signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) });
  } catch (error) {
    const reason = error.name === 'TimeoutError' ? 'timed out' : 'could not be reached';
    throw new AppError(503, `${providerName} ${reason}`);
  }
}

/** Parses a JSON body, turning invalid JSON into a 503 instead of a crash. */
export async function readJson(response, providerName) {
  try {
    return await response.json();
  } catch {
    throw new AppError(503, `${providerName} returned an unreadable response (HTTP ${response.status})`);
  }
}

/** Reads a numeric response header, or null when it is missing. */
export function numericHeader(response, name) {
  const value = response.headers.get(name);
  if (value === null || value === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

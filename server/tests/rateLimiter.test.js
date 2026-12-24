// Unit tests for the client-side request throttle (fake clock, no network).
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { createRateLimiter } from '../src/services/providers/rateLimiter.js';

function clock(start = 0) {
  let time = start;
  return { now: () => time, advance: (ms) => { time += ms; } };
}

describe('rate limiter', () => {
  test('allows the per-minute limit, then refuses until the window slides', () => {
    const c = clock();
    const limiter = createRateLimiter({ limit: 10, now: c.now });
    for (let i = 0; i < 10; i += 1) assert.equal(limiter.tryAcquire(), true);
    assert.equal(limiter.tryAcquire(), false);
    assert.equal(limiter.retryAfterSeconds(), 60);
    c.advance(60_000);
    assert.equal(limiter.tryAcquire(), true);
  });

  test('a reserve keeps slots free for the season sync', () => {
    const limiter = createRateLimiter({ limit: 10, now: clock().now });
    for (let i = 0; i < 8; i += 1) assert.equal(limiter.tryAcquire({ reserve: 2 }), true);
    assert.equal(limiter.tryAcquire({ reserve: 2 }), false); // head-to-head refused
    assert.equal(limiter.tryAcquire(), true); // sync still allowed
    assert.equal(limiter.tryAcquire(), true);
    assert.equal(limiter.tryAcquire(), false);
  });

  test("obeys the provider's own 'requests left' and reset headers", () => {
    const c = clock();
    const limiter = createRateLimiter({ limit: 10, now: c.now });
    assert.equal(limiter.tryAcquire(), true);
    limiter.updateFromProvider({ remaining: 0, resetSeconds: 30 });
    assert.equal(limiter.tryAcquire(), false);
    assert.equal(limiter.snapshot().blockedForSeconds, 30);
    c.advance(30_000);
    assert.equal(limiter.tryAcquire(), false); // our own request is still inside the window
    c.advance(30_000);
    assert.equal(limiter.tryAcquire(), true); // one probe per window once the block has passed
  });

  test('blockFor stops all requests after a provider 429', () => {
    const c = clock();
    const limiter = createRateLimiter({ limit: 10, now: c.now });
    limiter.blockFor(45);
    assert.equal(limiter.tryAcquire(), false);
    assert.equal(limiter.retryAfterSeconds(), 45);
    c.advance(45_000);
    assert.equal(limiter.tryAcquire(), true);
  });
});

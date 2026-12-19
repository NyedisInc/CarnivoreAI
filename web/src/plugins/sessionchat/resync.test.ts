import { afterEach, describe, expect, test, vi } from 'vitest';
import { RESYNC_BACKOFF_MAX_MS, ResyncTimer } from './store-parts';

afterEach(() => vi.useRealTimers());

describe('ResyncTimer', () => {
  test('waits the jitter, and the backoff on top after failures (doubling from 1 s, capped)', () => {
    vi.useFakeTimers();
    const timer = new ResyncTimer();
    const run = vi.fn();
    timer.soon(run, 3, () => 50);
    vi.advanceTimersByTime(4049);
    expect(run).not.toHaveBeenCalled();
    vi.advanceTimersByTime(2);
    expect(run).toHaveBeenCalledTimes(1);
    timer.soon(run, 40, () => 0);
    vi.advanceTimersByTime(RESYNC_BACKOFF_MAX_MS - 1);
    expect(run).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(2);
    expect(run).toHaveBeenCalledTimes(2);
  });
  test('one wait at a time, and cancel drops it', () => {
    vi.useFakeTimers();
    const timer = new ResyncTimer();
    const run = vi.fn();
    timer.soon(run, 0, () => 10);
    timer.soon(run, 0, () => 10);
    expect(timer.waiting).toBe(true);
    timer.cancel();
    vi.advanceTimersByTime(100);
    expect(run).not.toHaveBeenCalled();
  });
});

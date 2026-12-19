/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const h = vi.hoisted(() => ({
  reads: [] as string[],
  answer: null as null | ((path: string) => Promise<unknown>),
  topics: null as null | ((t: string[]) => void),
  poll: null as null | { refresh: () => void; ms: number; topics: readonly string[] },
  live: true,
  delta: null as null | { touches: (d: unknown) => boolean; fallback: (topic: string) => boolean; refresh: () => void },
  stopped: [] as string[],
}));

vi.mock('../../sdk', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../sdk')>();
  return {
    ...real,
    authFetch: (path: string) => { h.reads.push(path); return h.answer!(path); },
    resourcePush: () => ({
      onChange: (fn: (t: string[]) => void) => { h.topics = fn; return () => { h.stopped.push('liveness'); }; },
      isLive: () => h.live,
      pushOrPoll: (refresh: () => void, ms: number, topics: readonly string[]) => { h.poll = { refresh, ms, topics }; return () => { h.stopped.push('poll'); }; },
    }),
  };
});
vi.mock('../../sdk/task-manager-delta', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../sdk/task-manager-delta')>();
  return {
    ...real,
    deltaLive: () => h.live,
    followTaskManagerDelta: (follower: { touches: (d: unknown) => boolean; fallback: (topic: string) => boolean; refresh: () => void }) => { h.delta = follower; return () => { h.stopped.push('delta'); }; },
  };
});

import { ApiError, LIVENESS } from '../../sdk';
import { createPeekFeed, PEEK_COALESCE_MS, PEEK_POLL_MS } from './peek-feed.svelte';

const item = (text: string) => ({ id: 5, list: '7', text, state: 'done', thread: [] });
const frame = (...changed: number[]) => ({ seq: 1, epoch: 'e', lists: [{ list: '7', items: changed.map((id) => ({ id })), deleted: [] }] });

beforeEach(() => { h.reads = []; h.stopped = []; h.topics = null; h.poll = null; h.delta = null; h.live = true; vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe('createPeekFeed reads', () => {
  test('loads the one task by id, whole', async () => {
    h.answer = async () => item('first');
    const feed = createPeekFeed(5);
    expect(feed.status).toBe('loading');
    await feed.load();
    expect(h.reads).toEqual(['/cplugs/huddle/items/5']);
    expect([feed.status, feed.item?.text]).toEqual(['ready', 'first']);
    feed.dispose();
  });

  test('a 404 is gone (the item is dropped), any other failure is an error with a sentence and nothing shown', async () => {
    h.answer = async () => { throw new ApiError('no', 404, 'task_manager_not_found', null); };
    const gone = createPeekFeed(5);
    await gone.load();
    expect([gone.status, gone.item]).toEqual(['gone', null]);
    h.answer = async () => { throw new ApiError('boom', 500, null, null); };
    const bad = createPeekFeed(5);
    await bad.load();
    expect(bad.status).toBe('error');
    expect(bad.error).not.toBe('');
    gone.dispose(); bad.dispose();
  });

  test('a failed re-read keeps what is shown', async () => {
    h.answer = async () => item('kept');
    const feed = createPeekFeed(5);
    await feed.load();
    h.answer = async () => { throw new ApiError('boom', 500, null, null); };
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    await feed.load();
    expect([feed.status, feed.item?.text]).toEqual(['ready', 'kept']);
    expect(warn).toHaveBeenCalled();
    warn.mockRestore(); feed.dispose();
  });

  test('an older read that lands after a newer one does not overwrite it, and dispose stops every follower', async () => {
    let release: (value: unknown) => void = () => {};
    let call = 0;
    h.answer = () => (++call === 1 ? new Promise((r) => { release = r; }) : Promise.resolve(item('newer')));
    const feed = createPeekFeed(5);
    const slow = feed.load();
    await feed.load();
    release(item('older'));
    await slow;
    expect(feed.item?.text).toBe('newer');
    feed.dispose();
    expect(h.stopped.sort()).toEqual(['delta', 'liveness', 'poll']);
  });
});

describe('createPeekFeed follows the push', () => {
  test('with the delta live ONLY a frame that names this task re-reads, and a burst costs one read after the pause', async () => {
    h.answer = async () => item('v1');
    const feed = createPeekFeed(5);
    await feed.load();
    h.reads = [];
    expect(h.delta!.touches(frame(9, 11))).toBe(false);
    expect(h.delta!.touches(frame(9, 5))).toBe(true);
    h.answer = async () => item('v2');
    h.delta!.refresh(); h.delta!.refresh(); h.delta!.refresh();
    await vi.advanceTimersByTimeAsync(PEEK_COALESCE_MS + 10);
    expect(h.reads).toHaveLength(1);
    expect(feed.item?.text).toBe('v2');
    feed.dispose();
  });

  test('a topic move with the delta live costs nothing, and no clock polls while the push is up', async () => {
    h.answer = async () => item('v1');
    const feed = createPeekFeed(5);
    await feed.load();
    h.reads = [];
    h.topics!(['cplug.taskmanager.list:all']);
    h.poll!.refresh();
    await vi.advanceTimersByTimeAsync(PEEK_COALESCE_MS * 4);
    expect(h.reads).toEqual([]);
    feed.dispose();
  });

  test('a server that announces no delta falls back to its list topics, and only those', async () => {
    h.answer = async () => item('v1');
    const feed = createPeekFeed(5);
    expect(h.delta!.fallback('cplug.taskmanager.list:7')).toBe(true);
    expect(h.delta!.fallback('projects')).toBe(false);
    feed.dispose();
  });

  test('a reconnect of the push re-reads, once', async () => {
    h.answer = async () => item('v1');
    const feed = createPeekFeed(5);
    await feed.load();
    h.reads = [];
    h.answer = async () => item('after the gap');
    h.topics!([LIVENESS]);
    h.poll!.refresh();
    await vi.advanceTimersByTimeAsync(PEEK_COALESCE_MS + 10);
    expect(h.reads).toHaveLength(1);
    expect(feed.item?.text).toBe('after the gap');
    feed.dispose();
  });

  test('while the push is down the poll re-reads, on the push\'s own fallback cadence', async () => {
    h.answer = async () => item('v1');
    const feed = createPeekFeed(5);
    await feed.load();
    h.reads = [];
    expect(h.poll!.ms).toBe(PEEK_POLL_MS);
    h.live = false;
    h.poll!.refresh();
    await vi.advanceTimersByTimeAsync(PEEK_COALESCE_MS + 10);
    expect(h.reads).toHaveLength(1);
    feed.dispose();
  });
});

describe('createPeekFeed shows the owner\'s own send', () => {
  test('a whole item in the answer is shown at once and a read already out cannot bring back the older thread', async () => {
    let release: (value: unknown) => void = () => {};
    h.answer = () => new Promise((r) => { release = r; });
    const feed = createPeekFeed(5);
    const outstanding = feed.load();
    feed.landed({ item: item('with my reply'), message: {} });
    expect(feed.item?.text).toBe('with my reply');
    release(item('older'));
    await outstanding;
    expect(feed.item?.text).toBe('with my reply');
    feed.dispose();
  });

  test('an answer without a whole item (or for another task) reads the task now', async () => {
    h.answer = async () => item('read');
    const feed = createPeekFeed(5);
    feed.landed({ item: { ...item('slim'), thread_slim: true } });
    await vi.advanceTimersByTimeAsync(1);
    expect(h.reads).toEqual(['/cplugs/huddle/items/5']);
    expect(feed.item?.text).toBe('read');
    feed.dispose();
  });
});

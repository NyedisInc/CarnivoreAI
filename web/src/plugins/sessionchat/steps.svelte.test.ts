import { describe, expect, test } from 'vitest';
import { LIST_CONCURRENCY, MAX_DETAILS, MAX_SUMMARIES, StepCache } from './steps.svelte';
import { detail, flush, harness, releaseAll } from './fixtures/steps-harness.test-helpers';

const idList = (n: number, from = 0): string[] => Array.from({ length: n }, (_, i) => `id${from + i}`);

describe('summaries', () => {
  test('a long list goes out in batches of at most 100 ids, two at a time', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    cache.wantSummaries(idList(250));
    expect(h.lists.map((ids) => ids.length)).toEqual([100, 100].slice(0, LIST_CONCURRENCY));
    await releaseAll(h);
    expect(h.lists.map((ids) => ids.length)).toEqual([100, 100, 50]);
    expect(idList(250).every((id) => cache.summary(id)?.status === 'ready')).toBe(true);
  });

  test('an id already asked for is never asked again, loading or landed', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    cache.wantSummaries(['a', 'b', 'a']);
    cache.wantSummaries(['b', 'c']);
    expect(h.lists).toEqual([['a', 'b'], ['c']]);
    await releaseAll(h);
    cache.wantSummaries(['a', 'b', 'c']);
    expect(h.lists).toHaveLength(2);
  });

  test('a step the server cannot show is missing, never retried', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    cache.wantSummaries(['gone1', 'ok']);
    await releaseAll(h);
    expect(cache.summary('gone1')).toEqual({ status: 'missing', value: null, reason: 'stale' });
    cache.retry();
    expect(h.lists).toHaveLength(1);
  });

  test('a failed call fails its batch, retry asks again, and the step then lands', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.fail.list = true;
    cache.wantSummaries(['a', 'b']);
    await releaseAll(h);
    expect(cache.summary('a')?.status).toBe('failed');
    h.fail.list = false;
    cache.retry();
    expect(cache.summary('a')?.status).toBe('loading');
    await releaseAll(h);
    expect(cache.summary('a')?.status).toBe('ready');
    expect(h.lists).toHaveLength(2);
  });

  test('the cache holds at most MAX_SUMMARIES, oldest first', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    cache.wantSummaries(idList(MAX_SUMMARIES));
    await releaseAll(h);
    cache.wantSummaries(['extra']);
    await releaseAll(h);
    expect(cache.summary('id0')).toBeUndefined();
    expect(cache.summary('extra')?.status).toBe('ready');
    expect(cache.summary(`id${MAX_SUMMARIES - 1}`)?.status).toBe('ready');
  });
});

describe('details', () => {
  test('one detail is read once, only on request, and kept when finished', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    cache.wantDetail('a');
    cache.wantDetail('a');
    expect(h.details).toEqual(['a']);
    await releaseAll(h);
    expect(cache.detail('a')?.status).toBe('ready');
    cache.refreshRunning();
    cache.wantDetail('a');
    expect(h.details).toEqual(['a']);
  });

  test('a running step is read again when told, once at a time, and becomes finished', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.state.value = 'running';
    cache.wantDetail('a');
    await releaseAll(h);
    cache.refreshRunning();
    cache.refreshRunning();
    expect(h.details).toEqual(['a', 'a']);
    h.state.value = 'done';
    await releaseAll(h);
    const entry = cache.detail('a');
    expect(entry?.status === 'ready' && entry.value.state).toBe('done');
    expect(h.details).toHaveLength(3);
    cache.refreshRunning();
    expect(h.details).toHaveLength(3);
  });

  test('an interrupted step is read again when told, since the server alone says it became finished', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.state.value = 'interrupted';
    cache.wantDetail('a');
    await releaseAll(h);
    cache.refreshRunning(['a']);
    expect(h.details).toEqual(['a', 'a']);
    h.state.value = 'done';
    await releaseAll(h);
    const entry = cache.detail('a');
    expect(entry?.status === 'ready' && entry.value.state).toBe('done');
    cache.refreshRunning();
    expect(h.details).toHaveLength(2);
  });

  test('a failed refresh keeps the value shown; a failed first read is failed and retry asks again', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.state.value = 'running';
    cache.wantDetail('a');
    await releaseAll(h);
    h.fail.detail = new Error('down');
    cache.refreshRunning();
    await releaseAll(h);
    expect(cache.detail('a')?.status).toBe('ready');
    cache.wantDetail('b');
    await releaseAll(h);
    expect(cache.detail('b')?.status).toBe('failed');
    h.fail.detail = null;
    h.state.value = 'done';
    cache.retry();
    await releaseAll(h);
    expect(cache.detail('b')?.status).toBe('ready');
  });

  test('a 404 is missing, not failed', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.fail.detail = Object.assign(new Error('no'), { status: 404 });
    cache.wantDetail('a');
    await releaseAll(h);
    expect(cache.detail('a')).toEqual({ status: 'missing', value: null, reason: 'other_session' });
  });

  test('the cache holds at most MAX_DETAILS', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    for (const id of idList(MAX_DETAILS + 5)) cache.wantDetail(id);
    await releaseAll(h);
    cache.wantDetail('last');
    expect(cache.detail('id0')).toBeUndefined();
    expect(cache.detail('last')?.status).toBe('loading');
  });
});

describe('a closed or switched session', () => {
  test('answers that land after dispose are dropped', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    cache.wantSummaries(['b']);
    cache.dispose();
    await releaseAll(h);
    expect(cache.summary('b')?.status).toBe('loading');
    cache.wantSummaries(['c']);
    expect(cache.summary('c')).toBeUndefined();
  });
});

describe('summaries carry the state', () => {
  const stateOf = (cache: StepCache, id: string): string | undefined => cache.progress(id)?.state;

  test('a running summary is read again when told and becomes done; a settled one is never read again', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.listState.value = 'running';
    cache.wantSummaries(['a']);
    await releaseAll(h);
    expect(stateOf(cache, 'a')).toBe('running');
    h.listState.value = 'done';
    cache.refreshRunning();
    cache.refreshRunning();
    expect(h.lists).toHaveLength(2);
    await releaseAll(h);
    expect(stateOf(cache, 'a')).toBe('done');
    cache.refreshRunning();
    expect(h.lists).toHaveLength(2);
  });

  test('a failed or unknown summary is never read again, an interrupted one only while it is in the newest run', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    for (const state of ['unknown', 'failed', 'interrupted'] as const) {
      h.listState.value = state;
      cache.wantSummaries([state]);
      await releaseAll(h);
    }
    h.lists.length = 0;
    cache.refreshRunning();
    expect(h.lists).toEqual([]);
    cache.refreshRunning(['interrupted']);
    expect(h.lists).toEqual([['interrupted']]);
  });

  test('a re-read of many summaries goes out in batches of at most 100, and a failed re-read keeps what was shown', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.listState.value = 'running';
    cache.wantSummaries(idList(130));
    await releaseAll(h);
    h.lists.length = 0;
    h.fail.list = true;
    cache.refreshRunning();
    await releaseAll(h);
    expect(h.lists.map((ids) => ids.length).sort((a, b) => a - b)).toEqual([30, 100]);
    expect(stateOf(cache, 'id0')).toBe('running');
    h.fail.list = false;
    cache.refreshRunning();
    await releaseAll(h);
    expect(h.lists).toHaveLength(4);
  });

  test('the newer read wins: a detail read after the list decides, and a list read after the detail does', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.listState.value = 'running';
    cache.wantSummaries(['a']);
    await releaseAll(h);
    h.state.value = 'done';
    cache.wantDetail('a');
    await releaseAll(h);
    expect(stateOf(cache, 'a')).toBe('done');
    expect(cache.detailView('a')?.status).toBe('ready');
    h.listState.value = 'failed';
    h.state.value = 'failed';
    cache.wantSummaries(['b']);
    cache.wantDetail('b');
    await releaseAll(h);
    expect(stateOf(cache, 'b')).toBe('failed');
  });

  test('a list read that disagrees with an opened detail hides it until the detail is read again, and the two then agree', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.listState.value = 'running';
    h.state.value = 'running';
    cache.wantSummaries(['a']);
    cache.wantDetail('a');
    await releaseAll(h);
    h.listState.value = 'done';
    h.state.value = 'done';
    cache.refreshRunning();
    await flush();
    expect(h.open).toHaveLength(2);
    h.open[1]!();
    await flush();
    expect(stateOf(cache, 'a')).toBe('done');
    expect(cache.detailView('a')?.status).toBe('loading');
    await releaseAll(h);
    const view = cache.detailView('a');
    expect(view?.status === 'ready' && view.value.state).toBe('done');
  });
});

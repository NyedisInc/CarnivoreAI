import { beforeEach, describe, expect, test } from 'vitest';
import { StepCache } from './steps.svelte';
import { flush, harness, releaseAll } from './fixtures/steps-harness.test-helpers';
import { ChatStore } from './store.svelte';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { FakeApi, FakeFeed, cursorAt, ev, page, state, summaryOf } from './fixtures/chat';
import { newestRun } from './model';

beforeEach(() => { drafts.clear(); sends.reset(); });

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
};

describe('B: a detail whose first read is out is read again when the stream moves', () => {
  test('refreshRunning while the first detail read is out asks once more after it lands', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.state.value = 'running';
    cache.wantDetail('a');
    cache.refreshRunning();
    await releaseAll(h);
    expect(h.details).toEqual(['a', 'a']);
  });

  test('a list re-read that lands while the first detail read is out sends the detail back for another read', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.listState.value = 'running';
    cache.wantSummaries(['a']);
    await releaseAll(h);
    cache.refreshRunning();
    h.state.value = 'running';
    cache.wantDetail('a');
    h.listState.value = 'done';
    h.open.splice(0, 1)[0]!();
    await flush();
    h.state.value = 'done';
    await releaseAll(h);
    expect(h.details).toEqual(['a', 'a']);
    const entry = cache.detail('a');
    expect(entry?.status === 'ready' && entry.value.state).toBe('done');
  });
});

describe('D: a stopped detail outside the newest run is not read on every append', () => {
  test('only the newest run is read again; a running one always is', async () => {
    const h = harness();
    const cache = new StepCache(h.readers);
    h.state.value = 'interrupted';
    cache.wantDetail('old');
    cache.wantDetail('new');
    await releaseAll(h);
    cache.refreshRunning(['new']);
    await releaseAll(h);
    expect(h.details).toEqual(['old', 'new', 'new']);
  });
});

async function open(events = [ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' }), ev(40, 'reply')], row?: () => { activity_status: string }): Promise<{ store: ChatStore; api: FakeApi; feed: FakeFeed }> {
  const api = new FakeApi();
  const feed = new FakeFeed();
  api.newest = page(events, { next: cursorAt(100) });
  api.stateAnswer = state(100);
  const store = new ChatStore('ses_1', { api, feed, row } as never);
  store.start();
  await settle();
  return { store, api, feed };
}

describe('H: catching up retries a re-read that failed even when the file did not move', () => {
  test('catchUp asks the unfinished steps again', async () => {
    const { store, api } = await open();
    const id = newestRun(store.events)!.stepIds[0]!;
    api.stepsAnswer = (ids) => ids.map((one) => summaryOf(one, { state: 'running' }));
    store.wantRunSteps(newestRun(store.events)!);
    await settle();
    const before = api.of('steps').length;
    expect(store.steps.summary(id)?.status).toBe('ready');
    store.catchUp();
    await settle();
    expect(api.of('steps').length).toBeGreaterThan(before);
  });
});

describe('C: a running call of an older conversation reads stopped, a live one of the newest does not', () => {
  test('the older conversation cannot gain a result', async () => {
    const OLD = 'conv-0';
    const oldCall = ev(20, 'tool_call', { name: 'Bash' }, { id: 'old-call', pos: { conv: OLD, file_key: 'main', offset: 20, serial: 's-old' } });
    const events = [
      ev(10, 'prompt', {}, { id: 'old-prompt', pos: { conv: OLD, file_key: 'main', offset: 10, serial: 's-op' } }), oldCall,
      ev(50, 'prompt'), ev(60, 'tool_call', { name: 'Bash' }),
    ];
    const { store, api } = await open(events, () => ({ activity_status: 'working' }));
    store.convOrder = [OLD, 'conv-1'];
    store.win.events = [events[0]!, events[1]!, events[2]!, events[3]!];
    api.stepsAnswer = (ids) => ids.map((one) => summaryOf(one, { state: 'running' }));
    store.steps.wantSummaries(['old-call', events[3]!.id]);
    await settle();
    expect(store.stepProgress('old-call')?.state).toBe('interrupted');
    expect(store.stepProgress(events[3]!.id)?.state).toBe('running');
  });
});

import { beforeEach, describe, expect, test } from 'vitest';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { newestRun } from './model';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, UUID, cursorAt, ev, frame, page, state } from './fixtures/chat';
import type { StepDetail } from './step-types';

beforeEach(() => { drafts.clear(); sends.reset(); });

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
};

async function open(): Promise<{ store: ChatStore; api: FakeApi; feed: FakeFeed }> {
  const api = new FakeApi();
  const feed = new FakeFeed();
  api.newest = page([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' }), ev(30, 'tool_call', { name: 'Read' }), ev(40, 'reply')], { next: cursorAt(100) });
  const store = new ChatStore('ses_1', { api, feed });
  store.start();
  await settle();
  return { store, api, feed };
}

const detailOf = (id: string, stepState: StepDetail['state']): StepDetail => ({
  session_uuid: UUID, id, available: true, kind: 'command', name: 'Bash', target: '', started: null, ended: null, state: stepState, failed: false,
  input: {}, input_truncated: false, input_chars: 0, result: null, error: null, agent: null,
});

describe('store steps', () => {
  test('the newest run is the tool calls of the held events, and a run reads its summaries once', async () => {
    const { store, api } = await open();
    expect(newestRun(store.events)?.stepIds).toHaveLength(2);
    store.wantRunSteps(newestRun(store.events)!);
    store.wantRunSteps(newestRun(store.events)!);
    await settle();
    expect(api.of('steps')).toEqual(['steps 2']);
    expect(store.steps.summary(newestRun(store.events)!.stepIds[0]!)?.status).toBe('ready');
  });

  test('nothing is read while no view is shown', async () => {
    const { store, api } = await open();
    store.addViewer().setVisible(false);
    store.wantRunSteps(newestRun(store.events)!);
    store.wantStepDetail(newestRun(store.events)!.stepIds[0]!);
    await settle();
    expect(api.of('step')).toEqual([]);
  });

  test('an open running step is read again when the stream moves, and ends up finished', async () => {
    const { store, api, feed } = await open();
    let current: StepDetail['state'] = 'running';
    api.stepAnswer = (id) => detailOf(id, current);
    const id = newestRun(store.events)!.stepIds[0]!;
    store.wantStepDetail(id);
    await settle();
    current = 'done';
    api.stateAnswer = state(120, { seq: 1 });
    feed.push(frame(1, 120));
    await settle();
    const entry = store.steps.detail(id);
    expect(entry?.status === 'ready' && entry.value.state).toBe('done');
    expect(api.of('step ')).toHaveLength(2);
  });

  test('an answer that lands after dispose is dropped', async () => {
    const { store, api } = await open();
    let release: () => void = () => {};
    api.gates.push(new Promise<void>((resolve) => { release = resolve; }));
    const id = newestRun(store.events)!.stepIds[0]!;
    store.wantStepDetail(id);
    store.dispose();
    api.stepAnswer = (one) => detailOf(one, 'done');
    release();
    await settle();
    expect(store.steps.detail(id)?.status).toBe('loading');
  });
});

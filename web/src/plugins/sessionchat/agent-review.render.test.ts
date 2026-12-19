/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import ChatScreen from './ChatScreen.svelte';
import { AgentNav } from './agent-ref.svelte';
import { AgentChatStore } from './agent-store.svelte';
import { setChatDeps } from './registry.svelte';
import { ChatStore } from './store.svelte';
import { settle } from './fixtures/work-draw.test-helpers';
import { FakeApi, FakeFeed, aev, agentCursorAt, agentWindow, cursorAt, ev, page, state, summaryOf } from './fixtures/chat';
import { ApiError } from '../sdk';
import { FEATURE_TOPICS } from './feed';
import type { StepSummary } from './step-types';

const callEvent = ev(20, 'tool_call', { name: 'Agent', tool_use_id: 't1' });
const steps = (ids: readonly string[]): StepSummary[] =>
  ids.map((id) => (id === callEvent.id ? summaryOf(id, { kind: 'agent', name: 'Agent', target: 'check the tests', state: 'running', agent: { id: 'a1', thread: 'agent:a1' } }) : summaryOf(id, { target: id })));

async function mountChat(nav: AgentNav, api = new FakeApi(), feed = new FakeFeed(), answer: (ids: readonly string[]) => StepSummary[] = steps) {
  api.newest = page([ev(10, 'prompt'), callEvent], { next: cursorAt(100) });
  api.stateAnswer = state(100);
  api.stepsAnswer = answer;
  api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 5, 'prompt'), aev('a1', 6, 'reply')], agentCursorAt('a1', 6)));
  setChatDeps({ api, feed });
  const store = new ChatStore('ses_1', { api, feed } as never);
  store.start();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ChatScreen, { target, props: { store, level: 'work', agents: nav } });
  await settle();
  return { api, feed, store, target, app };
}

const keyButton = (t: HTMLElement): HTMLButtonElement => t.querySelector<HTMLButtonElement>('[data-sc-agent-key] button')!;

afterEach(() => {
  document.body.innerHTML = '';
  setChatDeps(null);
  vi.useRealTimers();
});

describe('focus', () => {
  test('opening lands focus on the layer\'s back key, and back puts it on the key that opened it', async () => {
    const d = await mountChat(new AgentNav());
    keyButton(d.target).focus();
    keyButton(d.target).click();
    await settle();
    const backKey = d.target.querySelector<HTMLButtonElement>('[data-sc-agent-back]')!;
    expect(document.activeElement).toBe(backKey);
    backKey.click();
    await settle();
    expect(d.target.querySelector('[data-sc-agent]')).toBeNull();
    expect(document.activeElement).toBe(keyButton(d.target));
    unmount(d.app, { outro: false });
  });

  test('when the key is gone, focus goes to that step\'s own line', async () => {
    const d = await mountChat(new AgentNav());
    keyButton(d.target).click();
    await settle();
    keyButton(d.target).remove();
    d.target.querySelector<HTMLButtonElement>('[data-sc-agent-back]')!.click();
    await settle();
    expect(document.activeElement).toBe(d.target.querySelector('[data-sc-step-id] [data-sc-toggle]'));
    unmount(d.app, { outro: false });
  });
});

describe('focus keeps the main chat where it was', () => {
  test('back from an agent view focuses the opener without scrolling to it', async () => {
    const d = await mountChat(new AgentNav());
    const key = keyButton(d.target);
    key.click();
    await settle();
    const spy = vi.spyOn(key, 'focus');
    d.target.querySelector<HTMLButtonElement>('[data-sc-agent-back]')!.click();
    await settle();
    expect(spy).toHaveBeenCalledWith({ preventScroll: true });
    unmount(d.app, { outro: false });
  });
});

describe('the time of a running background agent', () => {
  test('a launch that has no end yet shows no time, not the 0.1 s of the launch call', async () => {
    const launch = (ids: readonly string[]): StepSummary[] => ids.map((id) => summaryOf(id, { kind: 'agent', name: 'Agent', target: 'bg', state: 'done',
      started: '2026-12-11T10:00:00.000Z', ended: '2026-12-11T10:00:00.100Z', agent: { id: 'a1', thread: 'agent:a1' } }));
    const d = await mountChat(new AgentNav(), new FakeApi(), new FakeFeed(), launch);
    expect(d.target.querySelector('[data-sc-step-id]')).not.toBeNull();
    expect(d.target.querySelector('[data-sc-step-id] .sc-wk-time')).toBeNull();
    unmount(d.app, { outro: false });
  });
});

describe('the open stack', () => {
  test('a remount of the same session keeps the agent views open, another session closes them', async () => {
    const nav = new AgentNav();
    const d = await mountChat(nav);
    keyButton(d.target).click();
    await settle();
    expect(nav.depth).toBe(1);
    unmount(d.app, { outro: false });
    const again = await mountChat(nav);
    expect(nav.depth).toBe(1);
    expect(again.target.querySelector('[data-sc-agent]')).not.toBeNull();
    unmount(again.app, { outro: false });
    const other = new ChatStore('ses_2', { api: new FakeApi(), feed: new FakeFeed() } as never);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(ChatScreen, { target, props: { store: other, level: 'work', agents: nav } });
    flushSync();
    expect(nav.depth).toBe(0);
    unmount(app, { outro: false });
  });
});

describe('the feature switch', () => {
  test('turning it off blocks the chat and closes every open agent view', async () => {
    const nav = new AgentNav();
    const d = await mountChat(nav);
    keyButton(d.target).click();
    await settle();
    expect(nav.depth).toBe(1);
    const off = async (): Promise<never> => { throw new ApiError('off', 409, 'cplug_disabled'); };
    d.api.state = off;
    d.feed.topics.forEach((handler) => handler([FEATURE_TOPICS[0]!]));
    await settle();
    expect(nav.depth).toBe(0);
    expect(d.target.querySelector('[data-sc-agent]')).toBeNull();
    expect(d.target.querySelector('[data-session-chat]')?.getAttribute('data-sc-block')).toBe('off');
    unmount(d.app, { outro: false });
  });

  test('an agent store alone goes blocked on the switch turning off (it follows the feature topic itself)', async () => {
    const api = new FakeApi();
    api.stateAnswer = state(100);
    api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 5, 'prompt')], agentCursorAt('a1', 5)));
    const feed = new FakeFeed();
    const ref = { key: 'a1', agentId: 'a1', thread: 'agent:a1', stepId: 's', title: 'x', parent: { stepProgress: () => null, stepsLive: true, session: 'ses_1', events: [] } as never };
    const store = new AgentChatStore('ses_1', { api, feed }, ref);
    store.start();
    await settle();
    expect(store.phase).toBe('ready');
    api.state = async () => { throw new ApiError('off', 409, 'cplug_disabled'); };
    feed.topics.forEach((handler) => handler([FEATURE_TOPICS[0]!]));
    await settle();
    expect(store.phase).toBe('blocked');
    expect(store.block).toBe('off');
    store.dispose();
  });
});

describe('the fallback tick', () => {
  test('waits the shared jitter before it reads, like the main store (the backoff is the shared timer, tested in resync.test.ts)', async () => {
    vi.useFakeTimers();
    const api = new FakeApi();
    api.stateAnswer = state(100);
    api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 5, 'prompt')], agentCursorAt('a1', 5)));
    const feed = new FakeFeed();
    const ref = { key: 'a1', agentId: 'a1', thread: 'agent:a1', stepId: 's', title: 'x', parent: { stepProgress: () => null, stepsLive: true, session: 'ses_1', events: [] } as never };
    const store = new AgentChatStore('ses_1', { api, feed, jitterMs: () => 100 }, ref);
    store.start();
    await vi.advanceTimersByTimeAsync(0);
    const forwards = (): number => api.agentCalls.filter((call) => call.after !== undefined).length;
    feed.fallbacks.forEach((run) => run());
    await vi.advanceTimersByTimeAsync(99);
    expect(forwards()).toBe(0);
    await vi.advanceTimersByTimeAsync(2);
    expect(forwards()).toBeGreaterThan(0);
    store.dispose();
  });
});

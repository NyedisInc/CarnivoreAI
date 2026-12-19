import { describe, expect, test } from 'vitest';
import { ApiError } from '../sdk';
import { AgentChatStore } from './agent-store.svelte';
import type { FirstWindow, OlderWindow, WindowSource } from './window-source';
import type { WindowPolicy } from './window-policy';
import { WindowStore } from './window-store.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, aev, agentCursorAt, agentWindow, cursorAt, ev, frame, page, state } from './fixtures/chat';
import { isAgentLine } from './events';
import type { LiveState } from './types';
import type { DeltaFrame, EventsPage } from './types';
import type { FrameVerdict } from './window-source';

class Script implements WindowSource<number> {
  reads: string[] = [];
  newestPage: EventsPage = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100) });
  forwards: EventsPage[] = [];
  olders: OlderWindow<number>[] = [];
  failNext: Error | null = null;
  verdictOf: (frame: DeltaFrame, offset: number) => FrameVerdict = (f, offset) => ((f.moved['main']?.[0] ?? 0) > offset ? 'forward' : 'none');
  maxEvents: number | undefined;
  rank = (): number => 0;

  async newest(): Promise<FirstWindow<number>> {
    this.reads.push('newest');
    if (this.failNext) throw this.failNext;
    return { page: this.newestPage, cursor: this.newestPage.next, older: 5 };
  }

  async forward(cursor: string): Promise<EventsPage> {
    this.reads.push(`forward ${cursor}`);
    if (this.failNext) throw this.failNext;
    return this.forwards.shift() ?? page([], { next: cursor });
  }

  async older(token: number): Promise<OlderWindow<number>> {
    this.reads.push(`older ${token}`);
    return this.olders.shift() ?? { page: page([]), next: null };
  }

  verdict(f: DeltaFrame, offset: number): FrameVerdict {
    return this.verdictOf(f, offset);
  }
}

function probePolicy(source: Script, trimmed?: WindowPolicy<number>['trimmedPlace']): WindowPolicy<number> {
  return { source, attach: () => {}, stepsCanFinish: () => true, onTopics: () => {}, ...(trimmed ? { trimmedPlace: trimmed } : {}) };
}

function probe(source: Script, deps: ConstructorParameters<typeof WindowStore>[1], trimmed?: WindowPolicy<number>['trimmedPlace']): WindowStore<number> {
  return new WindowStore<number>('ses_1', deps, probePolicy(source, trimmed));
}

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
};

async function open(setup: (source: Script, api: FakeApi) => void = () => {}): Promise<{ store: WindowStore<number>; source: Script; api: FakeApi; feed: FakeFeed }> {
  const source = new Script();
  const api = new FakeApi();
  const feed = new FakeFeed();
  setup(source, api);
  const store = probe(source, { api, feed, jitterMs: () => 0 });
  store.start();
  await settle();
  return { store, source, api, feed };
}

describe('the first window', () => {
  test('reads the state, then the newest window, and is ready with its cursors', async () => {
    const { store, api, source } = await open();
    expect(store.phase).toBe('ready');
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20]);
    expect(api.of('state')).toHaveLength(1);
    expect(source.reads).toEqual(['newest']);
    expect(store.hasOlder).toBe(true);
  });

  test('a hidden store reads nothing until a viewer shows it', async () => {
    const source = new Script();
    const api = new FakeApi();
    const store = probe(source, { api, feed: new FakeFeed(), jitterMs: () => 0 });
    const viewer = store.addViewer();
    store.start();
    await settle();
    expect(source.reads).toEqual([]);
    viewer.setVisible(true);
    await settle();
    expect(source.reads).toEqual(['newest']);
  });

  test('a blocked feature is a plain state, a failed read an error line', async () => {
    const off = await open((source) => { source.failNext = new ApiError('off', 404, 'timeline_off'); });
    expect(off.store.phase).toBe('blocked');
    expect(off.store.block).toBe('off');
    const bad = await open((source) => { source.failNext = new Error('boom'); });
    expect(bad.store.phase).toBe('error');
    expect(bad.store.error).not.toBe('');
  });
});

describe('following the push', () => {
  test('a frame that moved the file past the cursor reads forward; a repeated or old frame reads nothing', async () => {
    const { store, source, feed } = await open((s) => { s.forwards = [page([ev(120, 'reply')], { next: cursorAt(120), end: true })]; });
    feed.push(frame(1, 120));
    await settle();
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20, 120]);
    expect(source.reads.filter((r) => r.startsWith('forward'))).toHaveLength(1);
    feed.push(frame(1, 120));
    await settle();
    expect(source.reads.filter((r) => r.startsWith('forward'))).toHaveLength(1);
  });

  test('a verdict of reload reads the newest window again', async () => {
    const { source, feed } = await open((s) => { s.verdictOf = () => 'reload'; });
    feed.push(frame(1, 120));
    await settle();
    expect(source.reads.filter((r) => r === 'newest')).toHaveLength(2);
  });

  test('a frame that arrives while hidden is read once the store is shown', async () => {
    const source = new Script();
    source.forwards = [page([ev(120, 'reply')], { next: cursorAt(120) })];
    const feed = new FakeFeed();
    const store = probe(source, { api: new FakeApi(), feed, jitterMs: () => 0 });
    const viewer = store.addViewer();
    viewer.setVisible(true);
    store.start();
    await settle();
    viewer.setVisible(false);
    feed.push(frame(1, 120));
    await settle();
    expect(store.events).toHaveLength(2);
    viewer.setVisible(true);
    await settle();
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20, 120]);
  });

  test('a reset page reloads everything', async () => {
    const { source, feed } = await open((s) => { s.forwards = [page([], { reset: 'truncated' as never })]; });
    feed.push(frame(1, 120));
    await settle();
    expect(source.reads.filter((r) => r === 'newest')).toHaveLength(2);
  });
});

describe('older windows and the cap', () => {
  test('an older window goes in front and moves the token; none left ends it', async () => {
    const { store, source } = await open((s) => { s.olders = [{ page: page([ev(5, 'prompt')], { next_before: null }), next: null }]; });
    expect(await store.loadOlder()).toBe(true);
    expect(source.reads).toContain('older 5');
    expect(store.events.map((e) => e.pos.offset)).toEqual([5, 10, 20]);
    expect(store.hasOlder).toBe(false);
    expect(await store.loadOlder()).toBe(false);
  });

  test('reading past the cap lets the newest end go, and a forward read waits for a load', async () => {
    const { store, source, feed } = await open((s) => { s.maxEvents = 2; s.olders = [{ page: page([ev(5, 'prompt')]), next: 4 }]; });
    expect(await store.loadOlder()).toBe(true);
    expect(store.capped).toBe(true);
    expect(store.events.map((e) => e.pos.offset)).toEqual([5, 10]);
    feed.push(frame(1, 120));
    await settle();
    expect(source.reads.some((r) => r.startsWith('forward'))).toBe(false);
    await store.load();
    expect(store.capped).toBe(false);
  });
});

describe('failures', () => {
  test('a failing resync backs off: the fallback tick waits the jitter plus the doubling backoff', async () => {
    const { store, source, feed } = await open();
    source.failNext = new Error('down');
    source.verdictOf = () => 'forward';
    feed.push(frame(1, 120));
    await settle();
    expect(store.error).not.toBe('');
    const before = source.reads.length;
    feed.fallbacks[0]!();
    await settle();
    expect(source.reads.length).toBe(before);
  });

  test('dispose stops every read', async () => {
    const { store, source, feed } = await open();
    store.dispose();
    feed.push(frame(1, 120));
    await settle();
    expect(source.reads).toEqual(['newest']);
  });
});

describe('older reads after the oldest events went past the bound', () => {
  test('a policy that names the place moves it to just before the first kept event, so the events that went can be read back', async () => {
    const source = new Script();
    source.maxEvents = 2;
    source.forwards = [page([ev(120, 'reply')], { next: cursorAt(120), end: true })];
    const feed = new FakeFeed();
    const store = probe(source, { api: new FakeApi(), feed, jitterMs: () => 0 }, (_kept, dropped) => dropped[dropped.length - 1]!.pos.offset);
    store.start();
    await settle();
    feed.push(frame(1, 120));
    await settle();
    expect(store.events.map((e) => e.pos.offset)).toEqual([20, 120]);
    await store.loadOlder();
    expect(source.reads).toContain('older 10');
  });

  test('a sub-agent chat reads back from the cursor at the end of the last event that went', async () => {
    const reads: string[] = [];
    const source: WindowSource<string> = {
      rank: () => 0, keep: isAgentLine('a1'), maxEvents: 2,
      newest: async () => ({ page: page([aev('a1', 10, 'prompt'), aev('a1', 20, 'reply')], { next: agentCursorAt('a1', 20) }), cursor: agentCursorAt('a1', 20), older: 'top' }),
      forward: async () => page([aev('a1', 30, 'reply')], { next: agentCursorAt('a1', 30), end: true }),
      older: async (place) => { reads.push(place); return { page: page([]), next: null }; },
      verdict: () => 'forward',
    };
    const api = new FakeApi();
    api.stateAnswer = state(100);
    const feed = new FakeFeed();
    const parent = { stepProgress: () => null, stepsLive: true, session: 'ses_1', events: [] } as never;
    const store = new AgentChatStore('ses_1', { api, feed, jitterMs: () => 0 }, { agentId: 'a1', thread: 'agent:a1', stepId: 's1', parent } as never, source);
    store.start();
    await settle();
    feed.push(frame(1, 120));
    await settle();
    expect(store.events.map((e) => e.pos.offset)).toEqual([20, 30]);
    await store.loadOlder();
    expect(reads).toEqual([agentCursorAt('a1', 10)]);
    store.dispose();
  });
});

describe('both chats run on it', () => {
  test('a hidden chat reads nothing until a viewer shows it, and then both load their window (the shared store, not a copy each)', async () => {
    const api = new FakeApi();
    api.stateAnswer = state(100);
    api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 5, 'prompt')], agentCursorAt('a1', 5)));
    const deps = { api, feed: new FakeFeed(), jitterMs: () => 0 };
    const main = new ChatStore('ses_1', deps);
    const agent = new AgentChatStore('ses_1', deps, { agentId: 'a1', thread: 'agent:a1', stepId: 's1', parent: main } as never);
    const viewers = [main, agent].map((chat) => chat.addViewer());
    main.start();
    agent.start();
    await settle();
    expect([main.phase, agent.phase]).toEqual(['loading', 'loading']);
    expect(api.of('state')).toHaveLength(0);
    viewers.forEach((viewer) => viewer.setVisible(true));
    await settle();
    expect([main.phase, agent.phase]).toEqual(['ready', 'ready']);
    expect(agent.events.map((e) => e.kind)).toEqual(['prompt']);
    main.dispose();
    agent.dispose();
  });
});

import { beforeEach, describe, expect, test } from 'vitest';
import { ApiError } from '../sdk';
import { buildConversation } from './model';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { ChatStore } from './store.svelte';
import { MAX_EVENTS } from './events';
import { CONV, FakeApi, FakeFeed, UUID, cursorAt, ev, frame, page, row, state } from './fixtures/chat';
import type { TimelineEvent } from './types';

beforeEach(() => {
  drafts.clear();
  sends.reset();
});

const settle = async (): Promise<void> => {
  for (let i = 0; i < 30; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 5));
};
const gate = (): { p: Promise<void>; open: () => void } => {
  let open = (): void => {};
  const p = new Promise<void>((resolve) => { open = resolve; });
  return { p, open };
};
const inConv = (conv: string, offset: number, kind: Parameters<typeof ev>[1], extra: Partial<TimelineEvent> = {}): TimelineEvent => {
  const e = ev(offset, kind, {}, extra);
  return { ...e, id: `${conv}:main:${offset}:0:s`, pos: { ...e.pos, conv } };
};
const stateOf = (conv: string, offset: number) => state(offset, { conv, pos: { main: [offset, 'x'], cursor: `${conv}:main:${offset}:x` }, files: { main: [offset, 'x'] } });

async function opened(setup: (api: FakeApi) => void = () => {}) {
  const api = new FakeApi();
  const feed = new FakeFeed();
  api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), next_before: 10 });
  setup(api);
  const store = new ChatStore('ses_1', { api, feed, jitterMs: () => 0 });
  store.start();
  await settle();
  return { store, api, feed };
}

describe('a conversation change', () => {
  test('a frame naming another conversation reloads it, whatever the offsets are (a smaller offset was ignored before)', async () => {
    const { store, api, feed } = await opened((a) => { a.newest = page([ev(5_000_000, 'reply')], { next: cursorAt(5_000_000) }); });
    api.newest = page([inConv('conv-2', 900, 'prompt')], { conv: 'conv-2', next: 'conv-2:main:900:x' });
    api.stateAnswer = stateOf('conv-2', 900);
    feed.push(frame(1, 900, { conv: 'conv-2' }));
    await settle();
    expect(store.events.map((e) => e.pos.conv)).toEqual(['conv-2']);
  });

  test('a larger offset does not read the old conversation forward either', async () => {
    const { api, feed } = await opened();
    feed.push(frame(1, 900_000_000, { conv: 'conv-2' }));
    await settle();
    expect(api.of('events after conv-1')).toHaveLength(0);
  });

  test('a state read that names another conversation reloads it (the reconnect path)', async () => {
    const { store, api } = await opened();
    api.newest = page([inConv('conv-2', 40, 'reply')], { conv: 'conv-2', next: 'conv-2:main:40:x' });
    api.stateAnswer = stateOf('conv-2', 40);
    store.catchUp();
    await settle();
    expect(store.events.map((e) => e.pos.conv)).toEqual(['conv-2']);
  });

  test('a frame that lands while the first read is open and names a new conversation is not lost', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    const g = gate();
    api.gates = [g.p];
    const store = new ChatStore('ses_1', { api, feed, jitterMs: () => 0 });
    store.start();
    await settle();
    api.stateAnswer = state(100);
    g.open();
    await settle();
    api.newest = page([inConv('conv-2', 30, 'prompt')], { conv: 'conv-2', next: 'conv-2:main:30:x' });
    api.stateAnswer = stateOf('conv-2', 30);
    const slow = gate();
    api.gates = [slow.p];
    store.catchUp();
    feed.push(frame(1, 30, { conv: 'conv-2' }));
    slow.open();
    await settle();
    expect(store.events.every((e) => e.pos.conv === 'conv-2')).toBe(true);
  });

  test('scrolling up past the new conversation reads the earlier one, in order, under a divider', async () => {
    const { store, api, feed } = await opened((a) => { a.newest = page([ev(10, 'prompt')], { next: cursorAt(100) }); a.previous = []; });
    api.newest = page([inConv('conv-2', 30, 'prompt', { turn: 30 })], { conv: 'conv-2', next: 'conv-2:main:30:x' });
    api.stateAnswer = stateOf('conv-2', 30);
    feed.push(frame(1, 30, { conv: 'conv-2' }));
    await settle();
    expect(store.hasOlder).toBe(true);
    api.earlier['conv-1'] = [page([ev(10, 'prompt')], { next_before: null })];
    expect(await store.loadOlder()).toBe(true);
    expect(api.of('events conv conv-1')).toHaveLength(1);
    expect(store.events.map((e) => e.pos.conv)).toEqual(['conv-1', 'conv-2']);
    const items = buildConversation(store.events, [], 'talk', { order: store.convOrder }).items;
    expect(items.map((i) => (i.kind === 'divider' ? i.what : i.kind))).toEqual(['message', 'conversation', 'message']);
    expect(store.hasOlder).toBe(false);
  });

  test('a store opened after the clear finds the earlier conversation from the server list', async () => {
    const { store, api } = await opened((a) => {
      a.newest = page([inConv(CONV, 10, 'prompt')], { next: cursorAt(100), next_before: null });
      a.previous = [{ conversation_id: 'conv-0', ended_reason: 'clear', transcript_on_disk: true }, { conversation_id: 'gone', ended_reason: 'clear', transcript_on_disk: false }];
      a.earlier['conv-0'] = [page([inConv('conv-0', 5, 'reply')], { conv: 'conv-0', next_before: null })];
    });
    expect(store.hasOlder).toBe(true);
    await store.loadOlder();
    expect(store.events.map((e) => e.pos.conv)).toEqual(['conv-0', CONV]);
    expect(api.of('events conv')).toEqual(['events conv conv-0']);
  });
});

describe('earlier conversations found while a reload runs', () => {
  test('a reload that lands while the server list is in flight does not lose the earlier conversation for good', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    const slow = gate();
    let first = true;
    api.newest = page([inConv(CONV, 10, 'prompt')], { next: cursorAt(100), next_before: null });
    api.previous = [{ conversation_id: 'conv-0', ended_reason: 'clear', transcript_on_disk: true }];
    api.earlier['conv-0'] = [page([inConv('conv-0', 5, 'reply')], { conv: 'conv-0', next_before: null })];
    const real = api.conversations.bind(api);
    api.conversations = async () => { if (first) { first = false; await slow.p; } return real(); };
    const store = new ChatStore('ses_1', { api, feed, jitterMs: () => 0 });
    store.start();
    await settle();
    void store.load();
    await settle();
    slow.open();
    await settle();
    expect(store.hasOlder).toBe(true);
  });
});

describe('rows across a conversation change', () => {
  const evc = (conv: string, o: number) => inConv(conv, o, 'prompt');
  test('a row bound in the previous conversation does not draw in the new one', () => {
    const rows = [row('old', 'answered', { bound_event: 'conv-1:main:9000000:0:abcdefgh' })];
    const items = buildConversation([evc('conv-2', 10)], rows, 'talk', { order: ['conv-1', 'conv-2'] }).items;
    expect(items.filter((i) => i.kind === 'message' && i.row)).toHaveLength(0);
  });

  test('a message bound in the NEW conversation still shows while the window is the old one', () => {
    const rows = [row('new', 'delivered', { bound_event: 'conv-2:main:900:0:abcdefgh' })];
    const items = buildConversation([evc('conv-1', 5_000_000)], rows, 'talk', { order: ['conv-1', 'conv-2'] }).items;
    expect(items.filter((i) => i.kind === 'message' && i.row)).toHaveLength(1);
  });

  test('inside one conversation a row bound before the window waits and one past it draws', () => {
    const events = [ev(100, 'prompt'), ev(200, 'reply')];
    const rows = [row('before', 'answered', { bound_event: `${CONV}:main:50:0:abcdefgh` }), row('after', 'delivered', { bound_event: `${CONV}:main:300:0:abcdefgh` })];
    const shown = buildConversation(events, rows, 'talk').items.filter((i) => i.kind === 'message' && i.row);
    expect(shown.map((i) => i.kind === 'message' && i.row?.id)).toEqual(['after']);
  });

  test('an old uncertain message stays where it was sent, not below everything newer', () => {
    const items = buildConversation([ev(10, 'prompt'), ev(5000, 'reply')], [row('r', 'uncertain', { created_at: 1_700_000_020 })], 'talk').items;
    expect(items.at(-1)).toMatchObject({ kind: 'message', side: 'claude' });
    expect(items.some((i) => i.kind === 'message' && i.row?.id === 'r')).toBe(true);
  });
});

describe('lines', () => {
  const agentEnd = { agent_id: 'a1', tool_use_id: 't1', status: 'completed' };
  test('one agent end draws one line, the newest, with the type its start named; a parked note draws none', () => {
    const items = buildConversation([
      ev(1, 'subagent_start', { tool_use_id: 't1', type: 'builder' }), ev(2, 'subagent_end', { ...agentEnd, status: 'first' }),
      ev(3, 'subagent_end', { ...agentEnd, parked: true }), ev(4, 'subagent_end', agentEnd)], [], 'work').items;
    expect(items.map((i) => (i.kind === 'agent' ? `${i.phase} ${i.agentType} ${i.status}` : i.kind))).toEqual(['start builder null', 'end builder completed']);
  });

  test('the clear divider reads the name the server sends, with its slash', () => {
    expect(buildConversation([ev(1, 'command', { name: '/clear', part: 'invocation' })], [], 'work').items).toHaveLength(1);
  });
});

describe('reads', () => {
  test('a frame that lands while a reset reload is in flight is read after it', async () => {
    const { store, api, feed } = await opened((a) => { a.forward = [page([], { reset: 'truncated' as never })]; });
    const g = gate();
    api.gates = [Promise.resolve(), Promise.resolve(), g.p];
    feed.push(frame(1, 120));
    await settle();
    feed.push(frame(2, 150));
    await settle();
    api.forward = [page([ev(150, 'reply')], { next: cursorAt(150) })];
    g.open();
    await settle();
    expect(store.events.some((e) => e.pos.offset === 150)).toBe(true);
  });

  test('a long chat reads no more text when a tool call arrives (a bubble asks for its own text)', async () => {
    const many = Array.from({ length: 600 }, (_, i) => ev(10 + i, 'reply'));
    const { api, feed } = await opened((a) => { a.newest = page(many, { next: cursorAt(1000) }); });
    for (let k = 1; k <= 3; k += 1) {
      api.forward = [page([ev(1000 + k, 'tool_call')], { next: cursorAt(1000 + k) })];
      feed.push(frame(k, 1000 + k));
      await settle();
    }
    expect(api.of('body ')).toHaveLength(0);
  });

  test('switching the feature on recovers a chat that was blocked', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    const real = api.state.bind(api);
    api.state = async () => { throw new ApiError('off', 409, 'timeline_off'); };
    const store = new ChatStore('ses_1', { api, feed });
    store.start();
    await settle();
    expect(store.phase).toBe('blocked');
    api.state = real;
    feed.moved(['cplugs']);
    await settle();
    expect(store.phase).toBe('ready');
  });

  test('a new session with no transcript is an empty chat that still sends, and finds its conversation later', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    const real = api.state.bind(api);
    api.state = async () => { throw new ApiError('no transcript yet', 404, 'not_found'); };
    api.rowsAnswer = [row('r1', 'queued')];
    api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100) });
    const store = new ChatStore('ses_1', { api, feed, jitterMs: () => 0 });
    store.start();
    await settle();
    expect([store.phase, store.events.length, store.rows.length]).toEqual(['ready', 0, 1]);
    api.state = real;
    store.noteListingConversation(null);
    store.noteListingConversation('conv-1');
    await settle();
    expect(store.events.length).toBe(2);
  });

  test('a transcript that cannot be read yet is the same empty chat', async () => {
    const api = new FakeApi();
    api.state = async () => { throw new ApiError('no transcript yet', 409, 'transcript_unavailable'); };
    const store = new ChatStore('ses_1', { api, feed: new FakeFeed() });
    store.start();
    await settle();
    expect(store.phase).toBe('ready');
  });

  test('a rows read begun before a send does not drop the new message', async () => {
    const { store, api } = await opened();
    const g = gate();
    api.gates = [g.p];
    const reading = store.refreshRows();
    await store.send('hello');
    expect(store.rows).toHaveLength(1);
    g.open();
    await reading;
    expect(store.rows).toHaveLength(1);
  });
});

describe('history past the memory bound', () => {
  test('reading older with a full window lets the newest end go and go-to-latest reads it again', async () => {
    const full = Array.from({ length: MAX_EVENTS }, (_, i) => ev(10_000 + i, 'tool_call', {}, { turn: 10_000 }));
    const { store, api } = await opened((a) => { a.newest = page(full, { next: cursorAt(20_000), next_before: 10_000 }); });
    api.older = [page([ev(5, 'prompt', {}, { turn: 5 }), ev(6, 'reply', {}, { turn: 5 })], { next_before: 5 })];
    expect(await store.loadOlder()).toBe(true);
    expect(store.events.length).toBe(MAX_EVENTS);
    expect(store.events[0]?.pos.offset).toBe(5);
    expect(store.capped).toBe(true);
    expect(store.hasOlder).toBe(true);
    await store.load();
    expect(store.capped).toBe(false);
    expect(store.events[0]?.pos.offset).toBe(10_000);
  });

  test('a live frame while the window is not at the end reads nothing, and a send reads the latest first', async () => {
    const full = Array.from({ length: MAX_EVENTS }, (_, i) => ev(10_000 + i, 'tool_call', {}, { turn: 10_000 }));
    const { store, api, feed } = await opened((a) => { a.newest = page(full, { next: cursorAt(20_000), next_before: 10_000 }); });
    api.older = [page([ev(5, 'prompt', {}, { turn: 5 })], { next_before: 5 })];
    await store.loadOlder();
    api.calls.length = 0;
    feed.push(frame(1, 30_000));
    await settle();
    expect(api.of('events after')).toHaveLength(0);
    await store.send('hi');
    await settle();
    expect(api.of('events newest')).toHaveLength(1);
  });

  test('history still being indexed with one long open turn can be checked again', async () => {
    const { store, api } = await opened((a) => {
      a.newest = page([{ ...ev(10, 'tool_call'), turn: null }], { next: cursorAt(100), indexing: { pct: 40 } });
    });
    await store.loadOlder();
    expect(api.of('events').length).toBeGreaterThan(1);
  });
});

describe('what the session is doing', () => {
  test('comes from the session listing, never from transcript lines', async () => {
    let status: string | null = 'idle';
    const api = new FakeApi();
    api.newest = page([ev(10, 'prompt'), ev(20, 'tool_call')], { next: cursorAt(100) });
    api.stateAnswer = state(100, { live: null });
    const store = new ChatStore('ses_1', { api, feed: new FakeFeed(), row: () => ({ activity_status: status }) });
    store.start();
    await settle();
    expect(store.live).toBe('idle');
    status = 'question';
    expect(store.live).toBe('waiting');
    status = 'working_subagent';
    expect(store.live).toBe('working');
    status = 'dead';
    expect(store.live).toBe('ended');
  });

  test('a session the listing has no row for reads asleep from the state, and unknown otherwise', async () => {
    const { store } = await opened((a) => { a.stateAnswer = state(100, { live: null }); });
    expect(store.live).toBe('asleep');
    const awake = await opened();
    expect(awake.store.live).toBe('unknown');
  });
});

test('the uuid of the fixtures is stable', () => {
  expect(UUID).toBe('uuid-1');
});

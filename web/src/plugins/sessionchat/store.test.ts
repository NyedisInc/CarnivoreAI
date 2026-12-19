/** @vitest-environment jsdom */
import { beforeEach, describe, expect, test } from 'vitest';
import { ApiError } from '../sdk';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { ChatStore } from './store.svelte';
import { acquireChat, releaseChat, setChatDeps } from './registry.svelte';
import { CONV, FakeApi, FakeFeed, UUID, cursorAt, ev, frame, page, row, state } from './fixtures/chat';

beforeEach(() => {
  drafts.clear();
  sends.reset();
});

async function open(setup: (api: FakeApi) => void = () => {}): Promise<{ store: ChatStore; api: FakeApi; feed: FakeFeed }> {
  const api = new FakeApi();
  const feed = new FakeFeed();
  api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), next_before: 10 });
  setup(api);
  const store = new ChatStore('ses_1', { api, feed });
  store.start();
  await settle();
  return { store, api, feed };
}

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
};

describe('first read', () => {
  test('reads the state, the newest page and the rows once, and is ready', async () => {
    const { store, api } = await open();
    expect(store.phase).toBe('ready');
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20]);
    expect(api.of('state')).toHaveLength(1);
    expect(api.of('events newest')).toHaveLength(1);
    expect(store.hasOlder).toBe(true);
  });

  test('a session that is not running reads as asleep', async () => {
    const { store } = await open((api) => { api.stateAnswer = state(100, { live: null }); });
    expect(store.asleep).toBe(true);
  });

  test('a session whose listing row leaves (its program died) reads the state again and shows asleep, instead of saying nothing', async () => {
    const { store, api } = await open();
    store.noteListingConversation(CONV);
    expect(store.asleep).toBe(false);
    api.stateAnswer = state(100, { live: null });
    api.goneKey = 'ses_1';
    store.noteListingConversation(undefined);
    await settle();
    expect(api.of('state').length).toBe(3);
    expect(api.of('rows')).toContain(`rows ${UUID}`);
    expect(store.error).toBeFalsy();
    expect(store.asleep).toBe(true);
  });

  test('reads the text of a message only when a bubble near the screen asks for it, and only while shown', async () => {
    const { store, api } = await open();
    expect(api.of('body ')).toEqual([]);
    store.wantBody(ev(20, 'reply').id);
    await settle();
    expect(api.of('body ')).toEqual([`body ${ev(20, 'reply').id}`]);
    const viewer = store.addViewer();
    viewer.setVisible(false);
    store.wantBody(ev(10, 'prompt').id);
    await settle();
    expect(api.of('body ')).toHaveLength(1);
  });
});

describe('live frames', () => {
  test('a frame that moved the main file reads forward once from the cursor and appends', async () => {
    const { store, api, feed } = await open((a) => { a.forward = [page([ev(120, 'reply')], { next: cursorAt(120) })]; });
    feed.push(frame(1, 120));
    await settle();
    expect(api.of('events after')).toEqual([`events after ${cursorAt(100)}`]);
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20, 120]);
  });

  test('a duplicated frame reads nothing the second time', async () => {
    const { api, feed } = await open((a) => { a.forward = [page([ev(120, 'reply')], { next: cursorAt(120) })]; });
    feed.push(frame(1, 120));
    await settle();
    feed.push(frame(1, 120));
    await settle();
    expect(api.of('events after')).toHaveLength(1);
  });

  test('out of order frames: the older one is dropped and does not look like a gap afterwards', async () => {
    const { api, feed } = await open((a) => { a.forward = [page([ev(130, 'reply')], { next: cursorAt(130) })]; });
    feed.push(frame(2, 130));
    await settle();
    const healed = api.of('state ').length;
    feed.push(frame(1, 110));
    await settle();
    feed.push(frame(3, 140));
    await settle();
    expect(api.of('state ').length).toBe(healed);
    expect(api.of('events after').length).toBeLessThanOrEqual(2);
  });

  test('a gap in seq heals once from the state, then reads forward past the cursor', async () => {
    const { store, api, feed } = await open((a) => { a.forward = [page([ev(150, 'reply')], { next: cursorAt(150) })]; });
    api.stateAnswer = state(150, { seq: 3 });
    feed.push(frame(3, 150));
    await settle();
    expect(api.of('state ')).toHaveLength(2);
    expect(store.events.at(-1)?.pos.offset).toBe(150);
  });

  test('a new epoch heals even when seq looks like a continuation', async () => {
    const { api, feed } = await open();
    api.stateAnswer = state(100, { epoch: 'e2', seq: 1 });
    feed.push(frame(1, 100, { epoch: 'e2' }));
    await settle();
    expect(api.of('state ')).toHaveLength(2);
  });

  test('after a server restart the new epoch starts at seq 1: the heal answer must not keep the old epoch\'s higher seq, or frames 2 and 3 are dropped', async () => {
    const { store, api, feed } = await open((a) => {
      a.stateAnswer = state(100, { seq: 5 });
      a.forward = [page([ev(150, 'reply')], { next: cursorAt(150) })];
    });
    api.stateAnswer = state(100, { epoch: 'e2', seq: 1 });
    store.catchUp();
    await settle();
    feed.push(frame(2, 150, { epoch: 'e2' }));
    await settle();
    expect(store.events.at(-1)?.pos.offset).toBe(150);
  });

  test('a frame that heals reads forward to its own offset even when the state answer it heals from was taken before that frame', async () => {
    const { store, api, feed } = await open((a) => { a.forward = [page([ev(150, 'reply')], { next: cursorAt(150) })]; });
    api.stateAnswer = state(100, { epoch: 'e2', seq: 1 });
    feed.push(frame(2, 150, { epoch: 'e2' }));
    await settle();
    expect(store.events.at(-1)?.pos.offset).toBe(150);
  });

  test('a state answer of the OLD epoch that lands after a new-epoch frame cannot hide later frames', async () => {
    const { store, api, feed } = await open((a) => {
      a.forward = [page([ev(150, 'reply')], { next: cursorAt(150) }), page([ev(160, 'reply')], { next: cursorAt(160) })];
    });
    let release: () => void = () => {};
    api.gates.push(new Promise<void>((resolve) => { release = resolve; }));
    api.stateAnswer = state(150, { epoch: 'e2', seq: 1 });
    store.catchUp();
    await settle();
    feed.push(frame(1, 150, { epoch: 'e2' }));
    await settle();
    api.stateAnswer = state(100, { epoch: 'e1', seq: 9 });
    release();
    await settle();
    feed.push(frame(2, 160, { epoch: 'e2' }));
    await settle();
    expect(store.events.at(-1)?.pos.offset).toBe(160);
  });

  test('a frame at or behind the cursor reads nothing', async () => {
    const { api, feed } = await open();
    feed.push(frame(1, 100));
    await settle();
    expect(api.of('events after')).toHaveLength(0);
  });

  test('a frame of another session is ignored', async () => {
    const { api, feed } = await open();
    feed.push(frame(1, 500, { session_uuid: 'someone-else' }));
    await settle();
    expect(api.of('events after')).toHaveLength(0);
  });

  test('a reset of the main file reads everything again', async () => {
    const { api, feed } = await open();
    feed.push(frame(1, 100, { reset: ['main'] }));
    await settle();
    expect(api.of('events newest')).toHaveLength(2);
  });

  test('a repeated event in a later page is held once', async () => {
    const { store, feed } = await open((a) => { a.forward = [page([ev(20, 'reply'), ev(120, 'reply')], { next: cursorAt(120) })]; });
    feed.push(frame(1, 120));
    await settle();
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20, 120]);
  });

  test('a new prompt re-reads the rows so its sent message pairs', async () => {
    const { api, feed } = await open((a) => { a.forward = [page([ev(120, 'prompt')], { next: cursorAt(120) })]; });
    feed.push(frame(1, 120));
    await settle();
    expect(api.of('rows').length).toBe(2);
  });
});

describe('hidden', () => {
  test('a hidden store reads nothing and catches up once when shown', async () => {
    const { store, api, feed } = await open((a) => { a.forward = [page([ev(120, 'reply')], { next: cursorAt(120) })]; });
    const viewer = store.addViewer();
    viewer.setVisible(false);
    api.calls.length = 0;
    feed.push(frame(1, 120));
    feed.moved([`cplug.sessionchat.rows:${UUID}`]);
    await settle();
    expect(api.calls).toEqual([]);
    api.stateAnswer = state(120, { seq: 1 });
    viewer.setVisible(true);
    await settle();
    expect(api.of('events after')).toHaveLength(1);
    expect(store.events.at(-1)?.pos.offset).toBe(120);
  });
});

describe('older pages', () => {
  test('are put before the window in file order and never duplicate a held line', async () => {
    const { store, api } = await open((a) => { a.older = [page([ev(2, 'prompt'), ev(5, 'reply'), ev(10, 'prompt')], { next_before: null })]; });
    const grew = await store.loadOlder();
    expect(grew).toBe(true);
    expect(api.of('events before')).toEqual(['events before 10']);
    expect(store.events.map((e) => e.pos.offset)).toEqual([2, 5, 10, 20]);
    expect(store.hasOlder).toBe(false);
  });

  test('while history is still indexing, an empty answer keeps the percent and offers another look', async () => {
    const { store } = await open((a) => {
      a.newest = page([ev(10, 'prompt')], { next: cursorAt(100), next_before: null, indexing: { pct: 62 } });
      a.older = [page([], { indexing: { pct: 70 } })];
    });
    expect(store.indexingPct).toBe(62);
    await store.loadOlder();
    expect(store.indexingPct).toBe(70);
  });
});

describe('the bound on memory', () => {
  test('past the cap the oldest lines go, and older can read them again', async () => {
    const many = Array.from({ length: 3005 }, (_, i) => ev(1000 + i, 'reply'));
    const { store, feed } = await open((a) => {
      a.newest = page([ev(10, 'prompt')], { next: cursorAt(100) });
      a.forward = [page(many, { next: cursorAt(5000) })];
    });
    feed.push(frame(1, 5000));
    await settle();
    expect(store.events.length).toBe(3000);
    expect(store.hasOlder).toBe(true);
  });
});

describe('a session switch', () => {
  test('an answer still in flight for the old session never reaches the new one', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    setChatDeps({ api, feed });
    let release: () => void = () => {};
    api.gates = [new Promise<void>((resolve) => { release = resolve; })];
    api.newest = page([ev(10, 'prompt')], { next: cursorAt(100) });
    const first = acquireChat('ses_old');
    releaseChat('ses_old');
    release();
    await settle();
    expect(first.events).toEqual([]);
    expect(first.phase).toBe('loading');
    const second = acquireChat('ses_new');
    await settle();
    expect(second.events.map((e) => e.pos.offset)).toEqual([10]);
    expect(second).not.toBe(first);
    releaseChat('ses_new');
    setChatDeps(null);
  });

  test('two views of one session share one store, and the last release stops it', async () => {
    const api = new FakeApi();
    setChatDeps({ api, feed: new FakeFeed() });
    const a = acquireChat('ses_x');
    const b = acquireChat('ses_x');
    expect(a).toBe(b);
    releaseChat('ses_x');
    releaseChat('ses_x');
    const again = acquireChat('ses_x');
    expect(again).not.toBe(a);
    releaseChat('ses_x');
    setChatDeps(null);
  });
});

describe('sending', () => {
  test('a sent message joins the rows at once', async () => {
    const { store } = await open();
    expect(await store.send('hello')).toEqual({ ok: true });
    expect(store.rows.map((r) => r.id)).toEqual(['sent']);
  });

  test('the first message of a session with no transcript yet leads the chat to its conversation when the first frame arrives', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    api.noTranscript = true;
    const store = new ChatStore('ses_1', { api, feed });
    store.start();
    await settle();
    expect(store.phase).toBe('ready');
    expect(store.events).toEqual([]);
    expect(await store.send('hello')).toEqual({ ok: true });
    api.noTranscript = false;
    api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), next_before: 10 });
    feed.push(frame(1, 20));
    await settle();
    expect(store.events.map((e) => e.pos.offset)).toEqual([10, 20]);
  });

  test('a refusal comes back as its sentence', async () => {
    const { store, api } = await open();
    api.sendError = new ApiError('use the terminal for commands.', 422, 'command_not_supported');
    expect(await store.send('x')).toEqual({ ok: false, message: 'use the terminal for commands.' });
  });

  test('a rows topic of this session re-reads the rows; another session\'s does not', async () => {
    const { api, feed } = await open();
    const before = api.of('rows').length;
    feed.moved(['cplug.sessionchat.rows:other']);
    await settle();
    expect(api.of('rows').length).toBe(before);
    feed.moved([`cplug.sessionchat.rows:${UUID}`]);
    await settle();
    expect(api.of('rows').length).toBe(before + 1);
  });

  test('a row action that is refused keeps its sentence on that row', async () => {
    const { store, api } = await open();
    api.action = async () => { throw new Error('send it from the terminal, or send the message again.'); };
    await store.act('r1', 'send-it');
    expect(store.rowErrors['r1']).toBe('send it from the terminal, or send the message again.');
  });

  test('a dropped message goes back in the message box on its own line below what was typed, once, and a refused drop puts nothing back', async () => {
    const { store, api } = await open();
    api.action = async () => row('r1', 'superseded', { body: 'the dropped words', reason: 'dropped_by_you' });
    drafts.set('ses_1', 'typed meanwhile');
    await store.act('r1', 'drop');
    expect(drafts.get('ses_1')).toBe('typed meanwhile\nthe dropped words');
    await store.act('r1', 'drop');
    expect(drafts.get('ses_1')).toBe('typed meanwhile\nthe dropped words');
    api.action = async () => { throw new Error('that message is being sent right now, so it cannot be dropped.'); };
    drafts.set('ses_1', '');
    await store.act('r2', 'drop');
    expect(drafts.get('ses_1')).toBe('');
    expect(store.rowErrors['r2']).toBe('that message is being sent right now, so it cannot be dropped.');
  });

  test('M7: dropped text that the box merely contains as part of a word is still put back', async () => {
    const { store, api } = await open();
    api.action = async () => row('r3', 'superseded', { body: 'yes', reason: 'dropped_by_you' });
    drafts.set('ses_1', 'yesterday i saw');
    await store.act('r3', 'drop');
    expect(drafts.get('ses_1')).toBe('yesterday i saw\nyes');
  });

  test('M7: a chat closed while the drop was out still gets the text back for when it opens again', async () => {
    const { store, api } = await open();
    let answer: (value: unknown) => void = () => {};
    api.action = () => new Promise((resolve) => { answer = resolve; }) as never;
    drafts.set('ses_1', '');
    const pending = store.act('r4', 'drop');
    store.dispose();
    answer(row('r4', 'superseded', { body: 'kept for later', reason: 'dropped_by_you' }));
    await pending;
    expect(drafts.get('ses_1')).toBe('kept for later');
  });

  test('N7: a drop answered after a sign-out writes nothing into the browser again', async () => {
    const { store, api } = await open();
    let answer: (value: unknown) => void = () => {};
    api.action = () => new Promise((resolve) => { answer = resolve; }) as never;
    const pending = store.act('r5', 'drop');
    globalThis.dispatchEvent(new Event('logged-out'));
    answer(row('r5', 'superseded', { body: 'secret words', reason: 'dropped_by_you' }));
    await pending;
    expect(drafts.get('ses_1')).toBe('');
    expect(Object.keys(localStorage).filter((key) => localStorage.getItem(key)?.includes('secret words'))).toEqual([]);
  });
});

describe('failures', () => {
  test('a first read that fails is an error with its sentence, and retry reads again', async () => {
    const api = new FakeApi();
    api.state = async () => { throw new Error('the server is not reachable.'); };
    const store = new ChatStore('ses_1', { api, feed: new FakeFeed() });
    store.start();
    await settle();
    expect(store.phase).toBe('error');
    expect(store.error).toBe('the server is not reachable.');
    api.state = async () => state(100);
    await store.load();
    expect(store.phase).toBe('ready');
  });

  test('the conversation keeps its place when a later read fails', async () => {
    const { store, api, feed } = await open();
    api.events = async () => { throw new Error('gone'); };
    feed.push(frame(1, 500));
    await settle();
    expect(store.phase).toBe('ready');
    expect(store.error).toBe('gone');
    expect(store.events.length).toBe(2);
  });
});

test('the conversation id of the fixtures is stable', () => {
  expect(CONV).toBe('conv-1');
});

/** @vitest-environment jsdom */
import { afterEach, expect, test } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import Conversation from './Conversation.svelte';
import { MAX_EVENTS } from './events';
import { ChatStore } from './store.svelte';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { FakeApi, FakeFeed, cursorAt, ev, page } from './fixtures/chat';

const settle = async (): Promise<void> => {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 5));
  flushSync();
};

async function cappedStore(more: number) {
  const api = new FakeApi();
  const full = Array.from({ length: MAX_EVENTS }, (_, i) => ev(10_000 + i, 'tool_call', {}, { turn: 10_000 }));
  api.newest = page(full, { next: cursorAt(20_000), next_before: 10_000 });
  api.older = Array.from({ length: more + 1 }, (_, i) => page([ev(500 - i * 10, 'prompt', {}, { turn: 500 - i * 10 })], { next_before: i < more ? 500 - i * 10 : null }));
  const store = new ChatStore('ses_1', { api, feed: new FakeFeed(), jitterMs: () => 0 });
  store.start();
  await settle();
  await store.loadOlder();
  return { store, api };
}

function draw(store: ChatStore) {
  const seen = { latest: true };
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(Conversation, { target, props: { store, level: 'work', get atLatest() { return seen.latest; }, set atLatest(next: boolean) { seen.latest = next; } } });
  flushSync();
  return { target, seen, app };
}

afterEach(() => {
  document.body.innerHTML = '';
  drafts.clear();
  sends.reset();
});

test('while the newest end is let go the older control stays, and no "capped" dead end is drawn', async () => {
  const { store } = await cappedStore(3);
  expect(store.capped).toBe(true);
  const { target, app } = draw(store);
  await settle();
  expect(target.querySelector('[data-sc-hint="capped"]')).toBeNull();
  expect(target.querySelector('[data-sc-hint="older"] button')).not.toBeNull();
  unmount(app, { outro: false });
});

test('scrolling to the top while capped reads the next older page', async () => {
  const { store, api } = await cappedStore(3);
  const { target, app } = draw(store);
  await settle();
  const before = api.of('events before').length;
  const log = target.querySelector('[data-sc-log]')!;
  log.dispatchEvent(new Event('scroll'));
  log.dispatchEvent(new Event('scroll'));
  await settle();
  expect(api.of('events before').length).toBe(before + 1);
  unmount(app, { outro: false });
});

test('the way back goes all the way: with nothing older left the control goes, and the first message was reached', async () => {
  const { store } = await cappedStore(1);
  expect(await store.loadOlder()).toBe(true);
  expect(store.hasOlder).toBe(false);
  const { target, app } = draw(store);
  await settle();
  expect(target.querySelector('[data-sc-hint]')).toBeNull();
  unmount(app, { outro: false });
});

test('while the newest end is let go "latest" shows even though the view sits at its own bottom', async () => {
  const { store } = await cappedStore(3);
  const { target, seen, app } = draw(store);
  await settle();
  target.querySelector('[data-sc-log]')!.dispatchEvent(new Event('scroll'));
  flushSync();
  expect(seen.latest).toBe(false);
  unmount(app, { outro: false });
});

test('reading the newest page again clears the let-go state and puts the view back at the newest line', async () => {
  const { store } = await cappedStore(3);
  const { seen, app } = draw(store);
  await settle();
  expect(seen.latest).toBe(false);
  await store.load();
  await settle();
  expect(store.capped).toBe(false);
  expect(seen.latest).toBe(true);
  unmount(app, { outro: false });
});

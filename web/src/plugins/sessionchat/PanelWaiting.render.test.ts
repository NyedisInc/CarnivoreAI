/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const state = vi.hoisted(() => ({ rows: [] as unknown[], calls: [] as string[], fail: false }));
vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  fetchRowsQuietly: async () => {
    if (state.fail) throw new Error('503');
    return state.rows;
  },
  rowAction: async (id: string, action: string) => {
    state.calls.push(`${action} ${id}`);
    const found = (state.rows as Array<{ id: string; body: string }>).find((r) => r.id === id)!;
    state.rows = [];
    return { ...found, state: 'superseded', reason: 'dropped_by_you' };
  },
}));
vi.mock('./feed', () => ({
  isRowsTopic: () => false,
  pageFeed: () => ({ onFrame: () => () => {}, onTopics: () => () => {}, live: () => true, fallback: () => () => {} }),
}));
vi.mock('../sdk', async (original) => ({ ...(await original<typeof import('../sdk')>()), cplugRow: () => ({ enabled: true }) }));

import PanelWaiting from './PanelWaiting.svelte';
import { resetDropped } from './panel-waiting.svelte';
import { row } from './fixtures/chat';

const apps: Array<ReturnType<typeof mount>> = [];
beforeEach(() => { state.rows = []; state.calls = []; state.fail = false; resetDropped(); });
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
});

const settle = async (): Promise<void> => {
  for (let i = 0; i < 6; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
};

describe('the waiting section of a session panel', () => {
  test('draws nothing while nothing waits', async () => {
    apps.push(mount(PanelWaiting, { target: document.body, props: { sessionUuid: 'u1' } }));
    await settle();
    expect(document.querySelector('[data-sc-panel-waiting]')).toBeNull();
  });

  test('shows the text with send now and drop, and a drop keeps the text selectable with a copy key', async () => {
    state.rows = [row('r1', 'queued', { body: 'order the pizza', reason: 'waiting_for_your_ok', created_at: 1_700_000_000 })];
    apps.push(mount(PanelWaiting, { target: document.body, props: { sessionUuid: 'u1' } }));
    await settle();
    expect(document.querySelector('[data-sc-wait-text]')?.textContent).toBe('order the pizza');
    const keys = [...document.querySelectorAll('[data-sc-acts] button')];
    expect(keys.map((b) => b.textContent?.trim())).toEqual(['send now', 'drop']);
    (keys[1] as HTMLButtonElement).click();
    await settle();
    expect(state.calls).toEqual(['drop r1']);
    expect(document.querySelector('[data-sc-wait-row]')).toBeNull();
    expect(document.querySelector('[data-sc-dropped-text]')?.textContent).toBe('order the pizza');
    const buttons = [...document.querySelectorAll('[data-sc-dropped] button')].map((b) => b.textContent?.trim());
    expect(buttons).toEqual(['copy', 'done']);
    (document.querySelectorAll('[data-sc-dropped] button')[1] as HTMLButtonElement).click();
    await settle();
    expect(document.querySelector('[data-sc-panel-waiting]')).toBeNull();
  });

  test('N8: a failed first read says so in plain words with a try again key that reads again', async () => {
    state.fail = true;
    state.rows = [row('r1', 'queued', { body: 'order the pizza', reason: 'waiting_for_your_ok', created_at: 1_700_000_000 })];
    apps.push(mount(PanelWaiting, { target: document.body, props: { sessionUuid: 'u1' } }));
    await settle();
    expect(document.querySelector('[data-sc-wait-read-failed]')?.textContent).toContain('could not read the waiting messages');
    state.fail = false;
    const retry = document.querySelector('[data-sc-panel-waiting] button') as HTMLButtonElement;
    expect(retry.textContent?.trim()).toBe('try again');
    retry.click();
    await settle();
    expect(document.querySelector('[data-sc-wait-read-failed]')).toBeNull();
    expect(document.querySelector('[data-sc-wait-text]')?.textContent).toBe('order the pizza');
  });
});

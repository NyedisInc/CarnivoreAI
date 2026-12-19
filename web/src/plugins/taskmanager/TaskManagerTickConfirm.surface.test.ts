/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

vi.mock('./task-submit', async (importOriginal) => ({ ...(await importOriginal<typeof import('./task-submit')>()), approveNow: async () => true }));

import { closeTickConfirm, tickConfirm, tickItem } from './task-manager-tick-confirm.svelte';
import TaskManagerTickConfirm from './TaskManagerTickConfirm.svelte';
import { TICK_PLACE } from './tick-place';
import { setLocale } from '../../lib/i18n/index.svelte';

setLocale('en');
const mk = (id: number, state = 'open') => ({ id, list: '7', text: `task ${id} words`, title: `task ${id} title`, note: '', position: id, created_by: 'claude', state, kind: '', revision: 1,
  created_seq: id, seq: id, deleted: false, status: state, section: state, thread: [], unread: false });
let app: ReturnType<typeof mount> | null = null;
let page: HTMLElement;

async function settle(): Promise<void> {
  for (let i = 0; i < 10; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

function press(key: string): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
  (document.activeElement ?? document.body).dispatchEvent(event);
  return event;
}

beforeEach(() => {
  page = document.body.appendChild(document.createElement('div'));
  app = mount(TaskManagerTickConfirm, { target: page, context: new Map([[TICK_PLACE, 'a']]) });
});
afterEach(() => { if (app) unmount(app); app = null; closeTickConfirm(); document.body.innerHTML = ''; });

describe('a card on a page that is now hidden', () => {
  test('ends, and Tab and Escape reach the terminal (RED before: the hidden card swallowed both)', async () => {
    await tickItem(mk(1) as never, true, 'a');
    await settle();
    expect(document.querySelector('[data-task-manager-tick-confirm]')).not.toBeNull();
    page.style.display = 'none';
    const terminal = document.body.appendChild(document.createElement('textarea'));
    terminal.focus();
    expect(press('Tab').defaultPrevented).toBe(false);
    expect(press('Escape').defaultPrevented).toBe(false);
    await settle();
    expect(tickConfirm.open).toBe(false);
  });

  test('a visible card still keeps Tab and Escape', async () => {
    await tickItem(mk(1) as never, true, 'a');
    await settle();
    expect(press('Tab').defaultPrevented).toBe(true);
    expect(press('Escape').defaultPrevented).toBe(true);
  });
});

describe('a double press on the tick', () => {
  test('leaves focus in the card (RED before: the second press left it on the tick)', async () => {
    const tickKey = page.appendChild(document.createElement('input'));
    tickKey.focus();
    await tickItem(mk(1) as never, true, 'a');
    const same = tickConfirm.item as never;
    await settle();
    tickKey.focus();
    await tickItem(same, true, 'a');
    await settle();
    expect(document.querySelector('[data-task-manager-tick-confirm]')?.contains(document.activeElement)).toBe(true);
  });
});

describe('focus belongs to where the owner is typing', () => {
  test('Escape and Tab meant for a terminal beside a docked card are left alone, and the card stays (RED before: both were swallowed)', async () => {
    await tickItem(mk(1) as never, true, 'a');
    await settle();
    const terminal = document.body.appendChild(document.createElement('textarea'));
    terminal.focus();
    expect(press('Escape').defaultPrevented).toBe(false);
    expect(press('Tab').defaultPrevented).toBe(false);
    expect(tickConfirm.open).toBe(true);
  });

  test('a card ended while the owner types elsewhere does not pull focus back to the key that opened it (RED before: it did)', async () => {
    const opener = page.appendChild(document.createElement('button'));
    opener.focus();
    await tickItem(mk(1) as never, true, 'a');
    await settle();
    const terminal = document.body.appendChild(document.createElement('textarea'));
    terminal.focus();
    closeTickConfirm();
    await settle();
    expect(document.activeElement).toBe(terminal);
  });

  test('a card ended with focus inside it gives focus back to the key that opened it', async () => {
    const opener = page.appendChild(document.createElement('button'));
    opener.focus();
    await tickItem(mk(1) as never, true, 'a');
    await settle();
    closeTickConfirm();
    await settle();
    expect(document.activeElement).toBe(opener);
  });
});

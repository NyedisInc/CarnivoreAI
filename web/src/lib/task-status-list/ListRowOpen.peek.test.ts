/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const h = vi.hoisted(() => ({ door: vi.fn(async (_list: string, _id: number): Promise<string | null> => null) }));
vi.mock('../task-manager-reveal/reveal', () => ({ openTaskManagerItem: h.door }));

import ListRowOpen from './ListRowOpen.svelte';
import { STATUS_HOST } from '../../plugins/taskmanager/status-host';
import { holdPeek } from '../../plugins/taskmanager/peek/peek-active';
import type { ListRow } from './model';

const row = { id: 345, list: '12', project: 'p', status: 'open', title: 't', atMs: null, who: null, last: '', item: { id: 345, list: '12', thread: [] } } as unknown as ListRow;
const apps: Array<ReturnType<typeof mount>> = [];
afterEach(() => { for (const app of apps.splice(0)) unmount(app); document.body.innerHTML = ''; h.door.mockClear(); });

async function press(host?: { close: () => void }): Promise<string> {
  const target = document.createElement('div');
  document.body.appendChild(target);
  apps.push(mount(ListRowOpen, { target, props: { row, onClose: () => {} }, context: new Map(host ? [[STATUS_HOST, host]] : []) }));
  await tick();
  target.querySelector<HTMLButtonElement>('[data-task-manager-list-open-tm]')?.click();
  for (let i = 0; i < 6; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
  return target.querySelector('[data-task-manager-list-failed]')?.textContent ?? '';
}

describe('ListRowOpen open key', () => {
  test('it asks the pop-over door for the task and draws no failure line', async () => {
    expect(await press()).toBe('');
    expect(h.door).toHaveBeenCalledWith('12', 345);
  });

  test('a refusal from the door is one quiet line', async () => {
    h.door.mockResolvedValueOnce('nope');
    expect(await press()).toBe('nope');
  });

  test('a task shown in a widget shuts the status modal that covers it', async () => {
    const host = { close: vi.fn() };
    await press(host);
    expect(host.close).toHaveBeenCalledTimes(1);
  });

  test('a pop-over opening above the modal leaves the modal alone', async () => {
    const host = { close: vi.fn() };
    const release = holdPeek(() => {});
    await press(host);
    release();
    expect(host.close).not.toHaveBeenCalled();
  });

  test('a refusal keeps the modal open so its line is read', async () => {
    const host = { close: vi.fn() };
    h.door.mockResolvedValueOnce('nope');
    await press(host);
    expect(host.close).not.toHaveBeenCalled();
  });
});

/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const h = vi.hoisted(() => ({ inList: { value: false }, open: vi.fn(async (_component?: unknown, _props?: Record<string, unknown>) => null), focus: vi.fn(async (): Promise<{ reason: string; gone: boolean } | null> => null) }));
vi.mock('../../lib/modal', () => ({ openModal: h.open, openModalCount: () => 0 }));
vi.mock('../../lib/task-manager-reveal/task-manager-open', () => ({ focusTaskManagerItem: h.focus }));
vi.mock('../../lib/session-rail/rail-store.svelte', () => ({ railStores: { side: { items: [] }, bottom: { items: [] } } }));
vi.mock('../taskmanager/screens/OpenTask.svelte', () => ({ inList: () => h.inList.value, hiddenByView: () => false }));
vi.mock('../../lib/drawer-zone/zone-store.svelte', () => ({ drawerZone: { items: [] } }));

import DeliveryRow from './DeliveryRow.svelte';
import { registerPeek } from '../taskmanager/peek/peek';
import type { Delivery } from './deliveries';
import { cplugEnablement } from '../host/enablement.svelte';

cplugEnablement.enabled = { taskmanager: true }; // off on a new install (#3664); these cases are about a computer that has it on

const delivery: Delivery = { kind: 'task_manager', from: null, what: 'changed', itemId: 345, listKey: '12', named: 'ship the export', body: '' };
const apps: Array<ReturnType<typeof mount>> = [];

beforeEach(() => {
  registerPeek();
  h.inList.value = false;
});
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
  h.open.mockClear();
  h.focus.mockClear();
});

async function pressOpen(): Promise<string> {
  const target = document.createElement('div');
  document.body.appendChild(target);
  apps.push(mount(DeliveryRow, { target, props: { delivery, time: null, read: 'ready' } }));
  await tick();
  const key = [...target.querySelectorAll<HTMLButtonElement>('.sc-keys button')][0];
  key?.click();
  for (let i = 0; i < 10; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
  return target.querySelector('.sc-dlv-note')?.textContent ?? '';
}

describe('the chat delivery row open key', () => {
  test('a task the list does not hold (a closed one) opens the pop-over and says nothing is missing', async () => {
    const note = await pressOpen();
    expect(h.open).toHaveBeenCalledTimes(1);
    expect(h.open.mock.calls[0]?.[1]).toEqual({ list: '12', id: 345 });
    expect(note).toBe('');
    expect(h.focus).not.toHaveBeenCalled();
  });

  test('a task that is a row of the list with a widget on screen is revealed there, no pop-over', async () => {
    h.inList.value = true;
    const widget = document.createElement('div');
    widget.setAttribute('data-task-manager-all-cell', '');
    document.body.appendChild(widget);
    await pressOpen();
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    expect(h.open).not.toHaveBeenCalled();
  });

  test('a task that is a row of the list but no widget is placed anywhere opens the pop-over instead of a warning', async () => {
    h.inList.value = true;
    const note = await pressOpen();
    expect(h.open).toHaveBeenCalledTimes(1);
    expect(note).toBe('');
  });
});

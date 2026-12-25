/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';

const h = vi.hoisted(() => ({ inList: { value: false }, open: vi.fn(async (_component?: unknown, _props?: Record<string, unknown>) => null), focus: vi.fn(async (): Promise<{ reason: string; gone: boolean } | null> => null) }));

vi.mock('../task-manager-reveal/task-manager-open', () => ({ focusTaskManagerItem: h.focus }));
vi.mock('../modal', () => ({ openModal: h.open, openModalCount: () => 0 }));
vi.mock('../../plugins/taskmanager/screens/OpenTask.svelte', () => ({ inList: () => h.inList.value, hiddenByView: () => false }));
vi.mock('../session-rail/rail-store.svelte', () => ({ railStores: { side: { items: [] }, bottom: { items: [] } } }));
vi.mock('../drawer-zone/zone-store.svelte', () => ({ drawerZone: { items: [] } }));
vi.mock('../approvals/mount-approvals.svelte', () => ({ openApprovalFor: vi.fn() }));
vi.mock('../app-alerts/alert-panel.svelte', () => ({ openAppAlerts: vi.fn() }));

import { sidebarTabs } from '../dynamic-tabs/tab-store.svelte';
import { t } from '../i18n/index.svelte';
import { openAttention } from './open';

const TARGET = { source: 'huddle', list: '12', itemId: 345 } as const;

afterEach(() => {
  document.body.innerHTML = '';
  h.focus.mockClear();
  h.open.mockClear();
  h.inList.value = false;
});

describe('a huddle row opens in a Task Manager widget, never the Swarm tab', () => {
  test('a widget on screen: the item is focused, nothing failed, the Swarm tab stays unselected', async () => {
    const widget = document.createElement('div');
    widget.setAttribute('data-task-manager-all-cell', '');
    widget.innerHTML = '<div data-task-manager-row="345"></div>';
    document.body.appendChild(widget);
    const outcome = await openAttention(TARGET);
    expect(outcome).toEqual({ failedKey: '', failedText: '' });
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    expect(sidebarTabs.active()).not.toBe('huddle');
  });

  test('no widget placed: one sentence says to add one, nothing is written, the Swarm tab stays unselected', async () => {
    const outcome = await openAttention(TARGET);
    expect(outcome).toEqual({ failedKey: '', failedText: t('opscenter.cell.task_list.no_tm') });
    expect(h.focus).not.toHaveBeenCalled();
    expect(sidebarTabs.active()).not.toBe('huddle');
  });
});

/* the Task Manager */
async function app(started: boolean) {
  vi.resetModules();
  const { openAttention } = await import('./open');
  (await import('../../plugins/host/enablement.svelte')).cplugEnablement.enabled = { taskmanager: true }; // off on a new install (#3664)
  if (started) (await import('../../plugins/taskmanager/peek/peek')).registerPeek();
  const { t } = await import('../i18n/index.svelte');
  return { openAttention, t };
}

describe('openAttention with the pop-over registered (Joe (ccsliinc), 2026-12-12)', () => {
  test('a task the list does not hold opens the pop-over, with no widget on the page', async () => {
    const { openAttention } = await app(true);
    expect(await openAttention(TARGET)).toEqual({ failedKey: '', failedText: '' });
    expect(h.open).toHaveBeenCalledTimes(1);
    expect(h.open.mock.calls[0]?.[1]).toEqual({ list: '12', id: 345 });
  });

  test('a task that is a row of the list is revealed in the widget on screen, and no pop-over opens', async () => {
    const { openAttention } = await app(true);
    h.inList.value = true;
    const widget = document.createElement('div');
    widget.setAttribute('data-task-manager-all-cell', '');
    widget.innerHTML = '<div data-task-manager-row="345"></div>';
    document.body.appendChild(widget);
    expect(await openAttention(TARGET)).toEqual({ failedKey: '', failedText: '' });
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    expect(h.open).not.toHaveBeenCalled();
  });

  test('a ticked (approved) task is never revealed: it opens the pop-over even though the store still holds it', async () => {
    const { openAttention } = await app(true);
    h.inList.value = false;
    const widget = document.createElement('div');
    widget.setAttribute('data-task-manager-all-cell', '');
    document.body.appendChild(widget);
    await openAttention(TARGET);
    expect(h.open).toHaveBeenCalledTimes(1);
    expect(h.focus).not.toHaveBeenCalled();
  });

  test('a refusal of the focus route is still said, and the pop-over does not paper over it', async () => {
    const { openAttention } = await app(true);
    h.inList.value = true;
    const widget = document.createElement('div');
    widget.setAttribute('data-task-manager-all-cell', '');
    document.body.appendChild(widget);
    h.focus.mockResolvedValueOnce({ reason: 'the server said no', gone: false });
    expect(await openAttention(TARGET)).toEqual({ failedKey: '', failedText: 'the server said no' });
    expect(h.open).not.toHaveBeenCalled();
  });

  test('a task that moved to another list (the focus route answers 404) opens in the pop-over instead of the refusal sentence', async () => {
    const { openAttention } = await app(true);
    h.inList.value = true;
    const widget = document.createElement('div');
    widget.setAttribute('data-task-manager-all-cell', '');
    document.body.appendChild(widget);
    h.focus.mockResolvedValueOnce({ reason: 'no such item', gone: true });
    expect(await openAttention(TARGET)).toEqual({ failedKey: '', failedText: '' });
    expect(h.open).toHaveBeenCalledTimes(1);
  });

  test('with the Task Manager off (nothing registered) the open key answers the sentence it always did and opens nothing', async () => {
    const { openAttention, t } = await app(false);
    expect(await openAttention(TARGET)).toEqual({ failedKey: '', failedText: t('opscenter.cell.task_list.no_tm') });
    expect(h.open).not.toHaveBeenCalled();
  });
});

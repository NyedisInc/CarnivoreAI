/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const h = vi.hoisted(() => ({
  focus: vi.fn(async (): Promise<{ reason: string; gone: boolean } | null> => null),
  rail: { side: [] as unknown[], bottom: [] as unknown[] },
  drawer: [] as unknown[],
  shown: { side: [] as string[], bottom: [] as string[] },
  barShow: { side: true, bottom: true },
  press: vi.fn(),
  setBar: vi.fn(),
  lead: vi.fn(),
  showDrawer: vi.fn(),
  onRaise: null as null | (() => void),
  onClear: null as null | (() => void),
  filter: false,
  held: new Map<number, { id: number }>(),
  matches: true,
}));
vi.mock('../../plugins/sdk/task-manager-peek', () => ({
  peekTaskManagerItem: vi.fn(async () => null),
  taskManagerPeekOn: () => false,
  taskManagerListHolds: (id: number) => h.held.has(id),
  taskManagerViewHides: (id: number) => h.held.has(id) && h.filter && !h.matches,
  taskManagerViewFilterOn: () => h.filter,
  clearTaskManagerViewFilter: () => { h.filter = false; h.onClear?.(); },
}));

vi.mock('./task-manager-open', () => ({ focusTaskManagerItem: h.focus }));
vi.mock('../session-rail/rail-store.svelte', () => ({
  railStores: { side: { get items() { return h.rail.side; } }, bottom: { get items() { return h.rail.bottom; } } },
}));
vi.mock('../session-rail/slideout.svelte', () => ({
  railSlideout: {
    shown: (edge: 'side' | 'bottom') => h.shown[edge],
    press: (edge: 'side' | 'bottom', key: string) => { h.press(edge, key); h.shown[edge] = [key]; h.onRaise?.(); return true; },
  },
}));
vi.mock('../widget-bars/bar-settings.svelte', () => ({
  widgetBars: {
    get view() { return { side: { show: h.barShow.side }, bottom: { show: h.barShow.bottom } }; },
    set: async (edge: 'side' | 'bottom', patch: { show: boolean }) => { h.setBar(edge, patch); h.barShow[edge] = patch.show; },
  },
}));
vi.mock('../widget-bars/bar-lead.svelte', () => ({ barLead: { take: h.lead } }));
vi.mock('../drawer-zone/zone-store.svelte', () => ({ drawerZone: { get items() { return h.drawer; } } }));
vi.mock('../drawer/show-drawer', () => ({ showDrawerForPage: () => { h.showDrawer(); h.onRaise?.(); } }));

import { revealWish } from '../../plugins/sdk/task-manager-reveal.svelte';
import { sidebarTabs } from '../dynamic-tabs/tab-store.svelte';
import { t } from '../i18n/index.svelte';
import { ROW_WAIT_MS, mountedWidget, openTaskManagerItem, revealInTaskManager, rowIsDrawn, showTaskManager } from './reveal';

const ALL = { widget: 'core.task-manager-mk2', view: 'all', look: null };

function mountWidget(attrs: Record<string, string>, inside: HTMLElement = document.body, row = true): HTMLElement {
  const el = document.createElement('div');
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (row) {
    const line = document.createElement('div');
    line.setAttribute('data-task-manager-row', '345');
    el.appendChild(line);
  }
  inside.appendChild(el);
  return el;
}

beforeEach(() => {
  h.focus.mockClear();
  h.press.mockClear();
  h.setBar.mockClear();
  h.lead.mockClear();
  h.showDrawer.mockClear();
  h.rail.side = [];
  h.rail.bottom = [];
  h.drawer = [];
  h.shown.side = [];
  h.shown.bottom = [];
  h.barShow.side = true;
  h.barShow.bottom = true;
  revealWish.id = null;
  h.onRaise = null;
  h.onClear = null;
  h.filter = false;
  h.held.clear();
  h.matches = true;
});
afterEach(() => {
  document.body.innerHTML = '';
});

describe('a Task Manager widget is already on screen', () => {
  test('it is focused and scrolled into view, the focus route is written, and nothing else opens', async () => {
    const widget = mountWidget({ 'data-task-manager-all-cell': '' });
    const scroll = vi.fn();
    widget.scrollIntoView = scroll;
    const result = await revealInTaskManager('12', 345);
    expect(result).toEqual({ outcome: 'shown', reason: null });
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    expect(scroll).toHaveBeenCalled();
    expect(document.activeElement).toBe(widget);
    expect(h.press).not.toHaveBeenCalled();
    expect(h.showDrawer).not.toHaveBeenCalled();
    expect(sidebarTabs.active()).not.toBe('huddle');
    expect(revealWish.id).toBe(345);
  });

  test('a widget pinned to a DIFFERENT project does not count, one pinned to the item\'s project does', () => {
    mountWidget({ 'data-task-manager-cell': '7' });
    expect(mountedWidget('12')).toBeNull();
    const own = mountWidget({ 'data-task-manager-cell': '12' });
    expect(mountedWidget('12')).toBe(own);
  });

  test('a widget under an inert or hidden ancestor (a retracted bar) is not "on screen"', () => {
    const shut = mountWidget({ inert: '' });
    mountWidget({ 'data-task-manager-all-cell': '' }, shut);
    expect(mountedWidget('12')).toBeNull();
  });
});

describe('a widget the user cannot see is not on screen (the home dashboard kept in the page under a terminal)', () => {
  test('a widget under a display none ancestor does not count, drawn again it does', () => {
    const away = mountWidget({ style: 'display: none' });
    const widget = mountWidget({ 'data-task-manager-all-cell': '' }, away);
    expect(mountedWidget('12')).toBeNull();
    away.style.display = 'block';
    expect(mountedWidget('12')).toBe(widget);
  });

  test('a widget under visibility hidden does not count', () => {
    const away = mountWidget({ style: 'visibility: hidden' });
    mountWidget({ 'data-task-manager-all-cell': '' }, away);
    expect(mountedWidget('12')).toBeNull();
  });

  test('a press with only an invisible widget is not answered as shown: no widget on screen means the caller opens the pop-over', async () => {
    const away = mountWidget({ style: 'display: none' });
    mountWidget({ 'data-task-manager-all-cell': '' }, away);
    const result = await revealInTaskManager('12', 345);
    expect(result).toEqual({ outcome: 'missing', reason: null });
    expect(h.focus).not.toHaveBeenCalled();
  });
});

describe('the answer means the row is drawn and visible', () => {
  test('a widget on screen whose search or filter keeps the row out answers hidden, leaves the owner\'s filter alone and drops the wish', async () => {
    vi.useFakeTimers();
    mountWidget({ 'data-task-manager-all-cell': '' }, document.body, false);
    h.filter = true;
    const pending = revealInTaskManager('12', 345);
    await vi.advanceTimersByTimeAsync(ROW_WAIT_MS + 100);
    expect(await pending).toEqual({ outcome: 'hidden', reason: null });
    expect(h.filter).toBe(true);
    expect(revealWish.id).toBeNull();
    vi.useRealTimers();
  });

  test('a filter that is KNOWN to keep the task out answers hidden at once, with no wait and no write (finding F; RED before: it waited ROW_WAIT_MS)', async () => {
    mountWidget({ 'data-task-manager-all-cell': '' }, document.body, false);
    h.filter = true;
    h.matches = false;
    h.held.set(345, { id: 345 });
    expect(await revealInTaskManager('12', 345)).toEqual({ outcome: 'hidden', reason: null });
    expect(h.focus).not.toHaveBeenCalled();
    expect(revealWish.id).toBeNull();
  });

  test('a filter that matches the task, or a task the list does not hold, still waits for the row', async () => {
    vi.useFakeTimers();
    mountWidget({ 'data-task-manager-all-cell': '' }, document.body, false);
    h.filter = true;
    h.held.set(345, { id: 345 });
    const matching = revealInTaskManager('12', 345);
    await vi.advanceTimersByTimeAsync(10);
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    await vi.advanceTimersByTimeAsync(ROW_WAIT_MS + 100);
    expect(await matching).toEqual({ outcome: 'hidden', reason: null });
    vi.useRealTimers();
  });

  test('the owner\'s explicit show clears the filter and the row then shows', async () => {
    vi.useFakeTimers();
    const widget = mountWidget({ 'data-task-manager-all-cell': '' }, document.body, false);
    h.filter = true;
    h.onClear = () => { const row = document.createElement('div'); row.setAttribute('data-task-manager-row', '345'); widget.appendChild(row); };
    const pending = revealInTaskManager('12', 345, { clearFilter: true });
    await vi.advanceTimersByTimeAsync(ROW_WAIT_MS + 100);
    expect(await pending).toEqual({ outcome: 'shown', reason: null });
    expect(h.filter).toBe(false);
    vi.useRealTimers();
  });

  test('a row hidden under a display none ancestor inside the widget is not drawn', async () => {
    vi.useFakeTimers();
    const widget = mountWidget({ 'data-task-manager-all-cell': '' }, document.body, false);
    const folded = document.createElement('div');
    folded.style.display = 'none';
    folded.innerHTML = '<div data-task-manager-row="345"></div>';
    widget.appendChild(folded);
    expect(rowIsDrawn(345)).toBe(false);
    folded.style.display = 'block';
    expect(rowIsDrawn(345)).toBe(true);
    vi.useRealTimers();
  });

  test('openTaskManagerItem says why when the row stays hidden', async () => {
    vi.useFakeTimers();
    mountWidget({ 'data-task-manager-all-cell': '' }, document.body, false);
    const pending = openTaskManagerItem('12', 345);
    await vi.advanceTimersByTimeAsync(ROW_WAIT_MS + 100);
    expect(await pending).toBe(t('cplug.taskmanager.peek.hidden'));
    vi.useRealTimers();
  });
});

describe('the widget is in a bar that is shut or hidden', () => {
  test('a shut slide-out is put out on its bar, which leads; the bar is already shown so it is not rewritten', async () => {
    h.onRaise = () => { mountWidget({ 'data-task-manager-all-cell': '' }); };
    h.rail.side = [{ widget: 'core.files', look: null }, ALL];
    const result = await revealInTaskManager('12', 345);
    expect(result.outcome).toBe('raised');
    expect(h.press).toHaveBeenCalledWith('side', 'core.task-manager-mk2');
    expect(h.setBar).not.toHaveBeenCalled();
    expect(h.lead).toHaveBeenCalledWith('side');
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    expect(h.press.mock.invocationCallOrder[0]!).toBeLessThan(h.focus.mock.invocationCallOrder[0]!);
    expect(sidebarTabs.active()).not.toBe('huddle');
  });

  test('a hidden bar is shown first (a stored setting), then its slide-out opens', async () => {
    h.onRaise = () => { mountWidget({ 'data-task-manager-all-cell': '' }); };
    h.rail.bottom = [ALL];
    h.barShow.bottom = false;
    const result = await revealInTaskManager('12', 345);
    expect(result.outcome).toBe('raised');
    expect(h.setBar).toHaveBeenCalledWith('bottom', { show: true });
    expect(h.press).toHaveBeenCalledWith('bottom', 'core.task-manager-mk2');
  });

  test('a slide-out that is already out is left alone', async () => {
    h.rail.side = [ALL];
    h.shown.side = ['core.task-manager-mk2'];
    setTimeout(() => mountWidget({ 'data-task-manager-all-cell': '' }), 10);
    await revealInTaskManager('12', 345);
    expect(h.press).not.toHaveBeenCalled();
    expect(h.focus).toHaveBeenCalled();
  });

  test('the drawer\'s widget area while the drawer is shut: the drawer opens for this page', async () => {
    h.onRaise = () => { mountWidget({ 'data-task-manager-all-cell': '' }); };
    h.drawer = [ALL];
    const result = await revealInTaskManager('12', 345);
    expect(result.outcome).toBe('raised');
    expect(h.showDrawer).toHaveBeenCalled();
  });
});

describe('no Task Manager widget is placed anywhere', () => {
  test('the answer is missing, the focus route is not written and no drawer tab is selected', async () => {
    h.rail.side = [{ widget: 'core.files', look: null }];
    const result = await revealInTaskManager('12', 345);
    expect(result).toEqual({ outcome: 'missing', reason: null });
    expect(h.focus).not.toHaveBeenCalled();
    expect(h.press).not.toHaveBeenCalled();
    expect(revealWish.id).toBeNull();
    expect(sidebarTabs.active()).not.toBe('huddle');
  });
});

describe('the focus route refuses', () => {
  test('its reason comes back and the wish is dropped', async () => {
    mountWidget({ 'data-task-manager-all-cell': '' });
    h.focus.mockResolvedValueOnce({ reason: 'the huddle plugin is off.', gone: false });
    const result = await revealInTaskManager('12', 345);
    expect(result).toEqual({ outcome: 'refused', reason: 'the huddle plugin is off.', gone: false });
    expect(revealWish.id).toBeNull();
  });
});

describe('openTaskManagerItem, the one open for the waiting on you widget, the bell and the Automations page (#1800)', () => {
  test('a Task Manager widget on screen shows the item: no sentence and the Swarm tab is never selected', async () => {
    mountWidget({ 'data-task-manager-all-cell': '' });
    const before = sidebarTabs.active();
    expect(await openTaskManagerItem('12', 345)).toBeNull();
    expect(h.focus).toHaveBeenCalledWith('12', 345);
    expect(sidebarTabs.active()).toBe(before);
    expect(sidebarTabs.active()).not.toBe('huddle');
  });

  test('no Task Manager widget placed says so, writes nothing and still does not land in the Swarm tab', async () => {
    expect(await openTaskManagerItem('12', 345)).toBe(t('opscenter.cell.task_list.no_tm'));
    expect(h.focus).not.toHaveBeenCalled();
    expect(sidebarTabs.active()).not.toBe('huddle');
  });

  test('the focus route refusing comes back as its own words', async () => {
    mountWidget({ 'data-task-manager-all-cell': '' });
    h.focus.mockResolvedValueOnce({ reason: 'the huddle plugin is off.', gone: false });
    expect(await openTaskManagerItem('12', 345)).toBe('the huddle plugin is off.');
  });
});

describe('showTaskManager brings the widget up without writing any item focus (docs/ui-show.md)', () => {
  test('a widget on screen is focused; a shut bar is put out; nowhere answers missing; the focus route is never written', async () => {
    expect(await showTaskManager()).toBe('missing');
    h.rail.side = [ALL];
    expect(await showTaskManager()).toBe('raised');
    expect(h.press).toHaveBeenCalledWith('side', 'core.task-manager-mk2');
    const widget = mountWidget({ 'data-task-manager-all-cell': '' });
    widget.scrollIntoView = vi.fn();
    expect(await showTaskManager()).toBe('shown');
    expect(document.activeElement).toBe(widget);
    expect(h.focus).not.toHaveBeenCalled();
  });
});

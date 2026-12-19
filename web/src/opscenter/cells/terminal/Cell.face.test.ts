/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import Cell from './Cell.svelte';
import { adoptPane, releaseHeldPane } from './adopt';
import { inputFocus } from '../../lib/input-focus.svelte';
import { metaFor } from '../../engine/meta';
import type { SlotId } from '../../engine/types';
import { registerSessionFace, resetSessionFaces } from '../../../lib/session-faces/registry.svelte';
import { resetPaneFaces, setPaneFace, choosePaneFace, PAGE_ARRIVAL_EVENT } from '../../../lib/session-faces/pane-face.svelte';
import { PRIMARY_BIND_EVENT } from '../../engine/primary-bind';
import { arrivalHoldActive, beginArrivalHold, endArrivalHold } from '../../../lib/session-faces/arrival-hold';
import { coveredSessions } from '../../api/covered-sessions.svelte';
import PaneChatFace from '../../../plugins/sessionchat/pane/PaneChatFace.svelte';
import { setChatDeps } from '../../../plugins/sessionchat/registry.svelte';
import { FakeApi, FakeFeed } from '../../../plugins/sessionchat/fixtures/chat';

const PRIMARY = 'terminal:@primary';
const rows = vi.hoisted(() => ({ list: [] as Array<Record<string, unknown>>, primary: 'ses_a' }));
vi.mock('../../lib/widget-offer', () => ({ isWidgetOffered: () => true }));
vi.mock('../../api/size-master.svelte', () => ({
  sizeMasterRole: () => 'none',
  sizeMasterRefused: () => false,
  releaseSizeMaster: async () => {},
  claimSizeMaster: async () => {},
}));
vi.mock('../../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/host')>()), primarySessionId: () => rows.primary }));
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>();
  return { ...actual, sessions: { get data() { return rows.list; }, status: 'ok', refresh: vi.fn(), fetchedAt: 1, error: null, stop() {} } };
});

const votes: boolean[] = [];
const reading: boolean[] = [];
const controller = { refreshed: 0, focused: 0, setInputOwner: vi.fn() };
let mounted: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  rows.primary = 'ses_a';
  rows.list = [{ session: { id: 'ses_a' }, session_row_id: 7, tmux_session: 'cloude_a', label: 'a', agent_family: 'claude', host_key: 'local', activity_status: 'idle', startup_gate: null, unread: false, pinned_theme: null }];
  setChatDeps({ api: new FakeApi(), feed: new FakeFeed() });
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe(): void {} unobserve(): void {} disconnect(): void {} };
  resetSessionFaces();
  resetPaneFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: PaneChatFace as never });
  const page = { setInputOwner: controller.setInputOwner, term: { rows: 24, refresh: () => { controller.refreshed += 1; }, focus: () => { controller.focused += 1; } } };
  const g = globalThis as Record<string, unknown>;
  g.TerminalController = page;
  g.TerminalSizeVote = { setTabHidden: (_c: unknown, hidden: boolean) => votes.push(hidden) };
  g.TerminalViewerFocus = { setReading: (_c: unknown, on: boolean) => reading.push(on), recompute: () => {} };
  document.body.innerHTML = '<div id="terminal-screen"><div id="terminal-grid"><div class="terminal-container" id="terminal-container"><div id="terminal"></div></div></div></div>';
});
afterEach(async () => {
  if (mounted) await unmount(mounted);
  mounted = null;
  setChatDeps(null);
  releaseHeldPane();
  document.body.innerHTML = '';
  votes.length = 0;
  reading.length = 0;
  Object.assign(controller, { refreshed: 0, focused: 0 });
  coveredSessions.clear();
  inputFocus.release(inputFocus.owner ?? '');
  const g = globalThis as Record<string, unknown>;
  delete g.TerminalController; delete g.TerminalSizeVote; delete g.TerminalViewerFocus;
});

async function draw(): Promise<HTMLElement> {
  const target = document.createElement('div');
  document.body.appendChild(target);
  mounted = mount(Cell, { target, props: { width: 1200, height: 800, meta: metaFor(PRIMARY as SlotId), instance: PRIMARY } });
  flushSync();
  await settle();
  return target;
}
const settle = async (): Promise<void> => { await tick(); for (let i = 0; i < 40; i += 1) await Promise.resolve(); flushSync(); };
const host = (): HTMLElement => document.querySelector<HTMLElement>('[data-terminal-role="primary"]')!;

test('the page\'s own pane is covered by the chat: withdrawn, deaf, read, and the face drawn over the adopted pane', async () => {
  const target = await draw();
  expect(target.contains(document.getElementById('terminal-container'))).toBe(true);
  expect(target.querySelector('[data-pane-face]')).toBeNull();
  setPaneFace(7, 'chat');
  await settle();
  expect(target.querySelector('[data-pane-face]')?.getAttribute('data-shown')).toBe('true');
  expect(host().hasAttribute('inert')).toBe(true);
  expect(inputFocus.permits(PRIMARY)).toBe(false);
  expect(votes.at(-1)).toBe(true);
  expect(reading.at(-1)).toBe(true);
  expect(coveredSessions.has('ses_a')).toBe(true);
  expect(target.contains(document.getElementById('terminal-container'))).toBe(true);
});

test('going back to the terminal redraws and focuses the page\'s pane and hands the keyboard back', async () => {
  await draw();
  setPaneFace(7, 'chat');
  await settle();
  await choosePaneFace(7, 'terminal');
  await settle();
  expect(host().hasAttribute('inert')).toBe(false);
  expect(inputFocus.permits(PRIMARY)).toBe(true);
  expect(inputFocus.owner).toBe(PRIMARY);
  expect(votes.at(-1)).toBe(false);
  expect(reading.at(-1)).toBe(false);
  expect(controller.refreshed).toBeGreaterThan(0);
  expect(controller.focused).toBeGreaterThan(0);
});

test('a session the chat cannot read keeps the plain terminal, whatever was chosen', async () => {
  rows.list = [{ ...rows.list[0], agent_family: 'shell' }];
  setPaneFace(7, 'chat');
  const target = await draw();
  expect(target.querySelector('[data-pane-face]')).toBeNull();
  expect(host().hasAttribute('inert')).toBe(false);
  expect(inputFocus.permits(PRIMARY)).toBe(true);
});

test('a chat kept for one session is not built for the next: the page pane moved on draws no hidden chat for the sessions after it', async () => {
  rows.list = [...rows.list, { ...rows.list[0], session: { id: 'ses_b' }, session_row_id: 8, tmux_session: 'cloude_b' }];
  setPaneFace(7, 'chat');
  const target = await draw();
  expect(target.querySelectorAll('[data-pane-face]')).toHaveLength(1);
  rows.primary = 'ses_b';
  globalThis.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: rows.primary } }));
  await settle();
  expect(target.querySelectorAll('[data-pane-face]')).toHaveLength(0);
  rows.primary = 'ses_a';
  globalThis.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: rows.primary } }));
  await settle();
  expect(target.querySelectorAll('[data-pane-face]')).toHaveLength(1);
});

test('a session opened from the sidebar onto a chat pane puts the keyboard in the message box, as it puts it in the terminal (review round 5, C)', async () => {
  const target = await draw();
  setPaneFace(7, 'chat');
  await settle();
  const row = document.createElement('div');
  row.className = 'session-sidebar-row';
  row.tabIndex = 0;
  document.body.append(row);
  row.focus();
  globalThis.dispatchEvent(new CustomEvent(PAGE_ARRIVAL_EVENT, { detail: { names: ['ses_a'] } }));
  await settle();
  expect(document.activeElement).toBe(target.querySelector('[data-pane-chat-face] textarea'));
});

test('the arrival never takes a dialog or an editor, and a pane on the terminal ignores it', async () => {
  const target = await draw();
  const editor = document.createElement('textarea');
  editor.setAttribute('data-editor', '');
  document.body.append(editor);
  editor.focus();
  globalThis.dispatchEvent(new CustomEvent(PAGE_ARRIVAL_EVENT, { detail: { names: ['ses_a'] } }));
  await settle();
  expect(document.activeElement).toBe(editor);
  setPaneFace(7, 'chat');
  await settle();
  editor.focus();
  globalThis.dispatchEvent(new CustomEvent(PAGE_ARRIVAL_EVENT, { detail: { names: ['ses_a'] } }));
  await settle();
  expect(document.activeElement).toBe(editor);
  expect(target.querySelector('[data-pane-chat-face] textarea')).not.toBeNull();
});

test('an arrival announced before the pane binds the new session waits for it, and tells that session\'s chat, not the one being left', async () => {
  rows.list = [...rows.list, { ...rows.list[0], session: { id: 'ses_b' }, session_row_id: 8, tmux_session: 'cloude_b' }];
  setPaneFace(7, 'chat');
  setPaneFace(8, 'chat');
  const target = await draw();
  const row = document.createElement('div');
  row.className = 'session-sidebar-row';
  row.tabIndex = 0;
  document.body.append(row);
  row.focus();
  globalThis.dispatchEvent(new CustomEvent(PAGE_ARRIVAL_EVENT, { detail: { names: ['ses_b'] } }));
  await settle();
  expect(document.activeElement).toBe(row);
  rows.primary = 'ses_b';
  globalThis.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: 'ses_b' } }));
  await settle();
  expect(document.activeElement).toBe(target.querySelector('[data-pane-chat-face] textarea'));
});

function arrivalSetup(): { input: HTMLTextAreaElement; row: HTMLElement } {
  rows.list = [...rows.list, { ...rows.list[0], session: { id: 'ses_b' }, session_row_id: 8, tmux_session: 'cloude_b' }];
  const input = document.createElement('textarea');
  input.className = 'xterm-helper-textarea';
  document.getElementById('terminal')!.append(input);
  const row = document.createElement('div');
  row.className = 'session-sidebar-row';
  row.tabIndex = 0;
  document.body.append(row);
  row.focus();
  return { input, row };
}
const announce = (names: string[]): { names: string[]; answered?: boolean } => {
  const detail: { names: string[]; answered?: boolean } = { names };
  globalThis.dispatchEvent(new CustomEvent(PAGE_ARRIVAL_EVENT, { detail }));
  return detail;
};
const bindTo = async (id: string): Promise<void> => {
  rows.primary = id;
  globalThis.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: id } }));
  await settle();
};

test('chat to terminal by the sidebar: the cell answers the arrival and focuses the terminal once it shows the named session', async () => {
  setPaneFace(7, 'chat');
  await draw();
  const { input, row } = arrivalSetup();
  const detail = announce(['ses_b']);
  await settle();
  expect(detail.answered).toBe(true);
  expect(document.activeElement).toBe(row);
  await bindTo('ses_b');
  expect(document.activeElement).toBe(input);
});

test('terminal to chat by the sidebar: no terminal focus at any moment, the chat box takes it once bound', async () => {
  setPaneFace(8, 'chat');
  await draw();
  const { input, row } = arrivalSetup();
  const focusedInput = vi.spyOn(input, 'focus');
  announce(['ses_b']);
  await settle();
  expect(focusedInput).not.toHaveBeenCalled();
  expect(document.activeElement).toBe(row);
  await bindTo('ses_b');
  expect(focusedInput).not.toHaveBeenCalled();
  expect(document.activeElement).toBe(document.querySelector('[data-pane-chat-face] textarea'));
});

test('terminal to terminal keeps its timing: the arrival focuses the terminal at once, without waiting for the bind', async () => {
  await draw();
  const { input } = arrivalSetup();
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).toBe(input);
});

test('terminal to terminal: a text field the owner opened right after the click ("/" opened search) keeps the keyboard, and the hold ends (#3515)', async () => {
  await draw();
  const { input } = arrivalSetup();
  const search = document.createElement('input');
  document.body.append(search);
  search.focus();
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).toBe(search);
  expect(document.activeElement).not.toBe(input);
});

test('terminal to terminal while the pane is hidden behind another tab: the focus that could not land waits for the bind and then takes the keyboard (#3515)', async () => {
  await draw();
  const { input } = arrivalSetup();
  let visible = false;
  const realFocus = HTMLElement.prototype.focus;
  vi.spyOn(input, 'focus').mockImplementation((options?: FocusOptions) => { if (visible) realFocus.call(input, options); });
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).not.toBe(input);
  visible = true;
  await bindTo('ses_b');
  expect(document.activeElement).toBe(input);
});

test('the sidebar\'s hold on row letters ends only when the pane really has the keyboard: an arrival whose focus could not stick keeps it on (#3515, item 2)', async () => {
  await draw();
  const { input, row } = arrivalSetup();
  beginArrivalHold(row);
  vi.spyOn(input, 'focus').mockImplementation(() => {});
  announce(['ses_a']);
  await settle();
  expect(document.activeElement).toBe(row);
  expect(arrivalHoldActive(), 'the grid is still settling: letters typed now are not row shortcuts').toBe(true);
  endArrivalHold();
});

test('a landed keyboard ends the hold, and the cell being torn down by the grid\'s redraw does not end it before that (#3515, item 2)', async () => {
  await draw();
  const { input, row } = arrivalSetup();
  beginArrivalHold(row);
  announce(['ses_a']);
  await settle();
  expect(document.activeElement).toBe(input);
  expect(arrivalHoldActive()).toBe(false);
  beginArrivalHold(row);
  await unmount(mounted as ReturnType<typeof mount>);
  mounted = null;
  expect(arrivalHoldActive(), 'a teardown is not the owner acting elsewhere').toBe(true);
  endArrivalHold();
});

test('a newer arrival replaces an older one, and the owner acting elsewhere cancels a waiting one', async () => {
  setPaneFace(7, 'chat');
  await draw();
  const { input, row } = arrivalSetup();
  announce(['ses_b']);
  announce(['ses_a']);
  await bindTo('ses_b');
  expect(document.activeElement).toBe(row);
  const again = announce(['ses_b']);
  expect(again.answered).toBe(true);
  const other = document.createElement('button');
  document.body.append(other);
  other.dispatchEvent(new Event('pointerdown', { bubbles: true }));
  await bindTo('ses_a');
  await bindTo('ses_b');
  expect(document.activeElement).not.toBe(input);
});

test('a terminal that waited for its bind never takes the keyboard from a text field the owner opened meanwhile (the rename field of a row)', async () => {
  setPaneFace(7, 'chat');
  await draw();
  const { input, row } = arrivalSetup();
  announce(['ses_b']);
  const rename = document.createElement('input');
  row.append(rename);
  rename.focus();
  await bindTo('ses_b');
  expect(document.activeElement).toBe(rename);
  expect(document.activeElement).not.toBe(input);
});

test('a very slow connect: the arrival outlives its old five second wait and still takes the keyboard when the named session binds', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  try {
    setPaneFace(7, 'chat');
    await draw();
    const { input, row } = arrivalSetup();
    announce(['ses_b']);
    await settle();
    row.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    vi.advanceTimersByTime(60_000);
    expect(document.activeElement).toBe(row);
    await bindTo('ses_b');
    expect(document.activeElement).toBe(input);
  } finally {
    vi.useRealTimers();
  }
});

const NavGen = (): { begin(target: string, options?: { gesture: boolean }): number } =>
  (globalThis as unknown as { NavigationGeneration: { begin(target: string, options?: { gesture: boolean }): number } }).NavigationGeneration;
beforeEach(async () => {
  // @ts-expect-error the legacy client script is a plain script (it installs window.NavigationGeneration), not a module with types
  if (!(globalThis as { NavigationGeneration?: unknown }).NavigationGeneration) await import('../../../../../client/js/navigation-generation.js');
});

const ROUTES: Array<{ name: string; make: () => HTMLElement }> = [
  { name: 'sidebar click', make: () => Object.assign(document.createElement('div'), { className: 'session-sidebar-row' }) },
  { name: 'enter on a row', make: () => Object.assign(document.createElement('div'), { className: 'session-sidebar-row' }) },
  { name: 'search down then enter', make: () => document.createElement('input') },
  { name: 'palette', make: () => Object.assign(document.createElement('input'), { role: 'combobox' }) },
  { name: 'history chord', make: () => document.createElement('button') },
  { name: 'new session menu item', make: () => Object.assign(document.createElement('button'), { role: 'menuitem' }) },
  { name: 'toast', make: () => document.createElement('button') },
  { name: 'search enter', make: () => document.createElement('input') },
  { name: 'projects page button', make: () => document.createElement('button') },
  { name: 'bell row', make: () => Object.assign(document.createElement('button'), { className: 'bell-row' }) },
  { name: 'in-app link', make: () => Object.assign(document.createElement('a'), { href: '#session' }) },
];
const MODES = ['terminal to terminal', 'terminal to chat', 'chat to terminal'] as const;

for (const route of ROUTES) {
  for (const mode of MODES) {
    test(`route ${route.name}, ${mode}: what held focus at the request never blocks the keyboard landing (#3515)`, async () => {
      if (mode === 'chat to terminal') setPaneFace(7, 'chat');
      if (mode === 'terminal to chat') setPaneFace(8, 'chat');
      await draw();
      const { input } = arrivalSetup();
      const requester = route.make();
      requester.tabIndex = 0;
      document.body.append(requester);
      requester.focus();
      NavGen().begin(`route:${route.name}`, { gesture: true });
      if (requester.getAttribute('role')) requester.remove();
      announce(['ses_b']);
      await settle();
      if (mode !== 'terminal to terminal') await bindTo('ses_b');
      const target = mode === 'terminal to chat' ? document.querySelector('[data-pane-chat-face] textarea') : input;
      expect(document.activeElement).toBe(target);
    });
  }
}

const LATE_CALLERS = ['restart:carnivore_b', 'open:carnivore_b', 'solo:7', 'show-row:7', 'deeplink:b'];
const FIELDS: Array<{ name: string; make: () => HTMLElement }> = [
  { name: 'the sidebar search', make: () => document.createElement('input') },
  { name: 'the chat box of another session', make: () => document.createElement('textarea') },
  { name: 'an open window', make: () => { const w = document.createElement('div'); w.setAttribute('role', 'dialog'); w.append(document.createElement('button')); return w; } },
  { name: 'a task manager reply box', make: () => Object.assign(document.createElement('textarea'), { className: 'tm-reply' }) },
];
for (const caller of LATE_CALLERS) {
  for (const field of FIELDS) {
    test(`late caller ${caller} (no gesture) never takes the keyboard from ${field.name}, and takes it when focus is free (#3515, review 3)`, async () => {
      await draw();
      const { input, row } = arrivalSetup();
      const holder = field.make();
      document.body.append(holder);
      ((holder.querySelector('button') ?? holder) as HTMLElement).focus();
      const typing = document.activeElement;
      NavGen().begin(caller, { gesture: false });
      announce(['ses_b']);
      await settle();
      expect(document.activeElement, 'the field keeps the keyboard').toBe(typing);
      expect(document.activeElement).not.toBe(input);
      holder.remove();
      row.focus();
      NavGen().begin(caller, { gesture: false });
      announce(['ses_b']);
      await settle();
      expect(document.activeElement, 'focus free (a row): the open session gets it').toBe(input);
    });
  }
}

test('an open with no options at all is automatic: the field he is typing in keeps the keyboard (#3515, review 3)', async () => {
  await draw();
  const { input } = arrivalSetup();
  const search = document.createElement('input');
  document.body.append(search);
  search.focus();
  (NavGen() as { begin(target: string): number }).begin('some new caller');
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).toBe(search);
  expect(document.activeElement).not.toBe(input);
});

test('a menu the owner opened AFTER the request (a row menu, the new session menu) keeps the keyboard, whatever the route', async () => {
  await draw();
  const { input, row } = arrivalSetup();
  NavGen().begin('route:row', { gesture: true });
  const menu = document.createElement('div');
  menu.setAttribute('role', 'menu');
  const item = document.createElement('button');
  item.setAttribute('role', 'menuitem');
  menu.append(item);
  document.body.append(menu);
  item.focus();
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).toBe(item);
  expect(document.activeElement).not.toBe(input);
  expect(row.isConnected).toBe(true);
});

test('a field the owner opened after the request ("/" opened search, a dialog, the pop-over) keeps the keyboard, also for a late landing that waits for the bind', async () => {
  setPaneFace(7, 'chat');
  await draw();
  const { input, row } = arrivalSetup();
  NavGen().begin('route:row', { gesture: true });
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).toBe(row);
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  const field = document.createElement('input');
  dialog.append(field);
  document.body.append(dialog);
  field.focus();
  await bindTo('ses_b');
  expect(document.activeElement).toBe(field);
  expect(document.activeElement).not.toBe(input);
});

test('a page change that drops focus (the element removed, focus falling to the body) is not the owner moving: the landing still happens', async () => {
  await draw();
  const { input, row } = arrivalSetup();
  NavGen().begin('route:row', { gesture: true });
  row.remove();
  expect(document.activeElement).toBe(document.body);
  announce(['ses_b']);
  await settle();
  expect(document.activeElement).toBe(input);
});

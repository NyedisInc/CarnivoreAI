/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const rows = vi.hoisted(() => ({ list: [] as Array<Record<string, unknown>>, on: true }));
const searched = vi.hoisted(() => ({ calls: [] as string[], choice: [] as string[] }));
vi.mock('./actions', () => ({ terminalAction: vi.fn((_slot: string, action: string) => { searched.calls.push(action); }), toolShowing: () => false }));
vi.mock('../../api', () => ({ sessions: { get data() { return rows.list; }, refresh: vi.fn() }, asleep: { refresh: vi.fn() }, sleepSession: vi.fn(), primarySessionId: () => '' }));
vi.mock('../../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/host')>()), primarySessionId: () => '' }));
vi.mock('../../lib/widget-offer', () => ({ isWidgetOffered: () => rows.on }));

import TerminalActions from './TerminalActions.svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';
import { registerSessionFace, resetSessionFaces } from '../../../lib/session-faces/registry.svelte';
import { paneFaceChoice, resetPaneFaces, setPaneFace } from '../../../lib/session-faces/pane-face.svelte';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';
import { tabMenuActions } from './terminal-menu-actions';
import { splitToolbar } from './toolbar';

installPopoverPolyfill();
const mounted: ReturnType<typeof mount>[] = [];
const claude = (extra: Record<string, unknown> = {}): Record<string, unknown> =>
  ({ session: { id: 'second' }, session_row_id: 7, tmux_session: 'cloude_second', agent_family: 'claude', host_key: 'local', activity_status: 'idle', ...extra });

beforeEach(() => {
  searched.calls = [];
  rows.on = true;
  rows.list = [claude()];
  resetSessionFaces();
  resetPaneFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: (() => {}) as never });
});
afterEach(async () => {
  closeItemMenu();
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

function setup(props: Record<string, unknown> = {}): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, { target, props: { slot: 'terminal:second', sessionId: 'second', width: 1200, agentFamily: 'claude', ...props } }));
  flushSync();
  return target;
}
const strip = (t: HTMLElement): HTMLButtonElement | null => t.querySelector('.cell-tools > [data-tool="face"]');

test('a session the chat can read has the switch on the strip, unpressed, labelled from the catalog', () => {
  const button = strip(setup());
  expect(button).not.toBeNull();
  expect(button?.getAttribute('aria-pressed')).toBe('false');
  expect(button?.getAttribute('aria-label')).toBe('chat');
  expect(button?.disabled).toBe(false);
});

test('the switch sits next to the crown, just before it', () => {
  const ids = [...setup().querySelectorAll('.cell-tools > [data-tool]')].map((el) => el.getAttribute('data-tool'));
  expect(ids.indexOf('face')).toBe(ids.indexOf('size-master') - 1);
});

test('one click turns the chat on and a second click turns it off, with the pressed state following', () => {
  const target = setup();
  strip(target)?.click();
  flushSync();
  expect(paneFaceChoice(7)).toBe('chat');
  expect(strip(target)?.getAttribute('aria-pressed')).toBe('true');
  strip(target)?.click();
  flushSync();
  expect(paneFaceChoice(7)).toBe('terminal');
  expect(strip(target)?.getAttribute('aria-pressed')).toBe('false');
});

test('it is not offered for a shell, another agent, a paired computer, a dead pane, a row with no id, or while the feature is off', () => {
  for (const extra of [{ agent_family: 'shell' }, { agent_family: 'codex' }, { host_key: 'remote:peer-1' }, { activity_status: 'dead' }, { session_row_id: null }]) {
    rows.list = [claude(extra)];
    expect(strip(setup()), JSON.stringify(extra)).toBeNull();
    document.body.replaceChildren();
  }
  rows.list = [claude()];
  rows.on = false;
  expect(strip(setup())).toBeNull();
});

test('the phone kebab never draws it: the phone has its own switch row', () => {
  const target = setup({ appRows: true, width: 0 });
  expect(target.querySelector('[data-tool="face"]')).toBeNull();
});

test('a narrow cell folds it into the kebab top icon row, where it is a labelled, pressed-aware icon button', () => {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const target = setup({ width: 150 });
  expect(strip(target)).toBeNull();
  const kebab = target.querySelector<HTMLButtonElement>('[data-tool="overflow"]')!;
  kebab.click();
  flushSync();
  const item = document.querySelector<HTMLButtonElement>('[data-menu-icon-row] [data-tool="face"]');
  expect(item).not.toBeNull();
  expect(item?.getAttribute('aria-label')).toBe('chat');
  expect(item?.getAttribute('aria-pressed')).toBe('false');
  item?.click();
  flushSync();
  expect(paneFaceChoice(7)).toBe('chat');
  kebab.click();
  flushSync();
  expect(document.querySelector<HTMLButtonElement>('[data-menu-icon-row] [data-tool="face"]')?.getAttribute('aria-pressed')).toBe('true');
});

test('the widget menu declares it as a tick, so the keyboard reaches it', () => {
  const run = vi.fn();
  const base = { runItem: vi.fn(), ready: () => true, zoom: null, sizeMaster: null, sleepLabel: 'sleep', notReady: 'no' };
  expect(tabMenuActions({ ...base, face: { on: true, run } }).find((a) => a.id === 'face')).toMatchObject({ label: 'chat', checked: true, toggle: true });
  expect(tabMenuActions({ ...base, face: null }).some((a) => a.id === 'face')).toBe(false);
});

test('the ladder lets it in early and keeps it longest', () => {
  expect(splitToolbar(210).bar.map((item) => item.id)).toEqual(['face']);
});

test('a held Enter on the switch presses it once: the repeats are refused, so the pane never flaps and no repeat reaches the new message box', () => {
  const target = setup();
  const press = (repeat: boolean): boolean => !strip(target)!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', repeat, bubbles: true, cancelable: true }));
  expect(press(false)).toBe(false);
  expect(press(true)).toBe(true);
  expect(press(true)).toBe(true);
});

test('the terminal search under a chat is the owner\'s flip to the terminal first, then the search opens on the visible terminal', async () => {
  setPaneFace(7, 'chat');
  const target = setup();
  target.querySelector<HTMLButtonElement>('.cell-tools > [data-tool="search"]')?.click();
  expect(searched.calls).toEqual([]);
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
  expect(paneFaceChoice(7)).toBe('terminal');
  expect(searched.calls).toEqual(['search']);
});

test('the search on a plain terminal opens at once, and non-terminal controls like theme work with the chat showing', async () => {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const openTheme = vi.fn();
  vi.stubGlobal('SessionThemeMenu', { open: openTheme });
  const target = setup();
  target.querySelector<HTMLButtonElement>('.cell-tools > [data-tool="search"]')?.click();
  expect(searched.calls).toEqual(['search']);
  setPaneFace(7, 'chat');
  flushSync();
  target.querySelector<HTMLButtonElement>('[data-tool="overflow"]')?.click();
  flushSync();
  const theme = document.querySelector<HTMLButtonElement>('[data-menu-icon-row] [data-tool="theme"]');
  expect(theme).not.toBeNull();
  theme?.click();
  expect(openTheme).toHaveBeenCalledOnce();
  expect(paneFaceChoice(7)).toBe('chat');
});

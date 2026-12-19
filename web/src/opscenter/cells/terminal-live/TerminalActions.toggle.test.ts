/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const state = vi.hoisted(() => ({ showing: new Map<string, boolean>() }));

vi.mock('./actions', () => ({
  terminalAction: vi.fn(),
  toolShowing: (slot: string, action: string) => state.showing.get(`${slot}/${action}`) ?? false,
}));
vi.mock('../../api', () => ({
  sessions: { data: [
    { session: { id: 'second' }, tmux_session: 'cloude_second', pinned_theme: 'matrix', agent_type: 'claude' },
  ], refresh: vi.fn() },
  asleep: { refresh: vi.fn() },
  sleepSession: vi.fn(),
}));
vi.mock('../../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/host')>()), primarySessionId: () => '' }));

import TerminalActions from './TerminalActions.svelte';
import { terminalAction } from './actions';
import { inputFocus } from '../../lib/input-focus.svelte';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';

installPopoverPolyfill();

const SLOT = 'terminal:second';
const mounted: ReturnType<typeof mount>[] = [];

beforeEach(() => {
  state.showing.clear();
});

afterEach(async () => {
  closeItemMenu();
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  inputFocus.forget(SLOT);
  inputFocus.forget('terminal:other');
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function setup(width = 1200): HTMLElement {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, { target, props: { slot: SLOT, sessionId: 'second', width } }));
  flushSync();
  return target;
}

function openKebab(target: HTMLElement): HTMLElement {
  closeItemMenu();
  (target.querySelector('[data-tool="overflow"]') as HTMLButtonElement).click();
  flushSync();
  return document.querySelector('.acm-menu') as HTMLElement;
}

function fakePicker() {
  let onClose: (() => void) | null = null;
  const picker = {
    open: vi.fn((_anchor: HTMLElement, context: { onClose?: () => void }) => {
      picker.close();
      onClose = context.onClose ?? null;
    }),
    close: vi.fn(() => {
      const done = onClose;
      onClose = null;
      done?.();
    }),
  };
  return picker;
}

test('the theme button opens the picker, and a second press closes it', () => {
  const picker = fakePicker();
  vi.stubGlobal('SessionThemeMenu', picker);
  const target = setup();
  let button = openKebab(target).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement;
  expect(button.getAttribute('aria-pressed')).toBe('false');
  button.click();
  flushSync();
  expect(picker.open).toHaveBeenCalledOnce();
  button = openKebab(target).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement;
  expect(button.getAttribute('aria-pressed')).toBe('true');
  button.click();
  flushSync();
  expect(picker.open).toHaveBeenCalledOnce();
  expect(picker.close).toHaveBeenCalled();
  button = openKebab(target).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement;
  expect(button.getAttribute('aria-pressed')).toBe('false');
});

test('the picker closing itself (Escape, an outside press) clears the pressed state', () => {
  const picker = fakePicker();
  vi.stubGlobal('SessionThemeMenu', picker);
  const target = setup();
  (openKebab(target).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement).click();
  flushSync();
  picker.close();
  flushSync();
  const button = openKebab(target).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement;
  expect(button.getAttribute('aria-pressed')).toBe('false');
  button.click();
  flushSync();
  expect(picker.open).toHaveBeenCalledTimes(2);
});

test('search draws pressed on the strip and in the kebab top icon row while showing for this cell', () => {
  const target = setup(1200);
  state.showing.set(`${SLOT}/search`, true);
  const again = setup(1200);
  expect(again.querySelector('.cell-tools [data-tool="search"]')?.getAttribute('aria-pressed')).toBe('true');
  expect(target.querySelector('.cell-tools [data-tool="search"]')?.getAttribute('aria-pressed')).toBe('false');
  const narrow = setup(200);
  expect(openKebab(narrow).querySelector('[data-menu-icon-row] [data-tool="search"]')?.getAttribute('aria-pressed')).toBe('true');
});

test('the state at pointerdown is what the press acts on, and the press selects this cell', () => {
  const target = setup(200);
  inputFocus.claim('terminal:other');
  const search = openKebab(target).querySelector('[data-menu-icon-row] [data-tool="search"]') as HTMLButtonElement;
  search.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
  state.showing.set(`${SLOT}/search`, true);
  search.click();
  expect(terminalAction).toHaveBeenLastCalledWith(SLOT, 'search', target.querySelector('[data-tool="overflow"]'), false);
  expect(inputFocus.selected).toBe(SLOT);
  expect(inputFocus.owner).toBe('terminal:other');
  inputFocus.release('terminal:other');
});

/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { mount, unmount, flushSync } from 'svelte';
import TerminalActions from './TerminalActions.svelte';
import { terminalAction } from './actions';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';

installPopoverPolyfill();

vi.mock('./actions', () => ({ terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../api', () => ({
  sessions: { data: [
    { session: { id: 'second' }, tmux_session: 'cloude_second', pinned_theme: 'matrix', agent_type: 'claude' },
  ], refresh: vi.fn() },
  asleep: { refresh: vi.fn() },
  sleepSession: vi.fn(),
}));
vi.mock('../../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/host')>()), primarySessionId: () => '' }));
const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  closeItemMenu();
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function setup(width = 1200): HTMLElement {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, { target, props: { slot: 'terminal:second', sessionId: 'second', width } }));
  flushSync();
  return target;
}

function openKebab(target: HTMLElement): HTMLElement {
  closeItemMenu();
  (target.querySelector('[data-tool="overflow"]') as HTMLButtonElement).click();
  flushSync();
  return document.querySelector('.acm-menu') as HTMLElement;
}

test('the palette carries this cell identity from the kebab top icon row, where the theme lives', () => {
  const open = vi.fn();
  vi.stubGlobal('SessionThemeMenu', { open });
  const wide = setup(1200);
  (openKebab(wide).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement).click();
  expect(open).toHaveBeenLastCalledWith(wide.querySelector('[data-tool="overflow"]'), expect.objectContaining({ sessionName: 'cloude_second', pinnedTheme: 'matrix' }));
  const narrow = setup(200);
  (openKebab(narrow).querySelector('[data-menu-icon-row] [data-tool="theme"]') as HTMLButtonElement).click();
  expect(open).toHaveBeenLastCalledWith(narrow.querySelector('[data-tool="overflow"]'), expect.objectContaining({ sessionName: 'cloude_second', pinnedTheme: 'matrix' }));
});

test('all remaining terminal icons live in the kebab top icon row at every width even when also on the strip; skills/plugins/files/notes/sound are gone', () => {
  for (const width of [1200, 200]) {
    const view = setup(width);
    const menu = openKebab(view);
    for (const id of ['theme', 'background']) {
      expect(view.querySelector(`.cell-tools [data-tool="${id}"]`)).toBeNull();
    }
    for (const id of ['search', 'theme', 'background', 'sleep', 'size-master']) {
      expect(menu.querySelector(`[data-menu-icon-row] [data-tool="${id}"]`), `${id} at ${width}px`).not.toBeNull();
    }
    for (const removed of ['skills', 'plugins', 'files', 'notes', 'sound']) {
      expect(menu.querySelector(`[data-menu-icon-row] [data-tool="${removed}"]`)).toBeNull();
    }
  }
});

test('folded search routes through the owning slot and the visible kebab anchor', () => {
  const target = setup(200);
  const menu = openKebab(target);
  (menu.querySelector('[data-menu-icon-row] [data-tool="search"]') as HTMLButtonElement).click();
  expect(terminalAction).toHaveBeenLastCalledWith('terminal:second', 'search', target.querySelector('[data-tool="overflow"]'), undefined);
});

test('the same tool in the BAR routes through the control the user actually pressed', () => {
  const target = setup(1200);
  const button = target.querySelector('.cell-tools [data-tool="search"]') as HTMLButtonElement;
  button.click();
  expect(terminalAction).toHaveBeenLastCalledWith('terminal:second', 'search', button, undefined);
});

test('kebab toggles the unified CascadeMenu open and closed with alignEnd placement', () => {
  const target = setup(200);
  const anchor = target.querySelector('[data-tool="overflow"]') as HTMLButtonElement;
  anchor.click();
  flushSync();
  expect(anchor.getAttribute('aria-expanded')).toBe('true');
  expect(document.querySelector('.acm-menu [data-menu-icon-row]')).not.toBeNull();
  expect(document.querySelectorAll('.acm-menu [role="menuitem"]').length).toBeGreaterThan(0);
  anchor.click();
  flushSync();
  expect(anchor.getAttribute('aria-expanded')).toBe('false');
  expect(document.querySelector('.acm-menu')).toBeNull();
});

/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { createRawSnippet, mount, unmount, flushSync } from 'svelte';
import TerminalActions from './TerminalActions.svelte';
import { splitToolbar, MENU_HOME, STRIP_ITEMS, TOOLBAR_ITEMS } from './toolbar';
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

const EVERY_ID = TOOLBAR_ITEMS.map((item) => item.id).filter((id) => id !== 'face');
const STRIP_IDS = STRIP_ITEMS.map((item) => item.id);
const DRAWN_STRIP_IDS = STRIP_IDS.filter((id) => id !== 'face');
const MENU_IDS = TOOLBAR_ITEMS.filter((item) => MENU_HOME.has(item.id)).map((item) => item.id);

const UTILITIES = createRawSnippet(() => ({ render: () => '<span class="stub-utility"></span>' }));

function render(width: number, slot = 'terminal:@primary'): {
  target: HTMLElement;
  bar(): string[];
  overflow(): string[];
  trigger(): HTMLElement | null;
  crown(): HTMLElement | null;
} {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, {
    target, props: { slot, sessionId: 'second', width, utilities: UTILITIES, sessionName: 'cloude_second', agentFamily: 'codex' },
  }));
  flushSync();
  const trigger = (): HTMLElement | null => target.querySelector('[data-tool="overflow"]');
  return {
    target,
    bar: () => [...target.querySelectorAll('.cell-tools [data-tool]')]
      .map((el) => el.getAttribute('data-tool') ?? '')
      .filter((id) => id !== 'overflow'),
    overflow: () => {
      closeItemMenu();
      trigger()?.click();
      flushSync();
      const ids = [...document.querySelectorAll('[data-menu-icon-row] [data-tool]')]
        .map((el) => el.getAttribute('data-tool') ?? '');
      closeItemMenu();
      return ids;
    },
    trigger,
    crown: () => target.querySelector('.cell-tools [data-tool="size-master"]'),
  };
}

test('the trigger and the kebab top icon row show every applicable terminal tool at every width, even the widest', () => {
  const view = render(1200);
  expect(view.bar()).toEqual(DRAWN_STRIP_IDS);
  expect(view.overflow()).toEqual(EVERY_ID.map((id) => (id === 'utilities' ? 'keep-awake' : id)));
  expect(view.trigger()).not.toBeNull();
  expect(view.crown()?.nextElementSibling).toBe(view.trigger());
});

test('at a middle width the bar holds the most used tools and the kebab top icon row still holds every tool', () => {
  const view = render(470);
  expect(view.bar()).toEqual(['search', 'sleep', 'size-master']);
  expect(view.overflow()).toEqual(EVERY_ID.map((id) => (id === 'utilities' ? 'keep-awake' : id)));
  expect(view.trigger()).not.toBeNull();
});

test('at the narrowest the bar is empty and the overflow holds every item in the top icon row', () => {
  const view = render(200);
  expect(view.bar()).toEqual([]);
  expect(view.overflow()).toEqual(EVERY_ID.map((id) => (id === 'utilities' ? 'keep-awake' : id)));
  expect(view.trigger()).not.toBeNull();
  expect(view.crown()).toBeNull();
  view.trigger()?.click();
  flushSync();
  expect(document.querySelector('[data-menu-icon-row] [data-tool="size-master"]')).not.toBeNull();
});

test('search survives longest, then sleep, then the crown, then the utilities', () => {
  expect(splitToolbar(190).bar.map((item) => item.id)).toEqual([]);
  expect(splitToolbar(250).bar.map((item) => item.id)).toEqual(['face']);
  expect(splitToolbar(260).bar.map((item) => item.id)).toEqual(['search', 'face']);
  expect(splitToolbar(380).bar.map((item) => item.id)).toEqual(['search', 'sleep', 'face']);
  expect(splitToolbar(460).bar.map((item) => item.id)).toEqual(['search', 'sleep', 'face', 'size-master']);
  expect(splitToolbar(500).bar.map((item) => item.id)).toEqual(STRIP_IDS);
  expect(splitToolbar(500).overflow.map((item) => item.id)).toEqual(MENU_IDS);
  expect(splitToolbar(499).overflow.map((item) => item.id)).toEqual([...MENU_IDS, 'utilities']);
});

test('crossing a threshold back and forth inside the 12px band does not flip the bar', () => {
  const grown = splitToolbar(380, 'search');
  expect(grown.state).toBe('sleep');
  expect(splitToolbar(370, grown.state).bar.map((item) => item.id)).toEqual(['search', 'sleep', 'face']);
  expect(splitToolbar(367, grown.state).bar.map((item) => item.id)).toEqual(['search', 'face']);
  let state = grown.state;
  for (const px of [375, 370, 378, 371, 376]) state = splitToolbar(px, state).state;
  expect(state).toBe('sleep');
});

test('a secondary cell keeps its trigger at every width, same as the primary', () => {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, {
    target, props: { slot: 'terminal:second', sessionId: 'second', width: 1200, utilities: UTILITIES },
  }));
  flushSync();
  expect(target.querySelector('[data-tool="overflow"]')).not.toBeNull();
});

test('"make primary" is gone: no item, no text, on the primary or a secondary cell, at any width', () => {
  for (const slot of ['terminal:@primary', 'terminal:second']) {
    for (const width of [200, 470, 1200]) {
      const target = document.createElement('div');
      document.body.append(target);
      mounted.push(mount(TerminalActions, {
        target, props: { slot, sessionId: 'second', width, utilities: UTILITIES },
      }));
      flushSync();
      expect(target.querySelector('[data-tool="make-primary"]')).toBeNull();
      expect(target.querySelector('.oc-tl-action')).toBeNull();
      expect(target.textContent).not.toContain('make primary');
      target.remove();
    }
  }
});

test('the trigger opens the unified CascadeMenu with the top icon row above the session row menu items', () => {
  const view = render(200);
  const trigger = view.trigger() as HTMLElement;
  expect(trigger.getAttribute('aria-haspopup')).toBe('menu');
  expect(trigger.getAttribute('aria-expanded')).toBe('false');
  trigger.click();
  flushSync();
  const menu = document.querySelector('.acm-menu') as HTMLElement;
  expect(menu).not.toBeNull();
  expect(menu.getAttribute('role')).toBe('menu');
  expect(menu.querySelector('[data-menu-icon-row] [data-tool="theme"]')).not.toBeNull();
  expect(menu.querySelector('[data-menu-icon-row] [data-tool="background"]')).not.toBeNull();
  expect(menu.querySelector('[data-menu-icon-row] [data-tool="skills"]')).toBeNull();
  expect(menu.querySelectorAll('[role="menuitem"]').length).toBeGreaterThan(2);
});

test('Escape closes the menu and hands focus back to the trigger', () => {
  const view = render(200);
  const trigger = view.trigger() as HTMLButtonElement;
  const focus = vi.fn();
  trigger.focus = focus;
  trigger.click();
  flushSync();
  const menu = document.querySelector('.acm-menu') as HTMLElement;
  menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  flushSync();
  expect(document.querySelector('.acm-menu')).toBeNull();
  expect(focus).toHaveBeenCalled();
});

test('ArrowDown and ArrowUp cycle focus through the menu items and wrap, and ArrowRight/Left cycle the top icon row', () => {
  const view = render(200);
  view.trigger()?.click();
  flushSync();
  const menu = document.querySelector('.acm-menu') as HTMLElement;
  const items = [...menu.querySelectorAll<HTMLElement>('[role="menuitem"]')];
  expect(items.length).toBeGreaterThan(2);
  items[0]?.focus();
  items[0]?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
  expect(document.activeElement).toBe(items[1]);
  items[1]?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
  expect(document.activeElement).toBe(items[0]);
  items[0]?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
  expect(document.activeElement).toBe(items[items.length - 1]);

  const icons = [...menu.querySelectorAll<HTMLElement>('[data-menu-icon-row] button:not(:disabled)')];
  expect(icons.length).toBeGreaterThan(2);
  icons[0]?.focus();
  icons[0]?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
  expect(document.activeElement).toBe(icons[1]);
  icons[1]?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
  expect(document.activeElement).toBe(icons[0]);
});


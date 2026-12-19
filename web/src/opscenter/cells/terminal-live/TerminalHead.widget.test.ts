/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync } from 'svelte';

vi.mock('../../api', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>();
  return {
    ...real,
    sessions: { data: [{ session_row_id: 7, project_id: 4, label: 'alpha', agent_family: 'claude', tmux_session: 'carnivore_alpha', session: { id: 'ses_1', working_dir: '/w' } }], status: 'ok', refresh: vi.fn() },
    primarySessionId: () => 'ses_1',
  };
});
vi.mock('../../lib/active-terminal', async () => {
  const { fakeActive: active } = await import('../../../lib/session-rail/test-support.svelte');
  return { activeTerminalSessionId: () => active.id, activeTerminalSlot: () => 'terminal:@primary' };
});
vi.mock('./actions', () => ({ registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../../lib/terminal-search/cell-search', () => ({ cellSearchFor: () => null }));
vi.mock('../registry', async () => {
  const { default: TerminalHeadProbe } = await import('../../shell/fixtures/TerminalHeadProbe.svelte');
  return { entryFor: () => ({ component: TerminalHeadProbe }) };
});

import { RAIL_FIELD } from '../../../lib/session-rail/rail-model';
import { follow, keyIn, mountRails, unmountRails } from '../../../lib/session-rail/rail-test-harness';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';
import { setLocale } from '../../../lib/i18n/index.svelte';
import { TOOLBAR_ITEMS } from './toolbar';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';

setLocale('en');
installPopoverPolyfill();

const one = (...items: Record<string, unknown>[]) => ({ v: 2, sections: [{ items }] });
const section = (): HTMLElement => document.querySelector<HTMLElement>('[data-rail-out-widget="core.notes"]')!;

function open(): void {
  keyIn('side', 'core.notes').click();
  flushSync();
}

function controlRows(root: HTMLElement): Element[] {
  const heads = [...root.querySelectorAll('[data-widget-head], .oc-frame-strip')];
  const loose = [...root.querySelectorAll('.cell-tools')].filter((bar) => !bar.closest('[data-widget-head], .oc-frame-strip'));
  return [...heads, ...loose];
}

function kebabTools(): Set<string> {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const kebab = section().querySelector<HTMLButtonElement>('[data-widget-head] [data-tool="overflow"]');
  closeItemMenu();
  kebab?.click();
  flushSync();
  const tools = new Set([...document.querySelectorAll<HTMLElement>('[data-menu-icon-row] [data-tool]')].map((item) => item.dataset.tool!));
  closeItemMenu();
  return tools;
}

beforeEach(() => mountRails());
afterEach(() => {
  closeItemMenu();
  unmountRails();
  vi.unstubAllGlobals();
});

describe('the terminal widget in a bar', () => {
  test('header on: exactly one header row, the tools and the kebab are in it', () => {
    follow(RAIL_FIELD, one({ widget: 'core.notes', options: { show_header: true } }));
    open();
    const rows = controlRows(section());
    expect(rows).toHaveLength(1);
    const head = rows[0]!;
    expect(head.matches('[data-widget-head]')).toBe(true);
    expect(head.querySelector('.cell-tools [data-tool="search"]'), 'search is a title strip control').not.toBeNull();
    expect(head.querySelector('.cell-tools [data-tool="overflow"]'), 'the terminal kebab ends the title strip').not.toBeNull();
  });

  test('header on: every applicable terminal control is always present in the kebab top icon row', () => {
    follow(RAIL_FIELD, one({ widget: 'core.notes', options: { show_header: true } }));
    open();
    const inKebab = kebabTools();
    for (const item of TOOLBAR_ITEMS.filter((one) => (one.label || one.id === 'background') && one.id !== 'face')) {
      expect(inKebab.has(item.id), `${item.id} in kebab`).toBe(true);
    }
  });

  test('header off: no title strip, and the tools draw once, in the one body row', () => {
    follow(RAIL_FIELD, one({ widget: 'core.notes' }));
    open();
    expect(section().querySelector('[data-widget-head]')).toBeNull();
    const rows = controlRows(section());
    expect(rows).toHaveLength(1);
    expect(rows[0]!.closest('.oc-tl-widgetrow')).not.toBeNull();
    expect(rows[0]!.querySelector('[data-tool="search"]')).not.toBeNull();
  });
});

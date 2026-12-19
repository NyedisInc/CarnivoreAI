/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import TerminalActions from './TerminalActions.svelte';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';

installPopoverPolyfill();

vi.mock('./actions', () => ({ terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../api', () => ({
  sessions: { data: [{ session: { id: 'sh1' }, tmux_session: 'carnivore_console-1', agent_family: 'shell' }], refresh: vi.fn() },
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
});

function draw(width: number, agentFamily: string | null): { kebab: Element | null; icons: string[]; items: string[] } {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, {
    target, props: { slot: 'terminal:row:9', sessionId: 'sh1', width, sessionName: 'carnivore_console-1', agentFamily },
  }));
  flushSync();
  const kebab = target.querySelector<HTMLButtonElement>('.cell-tools [data-tool="overflow"]');
  kebab?.click();
  flushSync();
  const icons = [...document.querySelectorAll('[data-menu-icon-row] [data-tool]')].map((el) => el.getAttribute('data-tool') ?? '');
  const items = [...document.querySelectorAll('.acm-menu [role="menuitem"]')].map((el) => el.getAttribute('data-node') ?? '');
  closeItemMenu();
  return { kebab, icons, items };
}

test('a shell kebab always shows all shell terminal icons in the top icon row even at wide width, without notes or sound', () => {
  const { kebab, icons, items } = draw(1000, 'shell');
  expect(kebab).not.toBeNull();
  expect(icons).toEqual(['search', 'theme', 'background', 'sleep', 'size-master']);
  expect(items.length).toBeGreaterThan(0);
});

test('a narrow shell strip shows the exact same top icon row, with no agent-only or removed icons', () => {
  const { kebab, icons } = draw(0, 'shell');
  expect(kebab).not.toBeNull();
  expect(icons).toEqual(['search', 'theme', 'background', 'sleep', 'size-master']);
  for (const absent of ['skills', 'plugins', 'files', 'notes', 'sound', 'bookmarks', 'keep-awake']) {
    expect(icons).not.toContain(absent);
  }
});

test('a claude session always includes all applicable icons (bookmarks and keep-awake too) at wide and narrow widths, without notes/sound', () => {
  for (const width of [1000, 0]) {
    const { icons } = draw(width, 'claude');
    expect(icons).toEqual(['search', 'theme', 'background', 'bookmarks', 'keep-awake', 'sleep', 'size-master']);
  }
});

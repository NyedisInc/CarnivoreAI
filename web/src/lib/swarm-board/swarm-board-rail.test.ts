/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync } from 'svelte';

vi.mock('../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    auth: { state: 'signed-in' },
    initAuth: async () => {},
    authFetch: async (path: string) => {
      if (path.startsWith('/swarm/cards/board')) return { lanes: [], truncated: false, rules: {} };
      if (path === '/swarm/roster') return { agents: [], threads_ready: true };
      if (path === '/swarm/settings') return { page_default_view: 'tree', panel_default_density: 'expanded', character_pack: 'theme' };
      return [];
    },
  };
});

import { setLocale } from '../i18n/index.svelte';
import { activeFlyout, openFlyout } from '../sidebar-widgets/flyout.svelte';
import { MENU_FLYOUT, SWARM_FLYOUT } from '../sidebar-widgets/widget-ids';
import { press, rail, railOn, setupRail, settle, teardownRail } from '../sidebar-widgets/fixtures/rail-harness';
import { menuPageState } from '../menu-page/menu-page-shell.svelte';
import { MENU_PAGES } from '../menu-page/menu-pages';
import { panelInstance } from '../mount';
import { openCplugPage } from '../../plugins/sdk';
import { registerSwarmFlyout, swarmFlyout } from '../../plugins/taskmanager/swarm-flyout';
import { icons } from '../../opscenter/ui/icons';
import { SWARM_HASH, SWARM_PAGE } from '../../plugins/taskmanager/swarm/swarm-page';

registerSwarmFlyout();
setLocale('en');

const SWARM_PAGE_DEF = MENU_PAGES.find((p) => p.hashes.includes(SWARM_HASH))!;
const SWARM_CONTAINER = SWARM_PAGE_DEF.containerId;

function closeSwarmDrawer(): void {
  const handle = panelInstance(SWARM_CONTAINER) as { close?: () => void } | null;
  flushSync(() => handle?.close?.());
}

async function waitForBoard(predicate: () => boolean): Promise<void> {
  for (let i = 0; i < 40; i++) {
    await settle();
    flushSync();
    if (predicate()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
}

beforeEach(async () => {
  await setupRail();
  menuPageState.surface = true;
  (globalThis as Record<string, unknown>).CloudeWeb = { [SWARM_PAGE_DEF.closer]: closeSwarmDrawer };
  if (!document.getElementById(SWARM_CONTAINER)) {
    const host = document.createElement('div');
    host.id = SWARM_CONTAINER;
    document.body.appendChild(host);
  }
});

afterEach(async () => {
  closeSwarmDrawer();
  menuPageState.surface = false;
  delete (globalThis as Record<string, unknown>).CloudeWeb;
  await settle();
  document.getElementById(SWARM_CONTAINER)?.remove();
  await teardownRail();
});

test('left rail board launcher uses the kanban icon and tasks label on both pinned rail and slide-out menu', async () => {
  expect(swarmFlyout.icon).toBe('kanban');
  expect(icons['kanban']).toContain('<rect x="3" y="3" width="18" height="18" rx="2"/>');

  await railOn();
  const key = rail().querySelector<HTMLElement>(`[data-rail-key="${SWARM_FLYOUT}"]`);
  expect(key, 'pinned rail renders the board launcher key').not.toBeNull();
  expect(key!.getAttribute('aria-label')?.toLowerCase()).toBe('tasks');
  expect(key!.closest<HTMLElement>('[data-dock-name]')?.dataset.dockName?.toLowerCase()).toBe('tasks');
  expect(key!.querySelector('svg[data-icon="kanban"]'), 'pinned rail renders the kanban svg').not.toBeNull();
  expect(key!.querySelector('svg[data-icon="swarm"]'), 'old swarm svg is not rendered on the rail key').toBeNull();

  expect(openFlyout(MENU_FLYOUT)).toBe(true);
  flushSync();
  await settle();
  const row = document.querySelector<HTMLElement>(`#session-sidebar-flyout [data-rail-item="${SWARM_FLYOUT}"]`);
  expect(row, 'slide-out menu renders the board launcher row').not.toBeNull();
  expect(row!.textContent?.trim().toLowerCase()).toBe('tasks');
  expect(row!.querySelector('svg[data-icon="kanban"]'), 'slide-out menu row renders the kanban svg').not.toBeNull();
});

test('clicking the swarm rail icon leaves Agents open and slides open ONLY the Swarm board with no Swarm tabs', async () => {
  await railOn();
  expect(activeFlyout()).toBeNull();

  await press(SWARM_FLYOUT);
  const host = document.getElementById(SWARM_CONTAINER)!;
  await waitForBoard(() => host.querySelector('[data-swarm-board-page]') !== null);

  expect(activeFlyout(), 'Agents drawer stays open; no Swarm sidebar flyout opens').toBeNull();
  expect(host.querySelector('[data-swarm-board-page]'), 'standalone board drawer mounted').not.toBeNull();
  expect(host.querySelector('[data-swarm-board]'), 'SwarmBoard is rendered inside the drawer').not.toBeNull();
  expect(host.querySelector('[role="tablist"]'), 'no Ledger/Org Chart/Nodes/Board tab strip').toBeNull();
  expect(host.querySelector('[data-swarm-page]'), 'full SwarmPage chrome is not rendered').toBeNull();
  expect(host.querySelector('.oc-titlebar__title')?.textContent?.trim()).toBe('swarm board');

  await press(SWARM_FLYOUT);
  await waitForBoard(() => host.firstElementChild === null);
  expect(host.firstElementChild, 'second click closes the board drawer').toBeNull();
  expect(activeFlyout()).toBeNull();
});

test('clicking the swarm icon while the expanded menu flyout is open closes the menu back to Agents and opens only the board', async () => {
  await railOn();
  expect(openFlyout(MENU_FLYOUT)).toBe(true);
  expect(activeFlyout()).toBe(MENU_FLYOUT);

  await press(SWARM_FLYOUT);
  const host = document.getElementById(SWARM_CONTAINER)!;
  await waitForBoard(() => host.querySelector('[data-swarm-board-page]') !== null);

  expect(activeFlyout(), 'expanded menu closed so the Agents drawer stays open').toBeNull();
  expect(host.querySelector('[data-swarm-board]')).not.toBeNull();

  menuPageState.surface = true;
  flushSync();
  const closeBtn = host.querySelector<HTMLButtonElement>('[data-drawer-close]');
  expect(closeBtn, 'drawer has a close button').not.toBeNull();
  closeBtn!.click();
  await waitForBoard(() => host.firstElementChild === null);
  expect(host.firstElementChild).toBeNull();
});

test('opening SWARM_PAGE still opens the full SwarmPage with its tab strip', async () => {
  await railOn();
  openCplugPage(SWARM_PAGE);
  const host = document.getElementById(SWARM_CONTAINER)!;
  await waitForBoard(() => host.querySelector('[data-swarm-page]') !== null);

  expect(host.querySelector('[data-swarm-page]')).not.toBeNull();
  expect(host.querySelector('[role="tablist"]'), 'full Swarm page keeps its tab strip').not.toBeNull();
});

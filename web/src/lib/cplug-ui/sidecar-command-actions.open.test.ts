/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { resetCommandActions } from '../../plugins/sdk/command-actions';
import { sidebarTabs } from '../dynamic-tabs/tab-store.svelte';
import * as flyout from '../../plugins/sdk/tab-flyout';
import { pluginTabs } from './plugin-tabs.svelte';
import { syncActions, toCommandAction, type SidecarAction } from './sidecar-command-actions.svelte';

const declared: SidecarAction = { cplug_id: 'handoffs', name: 'handoffs', unverified: true, id: 'run', label: 'run', starts_with: ['ssh '], contains: [] };
const tabEntry = { tabId: 'cplug-handoffs', kind: 'sidebar_tab', plugin: { id: 'cplug:handoffs', cplugId: 'handoffs' } } as never;

afterEach(() => {
  syncActions([]); resetCommandActions(); pluginTabs.list = []; document.body.replaceChildren();
  delete (globalThis as { ToastManager?: unknown }).ToastManager; delete (globalThis as { SessionSidebar?: unknown }).SessionSidebar; vi.restoreAllMocks();
});

test('open tab opens the clicking plugin\'s sidebar tab and the notice is a visible card', async () => {
  pluginTabs.list = [tabEntry];
  const opened = vi.spyOn(sidebarTabs, 'open').mockReturnValue(true);
  vi.spyOn(flyout, 'openTabFlyout').mockReturnValue(true);
  const add = vi.fn();
  (globalThis as { ToastManager?: unknown }).ToastManager = { add };
  const run = vi.fn();
  await toCommandAction(declared, run, (async () => ({ run: null, notice: 'started run abc', open: 'tab' })) as never).run('ssh box');
  expect(opened).toHaveBeenCalledWith('cplug-handoffs');
  expect(run).not.toHaveBeenCalled();
  expect(add).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(add.mock.calls[0])).toContain('started run abc');
});

test('a notice with no open still shows a card and opens no tab', async () => {
  pluginTabs.list = [tabEntry];
  const opened = vi.spyOn(sidebarTabs, 'open').mockReturnValue(true);
  const add = vi.fn();
  (globalThis as { ToastManager?: unknown }).ToastManager = { add };
  await toCommandAction(declared, vi.fn(), (async () => ({ run: null, notice: 'nothing to run', open: null })) as never).run('ssh box');
  expect(opened).not.toHaveBeenCalled();
  expect(add).toHaveBeenCalledTimes(1);
});

async function clickWith(drawer: { isOpen: boolean }, width: number): Promise<{ drawerOpen: ReturnType<typeof vi.fn>; flyout: ReturnType<typeof vi.spyOn> }> {
  pluginTabs.list = [tabEntry];
  vi.spyOn(sidebarTabs, 'open').mockReturnValue(true);
  const drawerOpen = vi.fn();
  (globalThis as { SessionSidebar?: unknown }).SessionSidebar = { isOpen: drawer.isOpen, open: drawerOpen };
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
  const opener = vi.spyOn(flyout, 'openTabFlyout').mockReturnValue(true);
  await toCommandAction(declared, vi.fn(), (async () => ({ run: null, notice: 'started', open: 'tab' })) as never).run('ssh box');
  return { drawerOpen, flyout: opener };
}

test('a SHUT drawer is opened for this page only, and the rail slide-out of the tab opens', async () => {
  const seen = await clickWith({ isOpen: false }, 1400);
  expect(seen.drawerOpen).toHaveBeenCalledWith({ persist: false });
  expect(seen.flyout).toHaveBeenCalledWith('cplug-handoffs');
});

test('an OPEN drawer is left alone and the slide-out still opens', async () => {
  const seen = await clickWith({ isOpen: true }, 1400);
  expect(seen.drawerOpen).not.toHaveBeenCalled();
  expect(seen.flyout).toHaveBeenCalledWith('cplug-handoffs');
});

test('a phone opens the drawer AND the tab\'s slide-out (the rail hosts the tab, so the drawer body leaves it out; #3396)', async () => {
  const seen = await clickWith({ isOpen: false }, 390);
  expect(seen.drawerOpen).toHaveBeenCalledWith({ persist: false });
  expect(seen.flyout).toHaveBeenCalledWith('cplug-handoffs');
});

test('when nothing can show the page, a card says the run started and where to find it (#3396)', async () => {
  pluginTabs.list = [];
  const add = vi.fn();
  (globalThis as { ToastManager?: unknown }).ToastManager = { add };
  await toCommandAction(declared, vi.fn(), (async () => ({ run: null, notice: null, open: 'tab' })) as never).run('ssh box');
  expect(add).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(add.mock.calls[0])).toContain('its page cannot open from here');
});

test('a slide-out that refuses to open also says so, and a notice plus a failed open show two cards at most', async () => {
  pluginTabs.list = [tabEntry];
  vi.spyOn(sidebarTabs, 'open').mockReturnValue(true);
  vi.spyOn(flyout, 'openTabFlyout').mockReturnValue(false);
  const add = vi.fn();
  (globalThis as { ToastManager?: unknown }).ToastManager = { add };
  await toCommandAction(declared, vi.fn(), (async () => ({ run: null, notice: 'started', open: 'tab' })) as never).run('ssh box');
  expect(add.mock.calls.map((c) => JSON.stringify(c)).join('|')).toContain('its page cannot open from here');
  expect(add.mock.calls.length).toBeLessThanOrEqual(2);
});

test('a page-only plugin (no sidebar tab) opens its page tab and the slide-out (#3396)', async () => {
  pluginTabs.list = [{ tabId: 'cplug-widgetlab', kind: 'page', plugin: { id: 'cplug:handoffs', cplugId: 'handoffs' } } as never];
  const opened = vi.spyOn(sidebarTabs, 'open').mockReturnValue(true);
  (globalThis as { SessionSidebar?: unknown }).SessionSidebar = { isOpen: true, open: vi.fn() };
  Object.defineProperty(window, 'innerWidth', { value: 1400, configurable: true });
  const opener = vi.spyOn(flyout, 'openTabFlyout').mockReturnValue(true);
  await toCommandAction(declared, vi.fn(), (async () => ({ run: null, notice: null, open: 'tab' })) as never).run('ssh box');
  expect(opened).toHaveBeenCalledWith('cplug-widgetlab');
  expect(opener).toHaveBeenCalledWith('cplug-widgetlab');
});

test('a plugin with both a tab and a page opens the sidebar tab', async () => {
  pluginTabs.list = [{ tabId: 'cplug-x', kind: 'page', plugin: { id: 'cplug:handoffs', cplugId: 'handoffs' } } as never, tabEntry];
  const opened = vi.spyOn(sidebarTabs, 'open').mockReturnValue(true);
  vi.spyOn(flyout, 'openTabFlyout').mockReturnValue(true);
  await toCommandAction(declared, vi.fn(), (async () => ({ run: null, notice: null, open: 'tab' })) as never).run('ssh box');
  expect(opened).toHaveBeenCalledWith('cplug-handoffs');
});

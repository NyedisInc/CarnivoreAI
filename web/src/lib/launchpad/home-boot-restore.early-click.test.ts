/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { initHomeBootRestore, type BootRestoreDeps } from './home-boot-restore';
import { beginNav, chosenSince, currentNav, keepNav } from './nav-generation';
import { returnToActiveSession } from './navigation';
import { openRunning } from './open-running';
import type { NavHost } from './nav-host';
import { LAST_VIEW_KEY } from '../drawer/last-view';
import { activateRow as legacyActivateRow } from '../drawer/row-switch';
import { closeMenuPagesExcept, onMenuPageOpening } from '../menu-page/menu-page-shell.svelte';
import { activateRow } from '../sidebar-shell/row-activate';

const g = window as unknown as Record<string, unknown>;
const app = { currentScreen: 'launchpad' };
const ctrl = { _activeTmuxName: null as string | null, _pendingSelection: null, _closeAfterSwitch: vi.fn(), listEl: null };
let row: HTMLElement;
let steps: string[];
let listing: () => void;
let terminalUp: () => void;
let homeLeft: () => void;
let timers: Array<() => void>;
let listLoaded: boolean;
let start: () => void;
let stop: () => void;

const runTimers = (): void => timers.splice(0).forEach((fn) => fn());

function restoredAgentIsUp(): void {
  app.currentScreen = 'terminal';
  ctrl._activeTmuxName = 'carnivore_a';
  terminalUp();
}

beforeEach(() => {
  new Function('window', 'console', readFileSync(resolve(__dirname, '../../../../client/js/navigation-generation.js'), 'utf8'))(window, { log() {}, debug() {} });
  localStorage.setItem(LAST_VIEW_KEY, JSON.stringify({ kind: 'session', sessionId: 'ses_a', tmuxName: 'carnivore_a' }));
  app.currentScreen = 'launchpad';
  ctrl._activeTmuxName = null;
  g.App = app;
  g.API = { setSessionUnread: async () => ({}) };
  row = document.body.appendChild(document.createElement('div'));
  row.className = 'session-sidebar-row';
  row.dataset.name = 'carnivore_a';
  row.dataset.sessionId = 'ses_a';
  steps = [];
  timers = [];
  listLoaded = true;
  const deps: BootRestoreDeps = {
    screen: () => app.currentScreen,
    wide: () => true,
    held: () => false,
    nav: currentNav,
    keep: (token) => keepNav(token, 'test'),
    chosenSince,
    whenPageOpens: onMenuPageOpening,
    restore: () => {
      if (!listLoaded) return false;
      steps.push('open the last agent');
      beginNav('open:ses_a', { gesture: false });
      return true;
    },
    shownIsRestored: () => true,
    whenTerminalUp: (fn) => { terminalUp = fn; return () => { terminalUp = () => {}; }; },
    showHome: () => { steps.push('home'); beginNav('launchpad', { gesture: false }); app.currentScreen = 'launchpad'; },
    whenHomeLeft: (fn) => { homeLeft = fn; return () => {}; },
    onListing: (fn) => { listing = fn; return () => {}; },
    holdPrimary: () => {},
    releasePrimary: () => { steps.push('socket released'); },
    later: (fn) => {
      timers.push(fn);
      return () => { timers = timers.filter((t) => t !== fn); };
    },
  };
  stop = (): void => {};
  start = (): void => { stop = initHomeBootRestore(deps); };
});
afterEach(() => {
  stop();
  document.body.replaceChildren();
  localStorage.clear();
  for (const k of ['NavigationGeneration', 'App', 'API']) delete g[k];
});

it('POSITIVE CONTROL: with no click, Home comes back over the last agent and its socket stays held', () => {
  start();
  restoredAgentIsUp();
  runTimers();
  expect(steps).toEqual(['open the last agent', 'home']);
});

it('a click on the row of the agent the restore has just opened keeps that agent on screen', async () => {
  start();
  restoredAgentIsUp();
  await activateRow(ctrl as never, row, true);
  runTimers();
  expect(steps).toEqual(['open the last agent', 'socket released']);
});

it('a pick of that agent from the search or the keys keeps it too; one a program makes does not', async () => {
  start();
  restoredAgentIsUp();
  await legacyActivateRow(ctrl as never, row, { gesture: false });
  expect(chosenSince(0)).toBe(false);
  await legacyActivateRow(ctrl as never, row, { gesture: true });
  runTimers();
  expect(steps).toEqual(['open the last agent', 'socket released']);
});

it('a click made while the first list is still on its way is not superseded by the restore', () => {
  listLoaded = false;
  start();
  const his = beginNav('session:carnivore_b', { gesture: true });
  listLoaded = true;
  listing();
  expect(steps).not.toContain('open the last agent');
  expect(keepNav(his, 'test')).toBe(true);
});

it('a menu page that is about to open gets Home under it at once, and nothing closes the page later', () => {
  start();
  closeMenuPagesExcept('settings');
  expect(steps).toEqual(['open the last agent', 'home']);
  terminalUp();
  runTimers();
  expect(steps).toEqual(['open the last agent', 'home']);
  homeLeft();
  expect(steps.pop()).toBe('socket released');
});

it('an opening that was superseded while the list loaded clears no screen', async () => {
  const prepareTerminal = vi.fn(async () => ({ cols: 80, rows: 24 }));
  const host = { prepareTerminal, getSession: async () => null } as unknown as NavHost;
  const rows: Array<{ session_id: string; is_active: boolean }> = [];
  let loaded!: () => void;
  const opening = openRunning('ses_a', 'carnivore_a', {
    rows: () => rows,
    load: () => new Promise<void>((done) => { loaded = done; }),
    rejoin: (id, nav) => returnToActiveSession(id, host, ((key: string) => key) as never, nav),
    attach: async () => {},
  }, { gesture: false });
  beginNav('session:carnivore_b', { gesture: true });
  rows.push({ session_id: 'ses_a', is_active: true });
  loaded();
  await opening;
  expect(prepareTerminal).not.toHaveBeenCalled();
});

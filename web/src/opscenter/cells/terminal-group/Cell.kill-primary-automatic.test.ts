/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import TabbedFrame from '../../shell/fixtures/TabbedFrame.svelte';
import { terminalLayout } from '../../engine/layout.svelte';
import { resetTabCache, setGroups } from '../../engine/tab-groups.svelte';
import { PRIMARY_SLOT } from '../../engine/model';
import { inputFocus } from '../../lib/input-focus.svelte';
import { LONG_PRESS_MS } from '../../shell/TabStrip.svelte';
import type { SlotId } from '../../engine/types';

const clients = vi.hoisted(() => ({ made: [] as Array<{ id: string; _tabHidden?: boolean }> }));
const opened = vi.hoisted(() => vi.fn());
vi.mock('../terminal-live/client', () => ({
  startLiveTerminal: (_el: unknown, instance: string) => {
    // A class instance, like the real client: Svelte never proxies one.
    const client = new (class FakeClient { constructor(public id: string) {} })(instance);
    clients.made.push(client);
    return { client, dispose() {} };
  },
}));
vi.mock('../terminal-live/actions', () => ({
  registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false,
}));
vi.mock('../terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>();
  const row = (id: string, label: string, pin: string | null) => ({
    session: { id }, label, agent_family: 'shell', tmux_session: `cloude_${id}`,
    activity_status: 'idle', startup_gate: null, unread: false, pinned_theme: pin,
  });
  return {
    ...actual,
    sessions: {
      data: [row('ses_a', 'alpha', null), row('ses_b', 'beta', 'dracula')],
      status: 'ok', refresh: vi.fn(), fetchedAt: 1, error: null, stop() {},
    },
  };
});

const A = PRIMARY_SLOT as SlotId;
const B = 'terminal:ses_b' as SlotId;
let app: ReturnType<typeof mount> | null = null;
const api = { destroySession: vi.fn(async () => ({})), destroyExternalSession: vi.fn(async () => ({})) };
let confirmAnswer = true;

beforeEach(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class {
    observe(): void {} unobserve(): void {} disconnect(): void {}
  };
  resetTabCache();
  terminalLayout.add('terminal', 'ses_a');
  setGroups(terminalLayout, { [A]: { tabs: [A, B] } });
  opened.mockClear();
  clients.made.length = 0;
  const w = globalThis as Record<string, unknown>;
  w.API = api;
  w.TerminalController = { _sessionId: () => 'ses_a', _currentTmuxName: () => 'cloude_ses_a' };
  w.SessionRowActions = {
    ACTION_CLOSE: 'close', ACTION_REMOVE: 'remove', ACTION_RESTART: 'restart',
    actionsFor: () => ['close'], labelFor: (a: string) => a, requiresConfirm: () => true,
    confirm: async () => confirmAnswer,
  };
  w.CloudeWeb = { launchpad: { loadRunningSessions: async () => {}, openRunningSession: opened } };
  w.Themes = { getSessionManifest: () => ({ id: 'global', cssVars: {} }), onXtermThemeChange: () => () => {} };
  w.TerminalSizeVote = { setTabHidden: () => {} };
});

afterEach(async () => {
  if (app) await unmount(app);
  app = null;
  inputFocus.forget(A);
  inputFocus.forget(B);
  terminalLayout.remove(A);
  resetTabCache();
  document.body.replaceChildren();
  localStorage.clear();
  window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Shift', shiftKey: false }));
  for (const key of ['API', 'SessionRowActions', 'CloudeWeb', 'Themes', 'TerminalSizeVote', 'TerminalController']) {
    delete (globalThis as Record<string, unknown>)[key];
  }
});

function draw(): HTMLElement {
  const target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(TabbedFrame, { target, props: { slot: A } });
  flushSync();
  return target;
}

function closer(root: HTMLElement, tab: string): HTMLButtonElement {
  return root.querySelector(`[data-tab-close="${tab}"]`) as HTMLButtonElement;
}

/** Let the kill path's awaits settle. */
async function settle(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await tick();
  flushSync();
}

test('the skull on the page\'s own tab: the move to the next tab is automatic', async () => {
  const root = draw();
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Shift', shiftKey: true }));
  flushSync();
  closer(root, A).click();
  await settle();
  expect(opened).toHaveBeenCalledTimes(1);
  expect(opened.mock.calls[0]).toEqual(['ses_b', 'cloude_ses_b', { gesture: false }]);
});

test('the x on the page\'s own tab is his click: the move to the next tab is his gesture', async () => {
  const root = draw();
  closer(root, A).click();
  await settle();
  expect(opened).toHaveBeenCalledTimes(1);
  expect(opened.mock.calls[0]).toEqual(['ses_b', 'cloude_ses_b', { gesture: true }]);
});

/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import TabbedFrame from '../../shell/fixtures/TabbedFrame.svelte';
import { terminalLayout } from '../../engine/layout.svelte';
import { resetTabCache, setGroups } from '../../engine/tab-groups.svelte';
import { inputFocus } from '../../lib/input-focus.svelte';
import type { SlotId } from '../../engine/types';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';
import { registerSessionFace, resetSessionFaces } from '../../../lib/session-faces/registry.svelte';
import { onOwnerFlip, resetPaneFaces, setPaneFace } from '../../../lib/session-faces/pane-face.svelte';

installPopoverPolyfill();

vi.mock('../terminal-live/client', () => ({
  startLiveTerminal: (host: HTMLElement, slot: string) => {
    const box = document.createElement('textarea');
    box.dataset.slot = slot;
    host.appendChild(box);
    return { client: { term: { rows: 24, refresh: () => {}, focus: () => box.focus() } }, dispose(): void {} };
  },
}));
vi.mock('../terminal-live/actions', () => ({ registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));
vi.mock('../../lib/widget-offer', () => ({ isWidgetOffered: () => true }));
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>();
  const row = (id: string, rowId: number, label: string) => ({
    session: { id }, session_row_id: rowId, label, agent_family: 'claude', host_key: 'local', tmux_session: `carnivore_${id}`,
    activity_status: 'idle', startup_gate: null, unread: false, pinned_theme: null,
  });
  return { ...actual, sessions: { data: [row('ses_a', 7, 'alpha'), row('ses_b', 8, 'beta')], status: 'ok', refresh: vi.fn(), fetchedAt: 1, error: null, stop() {} } };
});

const A = 'terminal:ses_a' as SlotId;
const B = 'terminal:ses_b' as SlotId;
let app: ReturnType<typeof mount> | null = null;
const settle = async (): Promise<void> => { await tick(); for (let i = 0; i < 30; i += 1) await Promise.resolve(); flushSync(); };

beforeEach(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe(): void {} unobserve(): void {} disconnect(): void {} };
  const g = globalThis as Record<string, unknown>;
  g.TerminalSizeVote = { setTabHidden: () => {} };
  g.TerminalViewerFocus = { setReading: () => {}, recompute: () => {} };
  resetTabCache();
  resetSessionFaces();
  resetPaneFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: (() => {}) as never });
});
afterEach(async () => {
  if (app) await unmount(app);
  app = null;
  inputFocus.forget(A);
  inputFocus.forget(B);
  resetTabCache();
  document.body.replaceChildren();
  localStorage.clear();
});

async function draw(): Promise<HTMLElement> {
  const target = document.createElement('div');
  document.body.appendChild(target);
  setGroups(terminalLayout, { [A]: { tabs: [A, B] } });
  app = mount(TabbedFrame, { target, props: { slot: A } });
  await settle();
  return target;
}
const tab = (root: HTMLElement, slot: string): HTMLButtonElement => root.querySelector<HTMLButtonElement>(`[data-tab="${slot}"]`)!;

test('moving to a tab whose pane is on the chat tells that pane (the owner arrived) and focuses no terminal', async () => {
  setPaneFace(8, 'chat');
  const told: string[] = [];
  const stop = onOwnerFlip(8, (face) => { told.push(face); });
  const root = await draw();
  tab(root, B).click();
  await settle();
  stop();
  expect(told).toEqual(['chat']);
  expect(document.activeElement?.tagName).not.toBe('TEXTAREA');
});

test('moving to a tab on the terminal focuses its terminal as before and tells no face', async () => {
  setPaneFace(8, 'chat');
  const told: string[] = [];
  const stop = onOwnerFlip(7, (face) => { told.push(face); });
  const stopB = onOwnerFlip(8, (face) => { told.push(`b:${face}`); });
  const root = await draw();
  tab(root, B).click();
  await settle();
  tab(root, A).click();
  await settle();
  stop();
  stopB();
  expect(told).toEqual(['b:chat']);
  expect((document.activeElement as HTMLElement | null)?.dataset.slot).toBe(A);
});

/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

import TabbedFrame from '../../shell/fixtures/TabbedFrame.svelte';
import { terminalLayout } from '../../engine/layout.svelte';
import { resetTabCache, setGroups } from '../../engine/tab-groups.svelte';
import { widgetTabId } from '../../engine/widget-tabs';
import { inputFocus } from '../../lib/input-focus.svelte';
import type { SlotId } from '../../engine/types';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';
import { popOutFor } from '../../../lib/zone-shell/pop-out';

installPopoverPolyfill();

vi.mock('../../../lib/zone-shell/pop-out', () => ({ popOutFor: vi.fn(() => null) }));
vi.mock('../terminal-live/client', () => ({ startLiveTerminal: () => null }));
vi.mock('../terminal-live/actions', () => ({
  registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false,
}));
vi.mock('../terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));
vi.mock('../registry', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../registry')>();
  const Stub = (await import('./fixtures/StubWidgetCell.svelte')).default;
  return { ...actual, entryFor: (slot: string) => ({ ...(actual.entryFor(slot as never) ?? {}), component: Stub }) };
});
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>();
  return { ...actual, sessions: { data: [], status: 'ok', refresh: vi.fn(), fetchedAt: 1, error: null, stop() {} } };
});

const A = 'terminal:ses_a' as SlotId;
const OTHER = 'terminal:ses_other' as SlotId;
const NOTES = widgetTabId('core.notes');
let app: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class {
    observe(): void {} unobserve(): void {} disconnect(): void {}
  };
  resetTabCache();
  terminalLayout.add('terminal', 'ses_a');
  terminalLayout.add('terminal', 'ses_other');
});

afterEach(async () => {
  if (app) await unmount(app);
  app = null;
  inputFocus.forget(A);
  inputFocus.forget(OTHER);
  terminalLayout.remove(A);
  terminalLayout.remove(OTHER);
  resetTabCache();
  document.body.replaceChildren();
  localStorage.clear();
});

function drawNotesTab(): HTMLElement {
  setGroups(terminalLayout, { [A]: { tabs: [A, NOTES] } });
  const target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(TabbedFrame, { target, props: { slot: A } });
  flushSync();
  (target.querySelector(`[data-tab="${NOTES}"]`) as HTMLButtonElement).click();
  flushSync();
  return target;
}

const scopeOf = (root: HTMLElement): string | null =>
  root.querySelector(`[data-tab-pane="${NOTES}"] [data-stub-widget]`)?.getAttribute('data-scope-session') ?? null;

test('the widget tab is about its own component terminal while another component holds the selection', () => {
  inputFocus.select(OTHER);
  const root = drawNotesTab();
  expect(scopeOf(root)).toBe('ses_a');
});

test('selecting a terminal in another component later does not move the widget tab', () => {
  const root = drawNotesTab();
  inputFocus.select(OTHER);
  flushSync();
  expect(scopeOf(root)).toBe('ses_a');
});

test('a component with NO terminal follows the page selected session, as before this work', () => {
  inputFocus.select(OTHER);
  setGroups(terminalLayout, { [A]: { tabs: [NOTES] } });
  const target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(TabbedFrame, { target, props: { slot: A } });
  flushSync();
  (target.querySelector(`[data-tab="${NOTES}"]`) as HTMLButtonElement).click();
  flushSync();
  expect(scopeOf(target)).toBe('ses_other');
  inputFocus.select(A);
  flushSync();
  expect(scopeOf(target)).toBe('ses_a');
});

test("the tab's menu is about the tab's own session, so a pop-out taken from it names what the body shows", () => {
  inputFocus.select(OTHER);
  const root = drawNotesTab();
  vi.mocked(popOutFor).mockClear();
  (root.querySelector(`[data-tab="${NOTES}"]`) as HTMLElement).dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 40, clientY: 10 }));
  flushSync();
  const calls = vi.mocked(popOutFor).mock.calls;
  expect(calls.length).toBeGreaterThan(0);
  expect(calls.at(-1)![3]?.sessionId).toBe('ses_a');
});

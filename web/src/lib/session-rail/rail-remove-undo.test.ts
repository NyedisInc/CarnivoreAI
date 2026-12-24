/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync } from 'svelte';

vi.mock('../../opscenter/api', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>();
  return { ...real, sessions: { data: [] }, primarySessionId: () => 'ses_1' };
});
vi.mock('../../opscenter/lib/active-terminal', () => ({ activeTerminalSessionId: () => 'ses_1', activeTerminalSlot: () => 'terminal:@primary' }));
vi.mock('../../opscenter/cells/registry', async () => {
  const { ScopeProbe } = await import('./test-support.svelte');
  return { entryFor: () => ({ component: ScopeProbe }) };
});

import { closeToast } from '../widgets-page/undo-toast';
import { layoutEditor } from '../../opscenter/layout-editor/editor.svelte';
import { RAIL_FIELD } from './rail-model';
import { follow, keyIn, keysIn, mountRails, unmountRails, written } from './rail-test-harness';

interface Card { id: string; title: string; action_label?: string; on_action?: () => void }
const cards = new Map<string, Card>();
const STORED = { v: 2, ratio: 0.694, sections: [{ items: [{ widget: 'core.notes', view: 'all', options: { show_header: true } }, { widget: 'core.files' }] }, { items: [{ widget: 'core.changes' }] }] };

beforeEach(() => {
  vi.stubGlobal('ToastManager', { add: (card: Card) => void cards.set(card.id, card), dismiss: (id: string) => void cards.delete(id) });
  mountRails();
  const bridge = (globalThis as unknown as { PreferenceBridge: { read: (field: string) => unknown } }).PreferenceBridge;
  bridge.read = (field) => (field === RAIL_FIELD ? STORED : null);
  follow(RAIL_FIELD, STORED);
});
afterEach(() => {
  closeToast();
  cards.clear();
  layoutEditor.active = false;
  unmountRails();
  vi.unstubAllGlobals();
});

async function card(): Promise<Card> {
  await vi.waitFor(() => expect(cards.size).toBe(1));
  return [...cards.values()][0]!;
}

test("the panel's close x takes the widget out and its undo writes back exactly what was there", async () => {
  keyIn('side', 'core.notes').click();
  flushSync();
  document.querySelector<HTMLElement>('[data-rail-slideout] [data-head-close]')!.click();
  const shown = await card();
  flushSync();
  expect(keysIn('side')).toEqual(['core.files', 'core.changes']);
  expect(shown.action_label).toBeTruthy();
  written.length = 0;
  shown.on_action!();
  await vi.waitFor(() => expect(written).toEqual([{ field: RAIL_FIELD, value: STORED }]));
});

test('delete on a key in edit layout offers the same undo', async () => {
  layoutEditor.active = true;
  flushSync();
  keyIn('side', 'core.files').dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true, cancelable: true }));
  expect((await card()).action_label).toBeTruthy();
  flushSync();
  expect(keysIn('side')).toEqual(['core.notes', 'core.changes']);
});

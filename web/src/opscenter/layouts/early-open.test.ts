/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

const listing = vi.hoisted(() => ({ data: null as unknown[] | null, status: 'loading', land: (): void => undefined, refresh: (): Promise<void> => Promise.resolve() }));
vi.mock('../api/sessions.svelte', () => ({ sessions: listing }));
vi.mock('../api/host', async (actual) => ({
  ...(await actual<typeof import('../api/host')>()), primarySessionId: () => '', primaryTmuxName: () => '', primaryTmuxEpoch: () => null,
}));
vi.mock('../cells/terminal-live/client', () => ({ withScrollback: async (row: unknown) => row }));
const modal = vi.hoisted(() => ({ opened: 0 }));
vi.mock('../../lib/modal', () => ({ openModal: async () => { modal.opened += 1; return false; } }));
const LAYOUT = {
  layout_uuid: 'L1', name: 'api + web', position: 0, revision: 1, source_key: null, created_at: '', updated_at: '',
  members: [{ session_row_id: 2, session_uuid: 'u2', position: 1 }, { session_row_id: 1, session_uuid: 'u1', position: 0 }],
  shape: {
    layout: { v: 6, rows: [{ id: 'r1', kind: 'flex', size: 1, slots: [{ id: 'terminal:row:1', fr: 0.5 }, { id: 'terminal:row:2', fr: 0.5 }] }], hidden: [], heroCollapsed: false, collapsed: [] },
    groups: {},
  },
};
vi.mock('./api', async (actual) => ({
  ...(await actual<typeof import('./api')>()), listLayouts: async () => ({ status: 'ok', layouts: [LAYOUT], detail: null }), renewActive: async () => ({}),
}));

import { shownRows, waitedRow } from '../api/confirmed-rows.svelte';
import type { SessionInfo } from '../api/types';
import { bindPrimary } from '../engine/primary-bind';
import { terminalLayout } from '../engine/layout.svelte';
import { layoutActive, layoutMode } from './mode.svelte';
import { openFromUrl } from './page.svelte';

const win = globalThis as unknown as Record<string, unknown>;
const row = (id: number, name: string, patch: object = {}): SessionInfo =>
  ({ session: { id: `s-${name}` }, session_row_id: id, label: name, tmux_session: `cloude_${name}`, activity_status: 'working', ...patch }) as unknown as SessionInfo;
let served: Record<string, () => Promise<unknown>>;
let generation = 0;
const entered: string[] = [];
const known = (): unknown[] => (shownRows() ?? []).map((one) => one.session_row_id).sort();
const settle = (): Promise<unknown> => vi.advanceTimersByTimeAsync(5);

beforeEach(() => {
  vi.useFakeTimers();
  const answered = new Promise<void>((resolve) => { listing.land = resolve; });
  Object.assign(listing, { data: null, status: 'loading', refresh: () => answered });
  served = { 's-api': async () => row(1, 'api'), 's-web': async () => row(2, 'web') };
  entered.length = 0;
  modal.opened = 0;
  win.NavigationGeneration = { begin: () => ++generation, current: () => generation, keep: (token: number) => token === generation };
  win.App = { currentScreen: null, showLaunchpad: () => undefined, returnToExistingTerminal: (one: SessionInfo) => entered.push(one.session.id) };
  win.ListingPush = { provisionalRows: async () => [row(1, 'api', { provisional: true }), row(2, 'web', { provisional: true })] };
  win.API = { getSession: (id: string) => served[id]?.() ?? Promise.reject(new Error('No active session')) };
});
afterEach(() => {
  generation += 1;
  bindPrimary(terminalLayout, 's-z', 'cloude_z', null);
  terminalLayout.bindSession('');
  vi.useRealTimers();
});

test('the members the server confirms open without the list, the first in member order on the page', async () => {
  void openFromUrl('L1');
  await settle();
  expect(entered).toEqual(['s-api']);
  expect(layoutMode.anchorRowId).toBe(1);
  expect(known()).toEqual([1, 2]);
  expect(shownRows()?.every((one) => one.activity_status === 'unknown')).toBe(true);
  listing.data = [row(1, 'api')];
  expect(known()).toEqual([1]);
});

test.each([
  ['it ended', () => Promise.reject(new Error('No active session'))],
  ['the id is another agent now', async () => row(9, 'api')],
  ['its process is gone', async () => row(1, 'api', { activity_status: 'dead' })],
])('a member the server does not confirm (%s) waits, and the next one carries the page', async (_why, answer) => {
  served['s-api'] = answer;
  void openFromUrl('L1');
  await settle();
  expect(entered).toEqual(['s-web']);
  expect(known()).toEqual([2]);
  expect(layoutMode.members).toHaveLength(2);
  expect(waitedRow(1)?.label).toBe('api');
});

test('none confirmed: nothing opens and nothing is called gone until the live list, which decides', async () => {
  served = {};
  void openFromUrl('L1');
  await settle();
  expect([entered.length, modal.opened, layoutActive()]).toEqual([0, 0, false]);
  Object.assign(listing, { data: [row(2, 'web')], status: 'ok' });
  listing.land();
  await settle();
  expect(entered).toEqual(['s-web']);
});

test('a member that never answers does not outlast the live list', async () => {
  served['s-api'] = () => new Promise(() => undefined);
  void openFromUrl('L1');
  await settle();
  expect(entered).toEqual([]);
  Object.assign(listing, { data: [row(1, 'api'), row(2, 'web')], status: 'ok' });
  listing.land();
  await settle();
  expect(entered).toEqual(['s-api']);
});

test('the owner went elsewhere while the members were asked: the Layout opens nothing', async () => {
  served['s-api'] = async () => { generation += 1; return row(1, 'api'); };
  void openFromUrl('L1');
  await settle();
  expect([entered.length, layoutActive()]).toEqual([0, false]);
});

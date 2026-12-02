/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import type { BoardListRow } from './board-model';

const api = vi.hoisted(() => ({ fetchBoards: vi.fn(), openRound: vi.fn(async () => {}) }));
const tm = vi.hoisted(() => ({ follower: null as null | { touches: (d: unknown) => boolean; refresh: () => void } }));
vi.mock('../sdk/task-manager-delta', async (orig) => ({
  ...(await orig<typeof import('../sdk/task-manager-delta')>()),
  followTaskManagerDelta: (f: NonNullable<typeof tm.follower>) => { tm.follower = f; return () => {}; },
}));
vi.mock('./board-api', () => api);
vi.mock('../../lib/resource-push/boot', () => ({ resourcePush: () => ({ pushOrPoll: () => () => {}, onChange: () => () => {}, isLive: () => true }) }));
vi.mock('../../lib/browser/pages.svelte', () => ({ openPages: { data: [{ id: 'p1', key: 'app:/static/popout.html?tab=reviewboard&board=20261127-waiting', frame: 'app', title: 'x', opened_at: 1, src: null }] } }));

import ReviewBoardsBody from './ReviewBoardsBody.svelte';

let app: ReturnType<typeof mount> | null = null;
const row = (slug: string, project: string | null, state: string, last: string): BoardListRow => ({ slug, status: 'ok', title: slug, revisions: 3, rounds: 2, state, last_activity: last, project, task: { item_id: 55, computer: 'm' } });
const ROWS = [
  row('20261127-waiting', '9001', 'your_turn', '2026-11-27T10:00:00Z'),
  row('20261001-done', '9001', 'closed', '2026-10-01T10:00:00Z'),
  row('20260901-lonely', null, 'closed', '2026-09-01T10:00:00Z'),
  { ...row('20260801-broken', '9002', 'empty', '2026-08-01T10:00:00Z'), state: null },
];

async function settle(): Promise<void> {
  for (let i = 0; i < 5; i += 1) {
    await Promise.resolve();
    await tick();
    flushSync();
  }
}
const q = (sel: string): HTMLElement | null => document.querySelector(sel);

beforeEach(async () => {
  api.fetchBoards.mockResolvedValue({ boards: ROWS });
  app = mount(ReviewBoardsBody, { target: document.body });
  await settle();
});
afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('the review boards slide-out', () => {
  it('groups by project, naming an unknown project by its key, and keeps the no-project group last', () => {
    const keys = [...document.querySelectorAll('[data-board-group]')].map((el) => el.getAttribute('data-board-group'));
    expect(keys).toEqual(['9001', '9002', '']);
    expect(q('[data-board-group="9001"] .rb-bl-name')!.textContent).toBe('9001');
  });

  it('folds the closed boards by default and opens them from the closed (n) fold', async () => {
    expect(q('[data-board-list-row="20261001-done"]')).toBeNull();
    expect(q('[data-board-closed-toggle="9001"]')!.textContent).toContain('closed (1)');
    q('[data-board-closed-toggle="9001"]')!.click();
    await settle();
    expect(q('[data-board-list-row="20261001-done"]')).not.toBeNull();
  });

  it('shows only the state word and an open tag on a row that has a page row open', () => {
    const waiting = q('[data-board-list-row="20261127-waiting"]')!;
    expect(waiting.querySelector('.rb-bl-word')!.textContent).toBe('your turn');
    expect(waiting.querySelector('[data-board-open-tag]')).not.toBeNull();
    expect(waiting.textContent).not.toMatch(/rev|round|ago/);
  });

  it('opens the board as a page row on a press', async () => {
    q('[data-board-list-open="20261127-waiting"]')!.click();
    await settle();
    expect(api.openRound).toHaveBeenCalledWith({ slug: '20261127-waiting' });
  });

  it('says unreadable for a board with no state, in its own word', () => {
    const broken = q('[data-board-list-row="20260801-broken"]')!;
    expect(broken.querySelector('.rb-bl-word')!.textContent).toBe('unreadable');
    expect(broken.getAttribute('data-state')).toBe('unreadable');
  });

  it('says loading boards (plural) while the first read is out', async () => {
    if (app) unmount(app);
    document.body.innerHTML = '';
    api.fetchBoards.mockReturnValue(new Promise(() => {}));
    app = mount(ReviewBoardsBody, { target: document.body });
    await settle();
    expect(document.body.textContent).toContain('loading boards');
  });

  it('re-reads when a Task Manager change touches a listed board task, and only then', async () => {
    api.fetchBoards.mockClear();
    const delta = (id: number): unknown => ({ seq: 1, epoch: 'e', lists: [{ list: '9001', items: [{ id, list: '9001', state: 'done' }], deleted: [] }] });
    expect(tm.follower!.touches(delta(77))).toBe(false);
    expect(tm.follower!.touches(delta(55))).toBe(true);
    tm.follower!.refresh();
    await settle();
    expect(api.fetchBoards).toHaveBeenCalledTimes(1);
  });

  it('filters by title', async () => {
    const input = document.querySelector('input')!; // the filter box
    input.value = 'zzz';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await settle();
    expect(q('[data-board-list-empty]')).not.toBeNull();
  });
  it('turns every fold chevron the way the shared rule reads it, open and after a press', async () => {
    const TURNED = '[aria-expanded="true"] > .session-sidebar-group__gutter > .session-sidebar-group__chevron';
    const chevron = (sel: string): Element => q(sel)!.querySelector('.session-sidebar-group__chevron')!;
    expect(chevron('[data-board-group-toggle="9001"]').matches(TURNED)).toBe(true);
    expect(chevron('[data-board-closed-toggle="9001"]').matches(TURNED)).toBe(false);
    q('[data-board-closed-toggle="9001"]')!.click();
    await settle();
    expect(chevron('[data-board-closed-toggle="9001"]').matches(TURNED)).toBe(true);
    q('[data-board-group-toggle="9001"]')!.click();
    await settle();
    expect(chevron('[data-board-group-toggle="9001"]').matches(TURNED)).toBe(false);
  });
});

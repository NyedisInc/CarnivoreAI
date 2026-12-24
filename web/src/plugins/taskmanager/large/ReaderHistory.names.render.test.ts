/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import ReaderHistory from './ReaderHistory.svelte';
import ReaderSessions from './ReaderSessions.svelte';

vi.mock('../../../lib/listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));

const LIVE = '27979c6a-4f1b-499b-8022-b0aa5b9b91f1';
const STOPPED = 'aaaa1111-2222-3333-4444-555566667777';

let app: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  (globalThis as { ListingPush?: unknown }).ListingPush = {
    rows: (name: string) => name === 'list'
      ? [{ session_uuid: LIVE, label: 'Carnivore', session: { id: 'ses_live' } }]
      : name === 'records' ? [{ session_uuid: STOPPED, title: 'stats timing' }] : [],
    onChange: () => () => {},
  };
});
afterEach(() => {
  if (app) void unmount(app);
  app = null;
  document.body.innerHTML = '';
});

describe('session names in the large view', () => {
  test('history: a move by a live session and a write by a stopped one read as names', () => {
    app = mount(ReaderHistory, { target: document.body, props: {
      lineage: [{ id: 1, at: 2, from: 'open', to: 'review', by: LIVE }],
      actors: [{ at: 1, op: 'reply', actor_key: STOPPED, actor_session_id: 'ses_old', cross_project: false }],
    } });
    flushSync();
    const text = document.body.textContent ?? '';
    expect(text).not.toContain(LIVE);
    expect(text).not.toContain(STOPPED);
    expect(text).toContain('stats timing (closed)');
  });

  test('sessions: a stopped writer reads as its title marked closed, not a bare "not running"', () => {
    app = mount(ReaderSessions, { target: document.body, props: {
      item: { thread: [], owner_session_key: STOPPED },
      actors: [{ at: 1, op: 'reply', actor_key: STOPPED, actor_session_id: 'ses_old', cross_project: false }],
    } });
    flushSync();
    expect(document.body.textContent).toContain('stats timing (closed)');
  });
});

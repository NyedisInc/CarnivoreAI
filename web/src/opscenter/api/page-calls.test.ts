import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const script = (name: string): string => readFileSync(resolve(__dirname, '../../../../client/js', name), 'utf8');
const [SHARER, EVENTS] = [script('boot-fetch-dedupe.js'), script('app-events.js')];

let sent: string[] = [];
let answer: (path: string) => unknown = () => ({});
let delay: (path: string) => number = () => 10;

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  sent = [];
  answer = () => ({});
  delay = () => 10;
  const held = new Map([['claude_tunnel_token', 'an-access-token']]);
  vi.stubGlobal('localStorage', { getItem: (k: string) => held.get(k) ?? null, setItem: (k: string, v: string) => void held.set(k, v), removeItem: (k: string) => void held.delete(k) });
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = url.replace(/^.*\/api\/v1/, '');
    sent.push(`${init.method ?? 'GET'} ${path}`);
    const body = JSON.stringify(answer(path));
    await new Promise((done) => setTimeout(done, delay(path)));
    return new Response(body, { status: 200 });
  }));
  new Function('window', SHARER)(globalThis);
  new Function('window', EVENTS)(globalThis);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete (globalThis as { BootFetchDedupe?: unknown }).BootFetchDedupe;
  delete (globalThis as { ResourcePush?: unknown }).ResourcePush;
  delete (globalThis as { AppEvents?: unknown }).AppEvents;
});

const frame = (value: Record<string, unknown>): void => void (globalThis as never as { AppEvents: { handleFrame(f: unknown): boolean } }).AppEvents.handleFrame(value);
const notice = (topic: string, age_ms: number): Record<string, unknown> => ({ type: 'resources.changed', topics: [topic], age_ms });

async function load() {
  const poll = await import('./poll.svelte');
  const { authFetch } = await import('./auth.svelte');
  const { resourcePush } = await import('../../lib/resource-push/boot');
  return { ...poll, authFetch, store: resourcePush().store };
}

const settle = (): Promise<unknown> => vi.advanceTimersByTimeAsync(11);

describe('a resource on a loading page', () => {
  it('takes the shared answer on the hello, and a new one on a frame that names it, also when the frame lands during a read', async () => {
    const { resource, authFetch } = await load();
    let version = 1;
    answer = () => ({ version });
    const items = resource(() => authFetch<{ version: number }>('/catalog/items'), { intervalMs: 5000, name: 'items', topics: ['catalog'] });
    await settle();
    frame({ type: 'events.hello', resource_topics: ['catalog'], recent: [] });
    await settle();
    expect(sent).toEqual(['GET /catalog/items']); // from the first

    version = 2;
    frame({ type: 'resources.changed', topics: ['catalog'] });
    await vi.advanceTimersByTimeAsync(5);
    version = 3;
    frame({ type: 'resources.changed', topics: ['catalog'] });
    await settle();
    await settle();
    expect(items.data).toEqual({ version: 3 });
    expect(sent).toHaveLength(3);
    items.stop();
  });

  it('sends nothing for an onDemand store until a surface that draws it asks, then follows its topic', async () => {
    const { resource, restartAll, authFetch, store, listPollers } = await load();
    const holds = resource(() => authFetch('/argent/holds'), { intervalMs: 5000, name: 'holds', topics: ['argent_holds'], onDemand: true });
    store.hello({ resource_topics: ['argent_holds'] });
    store.frame({ topics: ['argent_holds'] });
    restartAll();
    await holds.refresh();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(sent).toEqual([]);
    expect(listPollers()).toEqual([]);

    void holds.refresh(true);
    await settle();
    expect(holds.status).toBe('ok');
    store.frame({ topics: ['argent_holds'] });
    await settle();
    expect(sent).toHaveLength(2);
    store.closed();
    await vi.advanceTimersByTimeAsync(5001);
    expect(sent.length).toBeGreaterThan(2);
    holds.stop();
  });
});

describe('a change the server announces', () => {
  it('is in the answer of every reader after it, at once or after a delay, and leaves the other answers shared', async () => {
    const { authFetch } = await load();
    let version = 1;
    answer = () => ({ version });
    const read = async (path: string): Promise<number> => { const got = authFetch<{ version: number }>(path); await settle(); return (await got).version; };
    const all = ['/session-groups', '/approvals', '/layouts', '/stats/settings'];
    for (const path of all) await read(path);
    await vi.advanceTimersByTimeAsync(300);

    version = 2;
    frame({ type: 'session.status', session_id: 'ses_1' });
    expect(await read('/session-groups')).toBe(2);
    expect(await read('/approvals')).toBe(1);
    frame({ type: 'resources.changed', topics: ['approvals'] });
    await vi.advanceTimersByTimeAsync(250);
    expect(await read('/approvals')).toBe(2);
    version = 3;
    frame({ type: 'sessions.changed', reason: 'groups' });
    expect(await read('/session-groups')).toBe(3);
  });

  it('before the socket opened is read again on the hello, and nothing else is', async () => {
    const { authFetch } = await load();
    const paths = ['/layouts', '/stats/settings', '/projects'];
    const asked = async (): Promise<string[]> => {
      sent = [];
      const reads = paths.map((path) => authFetch(path));
      await settle();
      await Promise.all(reads);
      return sent.map((line) => line.slice(4));
    };
    await vi.advanceTimersByTimeAsync(200);
    expect(await asked()).toEqual(paths);
    await vi.advanceTimersByTimeAsync(300);
    const quiet = [notice('projects', 5000), { type: 'session.status', age_ms: 10 }];
    frame({ type: 'events.hello', resource_topics: [], recent: [...quiet, notice('stats_feed', 200)] });
    expect(await asked()).toEqual(['/stats/settings']);
    frame({ type: 'events.hello', resource_topics: [], recent: quiet });
    expect(await asked()).toEqual([]);
    frame({ type: 'events.hello', resource_topics: [] });
    expect(await asked()).toEqual(paths);
  });

  it('while the opening statistics read is under way is on the page after the hello', async () => {
    const { analytics, refreshAnalytics } = await import('../cells/analytics/state.svelte');
    let enabled = true;
    answer = (path) => (path === '/stats/settings' ? { enabled, revision: 1 } : path === '/stats/catalog' ? { metrics: [] } : []);
    void refreshAnalytics();
    await vi.advanceTimersByTimeAsync(5);
    enabled = false;
    frame({ type: 'events.hello', resource_topics: [], recent: [{ type: 'stats.changed', age_ms: 1 }] });
    void refreshAnalytics(true);
    await settle();
    await settle();
    await settle();
    expect(analytics.enabled).toBe(false);
  });
});

describe('the statistics cards', () => {
  it('show a note that was saved while the markers were being read', async () => {
    const { annotations, createAnnotation } = await import('../cells/analytics/api');
    const hour = ['2026-12-24T09:00:05Z', '2026-12-24T10:00:05Z'] as const;
    const note = { id: 'note', occurred_at: Date.parse('2026-12-24T09:30:00Z') / 1000 };
    let saved: unknown[] = [];
    answer = (path) => (path.startsWith('/stats/events') ? { items: saved } : note);
    delay = (path) => (path.startsWith('/stats/events') ? 100 : 10);
    const before = annotations(...hour);
    await settle();
    saved = [note];
    const after = createAnnotation('note', '2026-12-24T09:30:00Z', {}).then(() => annotations(...hour));
    await vi.advanceTimersByTimeAsync(200);
    expect(await before).toEqual([]);
    expect((await after).map((marker) => marker.id)).toEqual(['note']);
  });

  it('read the markers of one window once, each keeps its own exact window, and an aborted card does not cancel the others', async () => {
    const { annotations } = await import('../cells/analytics/api');
    const at = (iso: string): number => Date.parse(iso) / 1000;
    answer = () => ({ items: [{ id: 'early', occurred_at: at('2026-12-24T09:00:10Z') }, { id: 'mid', occurred_at: at('2026-12-24T09:30:00Z') }] });
    const gone = new AbortController();
    const reads = [
      annotations('2026-12-24T09:00:05.100Z', '2026-12-24T10:00:05.100Z'),
      annotations('2026-12-24T09:00:20.300Z', '2026-12-24T10:00:20.300Z'),
      annotations('2026-12-24T09:00:05.400Z', '2026-12-24T10:00:05.400Z', gone.signal).catch(() => 'aborted'),
    ];
    gone.abort();
    await settle();
    const found = await Promise.all(reads);
    expect(sent).toEqual(['GET /stats/events?from=2026-12-24T09%3A00%3A00.000Z&to=2026-12-24T10%3A01%3A00.000Z&limit=200&cursor=0']);
    expect(found.map((one) => (Array.isArray(one) ? one.map((marker) => marker.id) : one))).toEqual([['early', 'mid'], ['mid'], 'aborted']);
  });
});

describe('the catalog nudge', () => {
  it('is sent once however many catalog surfaces open together, and again after a minute or a failure', async () => {
    const { catalog, refreshCatalogOnOpen } = await import('./catalog.svelte');
    catalog.stop();
    const nudges = (): number => sent.filter((line) => line === 'POST /catalog/refresh').length;
    void refreshCatalogOnOpen();
    void refreshCatalogOnOpen();
    await settle();
    expect(nudges()).toBe(1);
    await vi.advanceTimersByTimeAsync(60_000);
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError('offline'));
    await refreshCatalogOnOpen();
    void refreshCatalogOnOpen();
    await settle();
    expect(nudges()).toBe(2);
  });
});

describe('the pushed listing', () => {
  it('is waited for while its snapshot is on its way, but only briefly, and not at all when none is', async () => {
    const { ListingStore, LANDING_MS } = await import('../../lib/listing-push/store');
    let land!: (snap: unknown) => void;
    const store = new ListingStore({ fetchSnapshot: () => new Promise((done) => { land = done as never; }) });
    const waited = async (): Promise<number> => { const from = Date.now(); await store.landing(); return Date.now() - from; };
    expect(await waited()).toBe(0);
    void store.resync();
    const slow = waited();
    await vi.advanceTimersByTimeAsync(LANDING_MS);
    expect(await slow).toBe(LANDING_MS);
    const quick = waited();
    land({ stream: 's', seq: 1, collections: {} });
    expect(await quick).toBe(0);
    expect(store.isLive()).toBe(true);
  });
});

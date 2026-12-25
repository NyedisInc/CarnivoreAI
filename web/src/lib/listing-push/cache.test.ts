import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearDataCache, readCached, setCacheBackend, writeCached, type CacheBackend } from '../data-cache/cache';
import { LISTING_CACHE_KEY, hydrateAndPersist } from './cache';
import { ListingStore, PROVISIONAL_CLOSED_MS, PROVISIONAL_WINDOW_MS, type Snapshot } from './store';

function token(sub: string): string {
    const body = btoa(JSON.stringify({ sub })).replace(/=+$/, '');
    return `h.${body}.s`;
}

function memoryBackend(): CacheBackend & { map: Map<string, unknown> } {
    const map = new Map<string, unknown>();
    return {
        map,
        get: async (key) => map.get(key),
        put: async (key, value) => { map.set(key, value); },
        clear: async () => { map.clear(); },
    };
}

function snapshot(status: string, name: string): Snapshot {
    return {
        stream: 's1', seq: 1,
        collections: {
            list: {
                rows: [{ session: { id: 'ses_1', name }, activity_status: status, status_source: 'registry', unread: true, startup_gate: 'open' }],
                ok: true, status: null, detail: null, meta: {},
            },
        },
    };
}

let backend: ReturnType<typeof memoryBackend>;
let sub = 'alice';

beforeEach(() => {
    backend = memoryBackend();
    setCacheBackend(backend);
    sub = 'alice';
    vi.stubGlobal('localStorage', { getItem: () => token(sub) });
    vi.stubGlobal('location', { origin: 'https://mini.local:8000' });
});
afterEach(() => {
    vi.useRealTimers();
    setCacheBackend(null);
    vi.unstubAllGlobals();
});

describe('listing first paint from the browser cache', () => {
    it('paints the cached listing before the network answers, then the live answer replaces it', async () => {
        await writeCached(LISTING_CACHE_KEY, snapshot('working', 'saved name'));

        let answer!: (s: Snapshot) => void;
        const network = new Promise<Snapshot>((resolve) => { answer = resolve; });
        const store = new ListingStore({ fetchSnapshot: () => network });
        await hydrateAndPersist(store);

        expect(store.isLive()).toBe(false);
        expect(store.rows('list')).toBeNull();
        const painted = store.provisionalRows<Record<string, unknown>>('list');
        expect(painted).toHaveLength(1);
        expect(painted![0]).toMatchObject({
            provisional: true, activity_status: 'unknown', status_source: 'none', unread: null, startup_gate: null,
        });
        expect((painted![0]!.session as { name: string }).name).toBe('saved name');

        const resync = store.hello();
        answer(snapshot('idle', 'live name'));
        await resync;
        const live = store.rows<Record<string, unknown>>('list')!;
        expect(live[0]).toMatchObject({ activity_status: 'idle', status_source: 'registry' });
        expect(live[0]!.provisional).toBeUndefined();
        expect(store.provisionalRows('list')).toBeNull();
    });

    it('carries no warning from the save, and a saved list of nothing is not offered', async () => {
        const saved = snapshot('working', 'saved name');
        Object.assign(saved.collections.list!.rows[0]!, { usage_limit: { until: 1 }, stuck: { since: 1 }, agent_family: 'claude' });
        await writeCached(LISTING_CACHE_KEY, saved);
        const store = new ListingStore({ fetchSnapshot: () => new Promise(() => undefined) });
        await hydrateAndPersist(store);
        expect(store.provisionalRows('list')![0]).toMatchObject({ usage_limit: null, stuck: null, agent_family: 'claude' });
        saved.collections.list!.rows = [];
        await writeCached(LISTING_CACHE_KEY, saved);
        const none = new ListingStore({ fetchSnapshot: () => new Promise(() => undefined) });
        await hydrateAndPersist(none);
        expect(none.provisionalRows('list')).toBeNull();
    });

    async function savedStore(network: Promise<Snapshot>): Promise<ListingStore> {
        const saved = snapshot('working', 'saved name');
        saved.collections.companions = { ...saved.collections.list!, rows: [{ session: { id: 'ses_2' }, activity_status: 'working' }] };
        await writeCached(LISTING_CACHE_KEY, saved);
        vi.useFakeTimers({ toFake: ['Date'] });
        const store = new ListingStore({ fetchSnapshot: () => network, setTimer: () => 0 });
        await hydrateAndPersist(store);
        return store;
    }

    it('keeps the saved rows for as long as the first live list takes, for a late reader too', async () => {
        let answer!: (s: Snapshot) => void;
        const store = await savedStore(new Promise<Snapshot>((resolve) => { answer = resolve; }));
        const reading = store.hello();
        vi.setSystemTime(Date.now() + 60_000);
        expect(store.provisionalRows('list')).toHaveLength(1);
        expect(store.provisionalRows('companions')![0]).toMatchObject({ provisional: true, activity_status: 'unknown' });
        answer(snapshot('idle', 'live name'));
        await reading;
        expect(store.provisionalRows('list')).toBeNull();
        expect(store.rows('list')).toHaveLength(1);
    });

    it('sends readers to their own routes when no live list is coming, and never offers saved rows again after that', async () => {
        const silent = await savedStore(new Promise<Snapshot>(() => undefined));
        vi.setSystemTime(Date.now() + PROVISIONAL_WINDOW_MS + 1);
        expect(silent.provisionalRows('list')).toBeNull();
        void silent.hello();
        expect(silent.provisionalRows('list')).toBeNull();
        const closed = await savedStore(new Promise<Snapshot>(() => undefined));
        closed.closed();
        expect(closed.provisionalRows('list')).toHaveLength(1);
        vi.setSystemTime(Date.now() + PROVISIONAL_CLOSED_MS + 1);
        expect(closed.provisionalRows('list')).toBeNull();
        vi.spyOn(console, 'warn').mockImplementation(() => undefined);
        const failed = await savedStore(Promise.reject(new Error('503')));
        await failed.hello();
        expect(failed.provisionalRows('list')).toBeNull();
    });

    it('never shows another identity the copy, and sign-out clears it', async () => {
        await writeCached(LISTING_CACHE_KEY, snapshot('working', 'alice list'));
        sub = 'bob';
        expect(await readCached(LISTING_CACHE_KEY)).toBeNull();
        sub = 'alice';
        expect(await readCached(LISTING_CACHE_KEY)).not.toBeNull();
        await clearDataCache();
        expect(await readCached(LISTING_CACHE_KEY)).toBeNull();
    });

    it('works normally when the cache is unusable', async () => {
        const broken: CacheBackend = {
            get: async () => { throw new Error('boom'); },
            put: async () => { throw new Error('boom'); },
            clear: async () => { throw new Error('boom'); },
        };
        setCacheBackend(broken);
        vi.spyOn(console, 'warn').mockImplementation(() => undefined);
        const store = new ListingStore({ fetchSnapshot: async () => snapshot('idle', 'live') });
        await hydrateAndPersist(store);
        expect(store.provisionalRows('list')).toBeNull();
        await store.hello();
        expect(store.rows('list')).toHaveLength(1);
        expect(await writeCached('x', { a: 1 })).toBe(false);
    });
});

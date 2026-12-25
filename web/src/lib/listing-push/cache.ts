import { readCached, throttledWriter, type ThrottledWriter } from '../data-cache/cache';
import type { ListingStore, Snapshot } from './store';

export const LISTING_CACHE_KEY = 'listing';

export const HYDRATE_WAIT_MS = 2000;

export function hydrateAndPersist(store: ListingStore): Promise<void> {
    const writer: ThrottledWriter = throttledWriter<Snapshot>(LISTING_CACHE_KEY, () => store.snapshot());
    const read = readCached<Snapshot>(LISTING_CACHE_KEY).then((snap) => store.hydrate(snap));
    const give = new Promise<void>((resolve) => {
        setTimeout(resolve, HYDRATE_WAIT_MS);
        store.onChange(() => {
            if (!store.isLive()) return;
            writer.schedule();
            resolve();
        });
    });
    return Promise.race([read, give]);
}

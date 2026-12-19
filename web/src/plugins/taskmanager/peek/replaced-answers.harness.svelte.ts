import type { PeekItem } from './peek-feed.svelte';

export const harness = $state<{ item: PeekItem; shown: number | null }>({ item: { id: 1, thread: [] } as unknown as PeekItem, shown: null });

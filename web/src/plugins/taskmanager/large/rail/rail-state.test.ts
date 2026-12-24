// @vitest-environment jsdom
import { describe, expect, test, vi } from 'vitest';
import { PEEK_COALESCE_MS } from '../../peek/peek-feed.svelte';
import { readDelay, SLIPPED_MIN_GAP_MS } from './rail-state.svelte';

describe('slipped read pacing', () => {
  test('a read right after another waits out the gap, a quiet one only the coalescing pause', () => {
    expect(readDelay(1000, 0)).toBe(SLIPPED_MIN_GAP_MS - 1000);
    expect(readDelay(SLIPPED_MIN_GAP_MS + 10, 0)).toBe(PEEK_COALESCE_MS);
    expect(readDelay(0, Number.NEGATIVE_INFINITY)).toBe(PEEK_COALESCE_MS);
  });
});

describe('the rail view is remembered per device', () => {
  test('a stored view comes back, junk falls back to session', async () => {
    const { loadRailView, saveRailView, RAIL_VIEW_KEY } = await import('./rail-state.svelte');
    saveRailView('state');
    expect(loadRailView()).toBe('state');
    localStorage.setItem(RAIL_VIEW_KEY, 'bogus');
    expect(loadRailView()).toBe('session');
  });
});

describe('the rail folds are remembered per device (item 2974)', () => {
  test('a fold shut in one window is still shut when the rail loads again', async () => {
    localStorage.clear();
    vi.resetModules();
    const first = await import('./rail-state.svelte');
    first.toggleFold('p:18');
    vi.resetModules();
    const second = await import('./rail-state.svelte');
    expect(second.rail.folded).toEqual(['p:18']);
    second.toggleFold('p:18');
    vi.resetModules();
    expect((await import('./rail-state.svelte')).rail.folded).toEqual([]);
  });

  test('a damaged stored value opens every fold', async () => {
    localStorage.setItem('carnivore.taskmanager.large.folded', '{not json');
    vi.resetModules();
    expect((await import('./rail-state.svelte')).rail.folded).toEqual([]);
  });
});

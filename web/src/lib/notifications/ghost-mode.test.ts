/** @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ghostMode, refreshGhostMode, resolveGhostMode, saveGhostMode, storedFor } from './ghost-mode.svelte';

afterEach(() => {
    delete (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge;
});

describe('the ghost mode setting', () => {
    it('keeps the old boolean meaning and adds helpers only beside an explicit false', () => {
        expect(resolveGhostMode(undefined, undefined)).toBe('all');
        expect(resolveGhostMode(true, true)).toBe('all');
        expect(resolveGhostMode(null, true)).toBe('all');
        expect(resolveGhostMode(false, undefined)).toBe('off');
        expect(resolveGhostMode(false, false)).toBe('off');
        expect(resolveGhostMode(false, true)).toBe('helpers');
    });

    it('stores each choice so an older build reading only the boolean falls back to off for helpers', () => {
        expect(storedFor('all')).toEqual({ mute: true, quiet: false });
        expect(storedFor('off')).toEqual({ mute: false, quiet: false });
        expect(storedFor('helpers')).toEqual({ mute: false, quiet: true });
    });

    it('reads both fields from the preference bridge', () => {
        const values: Record<string, unknown> = { mute_agent_spawned_sessions: false, quiet_agent_helpers_only: true };
        (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge = { read: (f: string) => values[f] };
        expect(refreshGhostMode()).toBe('helpers');
        expect(ghostMode.mode).toBe('helpers');
    });

    it('saves a choice as ONE write of both fields and reports a refusal', async () => {
        const writeMany = vi.fn().mockResolvedValue({ status: 'committed' });
        (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge = { read: () => undefined, writeMany };
        expect(await saveGhostMode('helpers')).toBeNull();
        expect(writeMany).toHaveBeenCalledTimes(1);
        expect(writeMany.mock.calls[0]![0].map((e: { field: string; value: unknown }) => [e.field, e.value])).toEqual([
            ['mute_agent_spawned_sessions', false],
            ['quiet_agent_helpers_only', true],
        ]);
        writeMany.mockResolvedValue({ status: 'failed', detail: 'no' });
        expect(await saveGhostMode('all')).toBe('no');
    });
});

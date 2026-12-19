/** @vitest-environment jsdom */
import { afterEach, expect, test } from 'vitest';
import { OPTIONAL_ALERTS_FIELD, optionalAlerts, refreshOptionalAlerts, saveOptionalAlerts } from './optional-alerts.svelte';

type Written = { field: string; value: unknown };

function bridgeWith(stored: unknown, status = 'committed'): Written[] {
    const written: Written[] = [];
    (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge = {
        read: (_f: string, local: () => unknown) => (stored === undefined ? local() : stored),
        write: async (field: string, value: unknown) => { written.push({ field, value }); return { status }; },
        follow: () => () => {},
    };
    return written;
}

afterEach(() => { delete (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge; optionalAlerts.on = false; });

test('absent, wrong-typed or no bridge reads as off', () => {
    expect(refreshOptionalAlerts()).toBe(false);
    bridgeWith(undefined);
    expect(refreshOptionalAlerts()).toBe(false);
    bridgeWith('yes');
    expect(refreshOptionalAlerts()).toBe(false);
    bridgeWith(1);
    expect(refreshOptionalAlerts()).toBe(false);
});

test('only a stored true reads as on', () => {
    bridgeWith(true);
    expect(refreshOptionalAlerts()).toBe(true);
    expect(optionalAlerts.on).toBe(true);
});

test('saving writes the one field and reports null when saved', async () => {
    const written = bridgeWith(undefined);
    expect(await saveOptionalAlerts(true)).toBeNull();
    expect(written).toEqual([{ field: OPTIONAL_ALERTS_FIELD, value: true }]);
    expect(OPTIONAL_ALERTS_FIELD).toBe('optional_alerts');
});

test('a refused save comes back as its reason', async () => {
    bridgeWith(undefined, 'refused');
    expect(await saveOptionalAlerts(true)).not.toBeNull();
});

import { expect, test } from 'vitest';
import { SettingsDoc, type SettingsDocApi, type SettingsSummary } from './settings-doc.svelte';

function gate<T>(): { promise: Promise<T>; resolve: (v: T) => void } {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => { resolve = r; });
    return { promise, resolve };
}

function api(over: Partial<SettingsDocApi> = {}): SettingsDocApi {
    return {
        get: () => Promise.resolve({} as SettingsSummary),
        patch: () => Promise.resolve({} as SettingsSummary),
        saveMinutes: () => Promise.resolve(true),
        minutes: () => ({ value: 30, min: 1, max: 999 }),
        ...over,
    };
}

test('a value edited while its write is in flight is kept, then written by the next commit', async () => {
    const held = gate<SettingsSummary>();
    const heldSecond = gate<SettingsSummary>();
    const sent: unknown[] = [];
    const doc = new SettingsDoc(api({
        patch: (body) => {
            sent.push(body);
            return sent.length === 1 ? held.promise : heldSecond.promise;
        },
    }));
    doc.setDraft('development_root', '/tmp/first');
    const first = doc.commit('development_root');
    await Promise.resolve();
    expect(sent).toHaveLength(1);
    doc.setDraft('development_root', '/tmp/second');
    const second = doc.commit('development_root');
    held.resolve({} as SettingsSummary);
    expect(await first).toBe(true);
    expect(doc.drafts['development_root']).toBe('/tmp/second');
    heldSecond.resolve({} as SettingsSummary);
    expect(await second).toBe(true);
    expect(sent).toEqual([{ workspace: { development_root: '/tmp/first' } }, { workspace: { development_root: '/tmp/second' } }]);
    expect('development_root' in doc.drafts).toBe(false);
});

test('two commits close together both land, one after the other', async () => {
    const held = gate<SettingsSummary>();
    const order: string[] = [];
    const doc = new SettingsDoc(api({
        patch: (body) => {
            order.push(JSON.stringify(body));
            return order.length === 1 ? held.promise : Promise.resolve({} as SettingsSummary);
        },
    }));
    doc.setDraft('development_root', '/a');
    doc.setDraft('default_editor', 'vim');
    const one = doc.commit('development_root');
    const two = doc.commit('default_editor');
    await Promise.resolve();
    expect(order).toHaveLength(1);
    held.resolve({} as SettingsSummary);
    expect(await Promise.all([one, two])).toEqual([true, true]);
    expect(order).toEqual([
        JSON.stringify({ workspace: { development_root: '/a' } }),
        JSON.stringify({ workspace: { default_editor: 'vim' } }),
    ]);
});

test('a minutes failure marks only the minutes row, with the server reason', async () => {
    const doc = new SettingsDoc(api({ saveMinutes: () => Promise.resolve(false), minutesError: () => 'too short' }));
    doc.setDraft('development_root', '/tmp/x');
    doc.setDraft('auto_sleep_minutes', 45);
    expect(await doc.commit('development_root')).toBe(true);
    expect(await doc.commit('auto_sleep_minutes')).toBe(false);
    expect(doc.status['auto_sleep_minutes']).toEqual({ state: 'error', message: 'too short' });
    expect(doc.status['development_root']?.state).toBe('saved');
    expect('development_root' in doc.drafts).toBe(false);
    expect('auto_sleep_minutes' in doc.drafts).toBe(true);
});

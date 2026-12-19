/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { setDrawerEnv } from './env';
import { setViewClassSource } from './view-class';
import { createDeviceClassToggle } from './device-class-toggle.svelte';

function fakeBridge(held: Record<string, unknown>, hydrated = true) {
    const listeners: Array<[string, (v: unknown) => void]> = [];
    const writes: Array<[string, unknown]> = [];
    const bridge = {
        read: (field: string, local: () => unknown) => (hydrated && held[field] != null ? held[field] : local()),
        write: vi.fn(async (field: string, value: unknown, local: () => void) => { writes.push([field, value]); held[field] = value; local(); }),
        follow: (field: string, apply: (v: unknown) => void) => {
            const entry: [string, (v: unknown) => void] = [field, apply];
            listeners.push(entry);
            return () => { listeners.splice(listeners.indexOf(entry), 1); };
        },
    };
    const remote = (field: string, value: unknown): void => {
        if (value === null) delete held[field]; else held[field] = value;
        for (const [f, apply] of listeners.slice()) if (f === field) apply(value);
    };
    return { bridge, writes, remote, listeners };
}

const SLEEPING = {
    storageKey: 'carnivore.session.sidebar.list_sleeping',
    mobileStorageKey: 'carnivore.session.sidebar.list_sleeping.mobile',
    field: 'sidebar_list_sleeping',
    mobileField: 'sidebar_list_sleeping_mobile',
    absentShown: true,
    initial: true,
    logName: 'Test',
    noun: 'sleeping',
};

beforeEach(() => { localStorage.clear(); setViewClassSource(() => 'desktop'); });
afterEach(() => { setViewClassSource(null); setDrawerEnv(null); });

test('#3457: on the phone, the shared desktop choice beats this browser\'s stale phone copy', () => {
    localStorage.setItem(SLEEPING.mobileStorageKey, '1');
    const fake = fakeBridge({ sidebar_list_sleeping: false });
    setDrawerEnv({ PreferenceBridge: fake.bridge, localStorage });
    setViewClassSource(() => 'mobile');
    const t = createDeviceClassToggle<boolean>(SLEEPING);
    t.init();
    expect(t.value(), 'the SLEEPING band must stay hidden after a reload').toBe(false);
});

test('a shared phone choice still beats the shared desktop one, and with nothing shared the local copies answer as before', () => {
    const fake = fakeBridge({ sidebar_list_sleeping: false, sidebar_list_sleeping_mobile: true });
    setDrawerEnv({ PreferenceBridge: fake.bridge, localStorage });
    setViewClassSource(() => 'mobile');
    const t = createDeviceClassToggle<boolean>(SLEEPING);
    t.init();
    expect(t.value()).toBe(true);

    localStorage.setItem(SLEEPING.storageKey, '0');
    setDrawerEnv({ PreferenceBridge: fakeBridge({}, false).bridge, localStorage });
    const offline = createDeviceClassToggle<boolean>(SLEEPING);
    offline.init();
    expect(offline.value(), 'inherits the desktop copy').toBe(false);
    localStorage.setItem(SLEEPING.mobileStorageKey, '1');
    offline.init();
    expect(offline.value(), 'its own phone copy').toBe(true);
});

test('a change to the field made anywhere re-applies live, per device class, without writing anything back', () => {
    const fake = fakeBridge({ sidebar_list_sleeping: true });
    setDrawerEnv({ PreferenceBridge: fake.bridge, localStorage });
    const afterChange = vi.fn();
    const t = createDeviceClassToggle<boolean>({ ...SLEEPING, afterChange });
    t.init();
    expect(t.value()).toBe(true);

    fake.remote('sidebar_list_sleeping', false);
    expect(t.value(), 'followed with no reload').toBe(false);
    expect(afterChange, 'the band repaints').toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(SLEEPING.storageKey), 'this browser\'s copy follows too').toBe('0');

    fake.remote('sidebar_list_sleeping_mobile', true);
    expect(t.value(), 'the phone\'s field does not move the desktop view').toBe(false);
    expect(afterChange).toHaveBeenCalledTimes(1);

    fake.remote('sidebar_list_sleeping', false);
    expect(afterChange, 'an unchanged answer repaints nothing').toHaveBeenCalledTimes(1);
    expect(fake.writes, 'no echo').toEqual([]);
    expect(fake.bridge.write).not.toHaveBeenCalled();
});

test('the phone follows its own field, and the desktop field while it has none', () => {
    const fake = fakeBridge({});
    setDrawerEnv({ PreferenceBridge: fake.bridge, localStorage });
    setViewClassSource(() => 'mobile');
    const t = createDeviceClassToggle<boolean>(SLEEPING);
    t.init();
    expect(t.value()).toBe(true);
    fake.remote('sidebar_list_sleeping', false);
    expect(t.value(), 'inherited live').toBe(false);
    fake.remote('sidebar_list_sleeping_mobile', true);
    expect(t.value(), 'its own choice wins').toBe(true);
    fake.remote('sidebar_list_sleeping_mobile', null);
    expect(t.value(), 'cleared, back to the desktop\'s').toBe(false);
});

test('init subscribes once per bridge, however often it runs', () => {
    const fake = fakeBridge({});
    setDrawerEnv({ PreferenceBridge: fake.bridge, localStorage });
    const t = createDeviceClassToggle<boolean>(SLEEPING);
    t.init();
    t.init();
    t.init();
    expect(fake.listeners.length, 'one listener per field').toBe(2);
});

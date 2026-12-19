import { readKey, writeKey } from './storage';
import { drawerEnv } from './env';
import { viewClass, type ViewClass } from './view-class';

interface BridgeGlobals {
    PreferenceBridge?: {
        read?(field: string, fallback: () => boolean | null): unknown;
        write?(field: string, value: boolean, local: () => void): Promise<unknown>;
        follow?(field: string, apply: (value: unknown) => void): () => void;
    };
}

export interface DeviceClassToggleSpec<V extends boolean | null> {
    storageKey: string;
    mobileStorageKey: string;
    field: string;
    mobileField: string;
    absentShown: boolean;
    initial: V;
    logName: string;
    noun: string;
    afterChange?: () => void;
}

export interface DeviceClassToggle<V extends boolean | null> {
    value(): V;
    set(next: boolean): boolean;
    init(): void;
}

function loadLocal(key: string): boolean | null {
    try {
        const raw = readKey(key);
        return raw === '1' ? true : raw === '0' ? false : null;
    } catch {
        return null;
    }
}

function bridgeOf(): BridgeGlobals['PreferenceBridge'] | null {
    return (drawerEnv() as BridgeGlobals).PreferenceBridge ?? null;
}

function shared(field: string): boolean | null {
    const bridge = bridgeOf();
    const value = bridge && typeof bridge.read === 'function' ? bridge.read(field, () => null) : null;
    return typeof value === 'boolean' ? value : null;
}

export function createDeviceClassToggle<V extends boolean | null>(spec: DeviceClassToggleSpec<V>): DeviceClassToggle<V> {
    const view = $state<{ shown: boolean | null }>({ shown: spec.initial });
    let followed: { bridge: object; stop: () => void } | null = null;

    const loadFor = (cls: ViewClass): boolean => {
        if (cls === 'mobile') {
            return shared(spec.mobileField) ?? shared(spec.field)
                ?? loadLocal(spec.mobileStorageKey) ?? loadLocal(spec.storageKey) ?? spec.absentShown;
        }
        return shared(spec.field) ?? loadLocal(spec.storageKey) ?? spec.absentShown;
    };

    const onRemote = (key: string, value: unknown): void => {
        if (typeof value === 'boolean') {
            try {
                writeKey(key, value ? '1' : '0');
            } catch (err) {
                console.warn(`${spec.logName}: could not keep the followed ${spec.noun} toggle:`, err);
            }
        }
        const next = loadFor(viewClass());
        if (next === view.shown) return;
        view.shown = next;
        spec.afterChange?.();
    };

    const follow = (): void => {
        const bridge = bridgeOf();
        if (followed && followed.bridge === bridge) return;
        followed?.stop();
        followed = null;
        if (!bridge || typeof bridge.follow !== 'function') return;
        const stops = [
            bridge.follow(spec.field, (v) => onRemote(spec.storageKey, v)),
            bridge.follow(spec.mobileField, (v) => onRemote(spec.mobileStorageKey, v)),
        ];
        followed = { bridge, stop: () => stops.forEach((stop) => stop()) };
    };

    return {
        value: () => view.shown as V,
        set(next: boolean): boolean {
            if (next === view.shown) return false;
            view.shown = next;
            const mobile = viewClass() === 'mobile';
            const writeLocal = (): void => {
                try {
                    writeKey(mobile ? spec.mobileStorageKey : spec.storageKey, next ? '1' : '0');
                } catch (err) {
                    console.warn(`${spec.logName}: could not persist the ${spec.noun} toggle:`, err);
                }
            };
            const bridge = bridgeOf();
            if (bridge && typeof bridge.write === 'function') {
                bridge.write(mobile ? spec.mobileField : spec.field, next, writeLocal).catch((err: unknown) => {
                    console.warn(`${spec.logName}: could not share the ${spec.noun} toggle:`, err);
                });
            } else {
                writeLocal();
            }
            spec.afterChange?.();
            return true;
        },
        init(): void {
            follow();
            const next = loadFor(viewClass());
            if (next !== view.shown) view.shown = next;
        },
    };
}

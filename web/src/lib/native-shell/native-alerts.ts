import { authFetch } from '../../opscenter/api/auth.svelte';
import { inNativeShell, onNativeMessage, postToNative } from './shell';

export type Fetcher = typeof authFetch;

export interface NativeDeviceRow {
    readonly id: string;
    readonly platform: string;
    readonly environment: string;
    readonly device_id: string | null;
    readonly created_at: string | null;
    readonly last_result: { readonly status: number; readonly at: string } | null;
}

export const REGISTER_TIMEOUT_MS = 120_000;

export const NATIVE_PUSH_ROW_KEY = 'carnivore.native_push.row_id.v1';

interface PushTokenPayload {
    readonly token: string;
    readonly environment: string;
    readonly payload_key: string;
    readonly bundle_id: string;
    readonly app_version: string;
}

let activeRegister = false;
let unsolicitedWired = false;
let unsolicitedFetcher: Fetcher = authFetch;

function readStoredRowId(): string | null {
    try {
        const val = localStorage.getItem(NATIVE_PUSH_ROW_KEY);
        return val && val.trim() ? val.trim() : null;
    } catch {
        return null;
    }
}

function writeStoredRowId(id: string): void {
    try {
        localStorage.setItem(NATIVE_PUSH_ROW_KEY, id);
    } catch {
    }
}

function clearStoredRowId(id?: string): void {
    try {
        if (!id || localStorage.getItem(NATIVE_PUSH_ROW_KEY) === id) {
            localStorage.removeItem(NATIVE_PUSH_ROW_KEY);
        }
    } catch {
    }
}

async function submitToken(m: PushTokenPayload, fetcher: Fetcher): Promise<string> {
    const row = await fetcher<{ id: string }>('/native-devices', {
        method: 'POST',
        body: JSON.stringify({
            platform: 'ios',
            token: m.token,
            environment: m.environment,
            bundle_id: m.bundle_id,
            app_version: m.app_version,
            payload_key: m.payload_key,
        }),
    });
    writeStoredRowId(row.id);
    postToNative({ type: 'pushRegistered', id: row.id });
    return row.id;
}

export async function listNativeDevices(fetcher: Fetcher = authFetch): Promise<NativeDeviceRow[]> {
    const reply = await fetcher<{ devices: NativeDeviceRow[] }>('/native-devices');
    return Array.isArray(reply?.devices) ? reply.devices : [];
}

export async function removeNativeDevice(id: string, fetcher: Fetcher = authFetch): Promise<void> {
    await fetcher<unknown>(`/native-devices/${encodeURIComponent(id)}`, { method: 'DELETE' });
    clearStoredRowId(id);
}

export async function enableNativeAlerts(fetcher: Fetcher = authFetch, timeoutMs = REGISTER_TIMEOUT_MS): Promise<string> {
    activeRegister = true;
    try {
        const answer = new Promise<PushTokenPayload>((resolve, reject) => {
            const timer = setTimeout(() => {
                off();
                reject(new Error('timeout'));
            }, timeoutMs);
            const off = onNativeMessage((m) => {
                if (m.type !== 'pushToken' && m.type !== 'pushFailed') return;
                clearTimeout(timer);
                off();
                if (m.type === 'pushFailed') reject(new Error(m.reason));
                else resolve(m);
            });
        });
        if (!postToNative({ type: 'registerPush' })) throw new Error('no shell');
        const m = await answer;
        return await submitToken(m, fetcher);
    } finally {
        activeRegister = false;
    }
}

export function installNativePushListener(fetcher: Fetcher = authFetch): void {
    unsolicitedFetcher = fetcher;
    if (unsolicitedWired) return;
    unsolicitedWired = true;
    onNativeMessage((m) => {
        if (m.type !== 'pushToken' || activeRegister) return;
        void submitToken(m, unsolicitedFetcher).catch(() => {});
    });
}

export async function ensureNativeAlertsRegistered(
    fetcher: Fetcher = authFetch,
    timeoutMs = REGISTER_TIMEOUT_MS,
): Promise<boolean> {
    if (!inNativeShell()) return false;
    installNativePushListener(fetcher);
    let devices: NativeDeviceRow[];
    try {
        devices = await listNativeDevices(fetcher);
    } catch {
        return false; // not signed in yet
    }
    const stored = readStoredRowId();
    if (stored && devices.some((d) => d.id === stored)) {
        return false;
    }
    try {
        await enableNativeAlerts(fetcher, timeoutMs);
        return true;
    } catch {
        return false;
    }
}

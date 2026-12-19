/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import {
    NATIVE_PUSH_ROW_KEY,
    enableNativeAlerts,
    ensureNativeAlertsRegistered,
    installNativePushListener,
    removeNativeDevice,
} from './native-alerts';
import { bootNativeShell, inNativeShell, isSafePath, parseFromNative, postToNative } from './shell';
import type { Fetcher } from './native-alerts';

type Win = { carnivoreShell?: unknown; webkit?: unknown };
const w = globalThis as unknown as Win;
let sent: unknown[];

function fakeShell(version: unknown = 1): void {
    sent = [];
    w.carnivoreShell = { version, platform: 'ios' };
    w.webkit = { messageHandlers: { carnivore: { postMessage: (m: unknown) => sent.push(m) } } };
}

beforeEach(() => {
    delete w.carnivoreShell;
    delete w.webkit;
    localStorage.clear();
    document.documentElement.dataset.theme = 'dracula';
});
afterEach(() => vi.useRealTimers());

describe('detection', () => {
    test('a plain browser is not a shell and sends nothing', () => {
        expect(inNativeShell()).toBe(false);
        expect(postToNative({ type: 'ready' })).toBe(false);
        expect(bootNativeShell()).toBe(false);
    });
    test('needs the handler and a known version', () => {
        w.carnivoreShell = { version: 1 };
        expect(inNativeShell()).toBe(false);
        fakeShell(2);
        expect(inNativeShell()).toBe(false);
        fakeShell(1);
        expect(inNativeShell()).toBe(true);
    });
});

describe('messages', () => {
    test('boot sends ready then the theme, and the theme again when it changes', async () => {
        fakeShell();
        expect(bootNativeShell()).toBe(true);
        expect(sent).toEqual([
            { v: 1, type: 'ready' },
            { v: 1, type: 'theme', id: 'dracula' },
            { v: 1, type: 'viewing', session: '' },
        ]);
        document.documentElement.dataset.theme = 'nord';
        await Promise.resolve();
        expect(sent.at(-1)).toEqual({ v: 1, type: 'theme', id: 'nord' });
    });
    test('viewing names the session on screen when the pane binds one (#17 part 2), once per change', async () => {
        fakeShell();
        bootNativeShell();
        (globalThis as { TerminalController?: unknown }).TerminalController = { _currentTmuxName: () => 'carnivore_api' };
        window.dispatchEvent(new CustomEvent('cloude:primary-session-bound', { detail: { sessionId: 'ses_1' } }));
        window.dispatchEvent(new CustomEvent('cloude:primary-session-bound', { detail: { sessionId: 'ses_1' } }));
        await Promise.resolve();
        expect(sent.filter((m) => (m as { type?: string }).type === 'viewing')).toEqual([
            { v: 1, type: 'viewing', session: '' },
            { v: 1, type: 'viewing', session: 'carnivore_api' },
        ]);
        delete (globalThis as { TerminalController?: unknown }).TerminalController;
    });
    test('native messages are validated', () => {
        const token = { v: 1, type: 'pushToken', token: 'ab12', environment: 'sandbox', payload_key: 'k', bundle_id: 'ai.carnivore.ios', app_version: '1' };
        expect(parseFromNative(token)).toMatchObject({ type: 'pushToken' });
        expect(parseFromNative({ ...token, v: 2 })).toBeNull();
        expect(parseFromNative({ ...token, payload_key: '' })).toBeNull();
        expect(parseFromNative({ v: 1, type: 'nope' })).toBeNull();
        expect(parseFromNative({ v: 1, type: 'openPath', path: '/s/1' })).toEqual({ type: 'openPath', path: '/s/1' });
        expect(parseFromNative({ v: 1, type: 'openPath', path: '//evil.test' })).toBeNull();
        expect(isSafePath('https://evil.test')).toBe(false);
        expect(isSafePath('/a\\b')).toBe(false);
    });
});

describe('enableNativeAlerts', () => {
    test('asks the shell, posts the token with the key, and reports the row id back', async () => {
        fakeShell();
        bootNativeShell();
        sent.length = 0;
        const calls: { path: string; body: unknown }[] = [];
        const fetcher = (async (path: string, init?: RequestInit) => {
            calls.push({ path, body: JSON.parse(String(init?.body)) });
            return { id: 'nd1' };
        }) as unknown as Fetcher;
        const done = enableNativeAlerts(fetcher, 1000);
        expect(sent).toEqual([{ v: 1, type: 'registerPush' }]);
        (w.carnivoreShell as { receive: (m: unknown) => void }).receive({
            v: 1, type: 'pushToken', token: 'ab12', environment: 'production', payload_key: 'key32', bundle_id: 'ai.carnivore.ios', app_version: '1.0',
        });
        await expect(done).resolves.toBe('nd1');
        expect(calls).toEqual([
            { path: '/native-devices', body: { platform: 'ios', token: 'ab12', environment: 'production', bundle_id: 'ai.carnivore.ios', app_version: '1.0', payload_key: 'key32' } },
        ]);
        expect(sent.at(-1)).toEqual({ v: 1, type: 'pushRegistered', id: 'nd1' });
    });
    test('a shell refusal and silence both reject', async () => {
        fakeShell();
        bootNativeShell();
        const refused = enableNativeAlerts((async () => ({})) as unknown as Fetcher, 1000);
        (w.carnivoreShell as { receive: (m: unknown) => void }).receive({ v: 1, type: 'pushFailed', reason: 'denied' });
        await expect(refused).rejects.toThrow('denied');
        vi.useFakeTimers();
        const silent = enableNativeAlerts((async () => ({})) as unknown as Fetcher, 50);
        const check = expect(silent).rejects.toThrow('timeout');
        await vi.advanceTimersByTimeAsync(60);
        await check;
    });
});

describe('ensureNativeAlertsRegistered (#3533)', () => {
    const TOKEN_MSG = {
        v: 1, type: 'pushToken', token: 'ab12', environment: 'production',
        payload_key: 'key32', bundle_id: 'ai.carnivore.ios', app_version: '2.0',
    };

    test('plain browser is a no-op and makes zero network requests', async () => {
        const fetcher = vi.fn() as unknown as Fetcher;
        await expect(ensureNativeAlertsRegistered(fetcher, 500)).resolves.toBe(false);
        expect(fetcher).not.toHaveBeenCalled();
    });

    test('auto-registers on boot when phone is not yet stored on server and records row id', async () => {
        fakeShell();
        bootNativeShell();
        sent.length = 0;
        const calls: { path: string; method: string }[] = [];
        const fetcher = (async (path: string, init?: RequestInit) => {
            calls.push({ path, method: init?.method ?? 'GET' });
            if (init?.method === 'POST') return { id: 'nd1' };
            return { devices: [] };
        }) as unknown as Fetcher;

        const done = ensureNativeAlertsRegistered(fetcher, 1000);
        await vi.waitFor(() => expect(sent).toEqual([{ v: 1, type: 'registerPush' }]));
        (w.carnivoreShell as { receive: (m: unknown) => void }).receive(TOKEN_MSG);
        await expect(done).resolves.toBe(true);
        expect(calls).toEqual([
            { path: '/native-devices', method: 'GET' },
            { path: '/native-devices', method: 'POST' },
        ]);
        expect(localStorage.getItem(NATIVE_PUSH_ROW_KEY)).toBe('nd1');
        expect(sent.at(-1)).toEqual({ v: 1, type: 'pushRegistered', id: 'nd1' });
    });

    test('skips registerPush when this phone row id is already present on server', async () => {
        fakeShell();
        bootNativeShell();
        sent.length = 0;
        localStorage.setItem(NATIVE_PUSH_ROW_KEY, 'nd2');
        const fetcher = (async () => ({ devices: [{ id: 'nd2' }] })) as unknown as Fetcher;
        await expect(ensureNativeAlertsRegistered(fetcher, 1000)).resolves.toBe(false);
        expect(sent).toEqual([]);
    });

    test('re-registers automatically when stored row id disappeared from server (410 or state wipe)', async () => {
        fakeShell();
        bootNativeShell();
        sent.length = 0;
        localStorage.setItem(NATIVE_PUSH_ROW_KEY, 'nd3');
        const fetcher = (async (_path: string, init?: RequestInit) => {
            if (init?.method === 'POST') return { id: 'nd4' };
            return { devices: [{ id: 'nd5' }] };
        }) as unknown as Fetcher;

        const done = ensureNativeAlertsRegistered(fetcher, 1000);
        await vi.waitFor(() => expect(sent).toEqual([{ v: 1, type: 'registerPush' }]));
        (w.carnivoreShell as { receive: (m: unknown) => void }).receive(TOKEN_MSG);
        await expect(done).resolves.toBe(true);
        expect(localStorage.getItem(NATIVE_PUSH_ROW_KEY)).toBe('nd4');
    });

    test('silently returns false on denied permission or unauthenticated GET', async () => {
        fakeShell();
        bootNativeShell();
        sent.length = 0;
        const unauth = (async () => { throw new Error('401'); }) as unknown as Fetcher;
        await expect(ensureNativeAlertsRegistered(unauth, 500)).resolves.toBe(false);
        expect(sent).toEqual([]);

        const empty = (async () => ({ devices: [] })) as unknown as Fetcher;
        const declined = ensureNativeAlertsRegistered(empty, 500);
        await vi.waitFor(() => expect(sent).toEqual([{ v: 1, type: 'registerPush' }]));
        (w.carnivoreShell as { receive: (m: unknown) => void }).receive({ v: 1, type: 'pushFailed', reason: 'denied' });
        await expect(declined).resolves.toBe(false);
    });

    test('unsolicited pushToken (iCloud restore) is persisted and removeNativeDevice clears stored row id', async () => {
        fakeShell();
        bootNativeShell();
        sent.length = 0;
        const posts: unknown[] = [];
        const fetcher = (async (_path: string, init?: RequestInit) => {
            if (init?.method === 'POST') {
                posts.push(JSON.parse(String(init.body)));
                return { id: 'nd6' };
            }
            return {};
        }) as unknown as Fetcher;

        installNativePushListener(fetcher);
        (w.carnivoreShell as { receive: (m: unknown) => void }).receive(TOKEN_MSG);
        await vi.waitFor(() => expect(posts.length).toBe(1));
        expect(localStorage.getItem(NATIVE_PUSH_ROW_KEY)).toBe('nd6');
        expect(sent.at(-1)).toEqual({ v: 1, type: 'pushRegistered', id: 'nd6' });

        await removeNativeDevice('nd6', fetcher);
        expect(localStorage.getItem(NATIVE_PUSH_ROW_KEY)).toBeNull();
    });
});

/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import PhoneLinkPanel from './PhoneLinkPanel.svelte';
import { setLocale } from '../i18n/index.svelte';
import { ApiError } from '../../opscenter/api/auth.svelte';
import type { Fetcher } from './phone-link/api';
import { refreshAccount } from '../carnivore-account/account-store.svelte';
import { resourcePush } from '../resource-push/boot';
import { registerSignInOpener, cancelPendingAccount } from '../carnivore-account/funnel';

setLocale('en');

const STATUS = {
    enabled: true, running: true, tunnel: 'connected', hostname: 'h.link.carnivore.ai', devices: 1, window_open: false, pairing: { state: 'none', device: null }, error: '',
    cert: { issuer: '(STAGING) Test', not_after: '2026-12-29T10:00:00+00:00', environment: 'staging' },
};
const DEVICE = {
    id: 'd1', label: 'iphone', kind: 'app', created_at: 1, last_seen: 1790000000,
    push: [{ service: 'web.push.apple.com', last_result: { status: 201, at: '2026-09-30T01:02:03+00:00' } }],
};

const mounted: ReturnType<typeof mount>[] = [];
async function account(signedIn: boolean): Promise<void> {
    (globalThis as any).API = { getCatalogSession: async () => ({ signed_in: signedIn, login: 'a@b.c', provider: 'email' }) };
    await refreshAccount();
}

afterEach(async () => {
    cancelPendingAccount();
    registerSignInOpener(null);
    await account(true);
    for (const c of mounted.splice(0)) await unmount(c);
    document.body.replaceChildren();
});

const live: { pairing: { state: string; device: unknown; locked?: boolean }; qrSecondsLeft: number; gate: Promise<void> | null } = { pairing: { state: 'none', device: null }, qrSecondsLeft: 120, gate: null };

async function render(status: Omit<typeof STATUS, 'cert' | 'pairing'> & { cert: typeof STATUS.cert | null } = STATUS, devices: (Omit<typeof DEVICE, 'last_seen'> & { last_seen: number | null })[] = [DEVICE]) {
    const calls: string[] = [];
    live.pairing = { state: 'none', device: null };
    const fetcher = (async (path: string, init?: RequestInit) => {
        calls.push(`${init?.method ?? 'GET'} ${path}`);
        const now = Date.now() / 1000;
        if (path === '/phone-link/pairing-window' && init?.method === 'POST') {
            live.pairing = { state: 'open', device: null };
            return { url: 'https://h/pair#s', pair_url: 'https://h/pair', code: 'ABCD2345', expires_at: now + 600, qr: 'data:image/png;base64,AA==', qr_expires_at: now + live.qrSecondsLeft, qr_rotate_seconds: 60 };
        }
        if (path === '/phone-link/pairing-window/acknowledge') return { acknowledged: true };
        if (path === '/phone-link/pairing-window/qr') return { url: 'https://h/pair#t', qr: 'data:image/png;base64,BB==', qr_expires_at: now + 120 };
        if (path === '/phone-link/pairing-window') return { closed: true };
        if (path === '/phone-link/devices') return init?.method === 'DELETE' ? { revoked: true } : devices;
        if (path === '/phone-link/devices/d1') return { revoked: true };
        if (path === '/phone-link' && init?.method !== 'PUT' && live.gate) await live.gate;
        if (path === '/phone-link') return init?.method === 'PUT' ? { ...status, enabled: false } : { ...status, window_open: live.pairing.state === 'open', pairing: live.pairing };
        return {};
    }) as unknown as Fetcher;
    mounted.push(mount(PhoneLinkPanel, { target: document.body, props: { fetcher } }));
    for (let i = 0; i < 4; i++) await tick();
    flushSync();
    return calls;
}

const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 10));
    for (let i = 0; i < 6; i++) await tick();
    flushSync();
};

const q = (sel: string) => document.querySelector(sel);

describe('PhoneLinkPanel', () => {
    test('shows the certificate issuer, expiry and environment, the tunnel, and the device with last seen and push', async () => {
        await render();
        expect(q('[data-pl="cert"]')?.textContent).toContain('(STAGING) Test');
        expect(q('[data-pl="cert"]')?.textContent).toContain('2026-12-29');
        expect(q('[data-pl="cert"]')?.textContent).toContain('staging');
        expect(q('[data-pl="tunnel"]')?.textContent?.trim()).toBe('connected');
        const row = q('[data-pl-device="d1"]')?.textContent ?? '';
        expect(row).toContain('iphone');
        expect(row).toContain('last seen 2026-');
        expect(row).toContain('last push 201');
    });

    test('pair a mobile device shows the QR and a countdown, and keeps the code behind "no camera? show a code"', async () => {
        const calls = await render();
        (q('[data-pl="pair"]') as HTMLButtonElement).click();
        await settle();
        expect(calls).toContain('POST /phone-link/pairing-window');
        expect((q('[data-pl="qr"]') as HTMLImageElement).src).toContain('data:image/png;base64,AA');
        expect(q('[data-pl="countdown"]')?.textContent).toMatch(/closes in (9|10):\d\d/);
        expect(q('[data-pl="code"]')).toBeNull();
        (q('[data-pl="show-code"]') as HTMLButtonElement).click();
        flushSync();
        expect(q('[data-pl="code"]')?.textContent).toBe('ABCD2345');
        expect(q('[data-pl="type-at"]')?.textContent).toContain('https://h/pair');
    });

    test('a fresh QR is not fetched while more than a minute of the current one is left', async () => {
        live.qrSecondsLeft = 120;
        const calls = await render();
        (q('[data-pl="pair"]') as HTMLButtonElement).click();
        await settle();
        expect(calls).not.toContain('POST /phone-link/pairing-window/qr');
        expect((q('[data-pl="qr"]') as HTMLImageElement).src).toContain('data:image/png;base64,AA');
    });

    test('the QR is swapped for a fresh one when under a minute of it is left', async () => {
        live.qrSecondsLeft = 30;
        try {
            const calls = await render();
            (q('[data-pl="pair"]') as HTMLButtonElement).click();
            await settle();
            expect(calls).toContain('POST /phone-link/pairing-window/qr');
            expect((q('[data-pl="qr"]') as HTMLImageElement).src).toContain('data:image/png;base64,BB');
        } finally {
            live.qrSecondsLeft = 120;
        }
    });

    test('a pagehide (the phone switching tabs to type the code) does not close the open window (#1322)', async () => {
        const calls = await render();
        (q('[data-pl="pair"]') as HTMLButtonElement).click();
        await settle();
        window.dispatchEvent(new Event('pagehide'));
        await settle();
        expect(calls).not.toContain('DELETE /phone-link/pairing-window');
    });

    test('cancel closes the window on the server', async () => {
        const calls = await render();
        (q('[data-pl="pair"]') as HTMLButtonElement).click();
        await settle();
        (q('[data-pl="close"]') as HTMLButtonElement).click();
        await settle();
        expect(calls).toContain('DELETE /phone-link/pairing-window');
        expect(q('[data-pl="window"]')).toBeNull();
    });

    test('a scan shows "waiting for its code", then "paired" with a revoke of that device', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            const calls = await render();
            (q('[data-pl="pair"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            live.pairing = { state: 'pending', device: null };
            await vi.advanceTimersByTimeAsync(3000);
            await settle();
            expect(q('[data-pl="scanned"]')?.textContent).toBe('phone scanned, waiting for its code');
            expect(q('[data-pl="qr"]')).toBeNull();
            live.pairing = { state: 'claimed', device: { id: 'd1', label: 'iphone', kind: 'browser', created_at: 1 } };
            await vi.advanceTimersByTimeAsync(3000);
            await settle();
            expect(q('[data-pl="paired"]')?.textContent).toBe('paired: iphone');
            (q('[data-pl="paired-revoke"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            await settle();
            // cannot be undone
            expect(calls).not.toContain('DELETE /phone-link/devices/d1');
            (q('[data-pl="paired-revoke-keep"]') as HTMLButtonElement).click();
            await settle();
            expect(q('[data-pl="paired-revoke"]')).not.toBeNull();
            (q('[data-pl="paired-revoke"]') as HTMLButtonElement).click();
            await settle();
            (q('[data-pl="paired-revoke-sure"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            await settle();
            expect(calls).toContain('DELETE /phone-link/devices/d1');
            expect(calls).toContain('DELETE /phone-link/pairing-window');
        } finally {
            vi.useRealTimers();
        }
    });

    test('a scan that never finishes gets a fresh QR', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            const calls = await render();
            (q('[data-pl="pair"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            live.pairing = { state: 'pending', device: null };
            await vi.advanceTimersByTimeAsync(3000);
            live.pairing = { state: 'none', device: null };
            await vi.advanceTimersByTimeAsync(3000);
            await settle();
            expect(calls.filter((c) => c === 'POST /phone-link/pairing-window').length).toBe(2);
            expect(q('[data-pl="qr"]')).not.toBeNull();
            expect(q('[data-pl="note"]')?.textContent).toContain('did not finish');
        } finally {
            vi.useRealTimers();
        }
    });

    test('an idle panel with the phone_link topic live never polls, and re-reads on a phone_link frame (#2553)', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            const store = resourcePush().store;
            store.hello({ resource_topics: ['phone_link'] });
            const calls = await render();
            await settle();
            const panelReads = () => calls.filter((c) => c === 'GET /phone-link' || c === 'GET /phone-link/devices').length;
            const before = panelReads();
            expect(before).toBeGreaterThan(0);
            await vi.advanceTimersByTimeAsync(30000);
            await settle();
            expect(panelReads()).toBe(before);
            store.frame({ topics: ['phone_link'] });
            await settle();
            expect(panelReads()).toBeGreaterThan(before);
        } finally {
            vi.useRealTimers();
        }
    });

    test('a phone_link frame that lands mid-read is read once more when that read ends, not lost (#2553)', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            const store = resourcePush().store;
            store.hello({ resource_topics: ['phone_link'] });
            const calls = await render();
            await settle();
            const reads = () => calls.filter((c) => c === 'GET /phone-link').length;
            let release: () => void = () => undefined;
            live.gate = new Promise<void>((resolve) => (release = resolve));
            store.frame({ topics: ['phone_link'] });
            await settle();
            const inFlight = reads();
            store.frame({ topics: ['phone_link'] });
            await settle();
            expect(reads()).toBe(inFlight);
            live.gate = null;
            release();
            await settle();
            expect(reads()).toBe(inFlight + 1);
        } finally {
            live.gate = null;
            vi.useRealTimers();
        }
    });

    test('a phone_link frame that lands while the tab is hidden is read when the tab is shown (#2553)', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        const visibility = vi.spyOn(document, 'visibilityState', 'get');
        try {
            const store = resourcePush().store;
            store.hello({ resource_topics: ['phone_link'] });
            const calls = await render();
            await settle();
            const reads = () => calls.filter((c) => c === 'GET /phone-link').length;
            const before = reads();
            visibility.mockReturnValue('hidden');
            store.frame({ topics: ['phone_link'] });
            await settle();
            expect(reads()).toBe(before);
            visibility.mockReturnValue('visible');
            document.dispatchEvent(new Event('visibilitychange'));
            await settle();
            expect(reads()).toBe(before + 1);
        } finally {
            visibility.mockRestore();
            vi.useRealTimers();
        }
    });

    test('when the server says the window is over (none, nothing scanned) the window clears and polling stops (#2553)', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            resourcePush().store.hello({ resource_topics: ['phone_link'] });
            const calls = await render();
            (q('[data-pl="pair"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            await settle();
            expect(q('[data-pl="qr"]')).not.toBeNull();
            live.pairing = { state: 'none', device: null };
            await vi.advanceTimersByTimeAsync(3000);
            await settle();
            expect(q('[data-pl="qr"]')).toBeNull();
            const reads = () => calls.filter((c) => c === 'GET /phone-link').length;
            const before = reads();
            await vi.advanceTimersByTimeAsync(15000);
            await settle();
            expect(reads()).toBe(before);
        } finally {
            vi.useRealTimers();
        }
    });

    test('with the socket down the panel falls back to its 3 s poll', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            resourcePush().store.closed();
            const calls = await render();
            await settle();
            const reads = () => calls.filter((c) => c === 'GET /phone-link').length;
            const before = reads();
            await vi.advanceTimersByTimeAsync(9000);
            await settle();
            expect(reads()).toBeGreaterThan(before);
        } finally {
            vi.useRealTimers();
        }
    });

    test('while a pairing window is open a hidden tab does not poll, and polling resumes when the tab is shown', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        const visibility = vi.spyOn(document, 'visibilityState', 'get');
        try {
            const calls = await render();
            (q('[data-pl="pair"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            await settle();
            const reads = () => calls.filter((c) => c === 'GET /phone-link').length;
            const before = reads();
            visibility.mockReturnValue('hidden');
            await vi.advanceTimersByTimeAsync(9000);
            await settle();
            expect(reads()).toBe(before);
            visibility.mockReturnValue('visible');
            await vi.advanceTimersByTimeAsync(3000);
            await settle();
            expect(reads()).toBeGreaterThan(before);
        } finally {
            visibility.mockRestore();
            vi.useRealTimers();
        }
    });

    test('a pairing that died from wrong codes is never reopened by the panel; try again is the owner\'s click', async () => {
        vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
        try {
            const calls = await render();
            (q('[data-pl="pair"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            live.pairing = { state: 'pending', device: null };
            await vi.advanceTimersByTimeAsync(3000);
            live.pairing = { state: 'failed', device: null, locked: true };
            await vi.advanceTimersByTimeAsync(9000);
            await settle();
            expect(calls.filter((c) => c === 'POST /phone-link/pairing-window').length).toBe(1);
            expect(q('[data-pl="qr"]')).toBeNull();
            expect(q('[data-pl="failed"]')?.textContent).toContain('paused until you acknowledge');
            (q('[data-pl="retry"]') as HTMLButtonElement).click();
            await vi.advanceTimersByTimeAsync(10);
            await settle();
            expect(calls.indexOf('POST /phone-link/pairing-window/acknowledge')).toBeGreaterThan(-1);
            expect(calls.filter((c) => c === 'POST /phone-link/pairing-window').length).toBe(2);
            expect(q('[data-pl="qr"]')).not.toBeNull();
        } finally {
            vi.useRealTimers();
        }
    });

    test('pair a phone is disabled while the link is off, and a device with no push says so', async () => {
        await render({ ...STATUS, enabled: false, cert: null }, [{ ...DEVICE, last_seen: null, push: [] }]);
        expect((q('[data-pl="pair"]') as HTMLButtonElement).disabled).toBe(true);
        expect(q('[data-pl="cert"]')?.textContent).toContain('none yet');
        expect(q('[data-pl-device="d1"]')?.textContent).toContain('not seen yet');
        expect(q('[data-pl-device="d1"]')?.textContent).toContain('no alerts on');
    });

    test('served over the link (403) the panel shows nothing, not an error', async () => {
        const fetcher = (async () => {
            throw new ApiError('not available over the link', 403, null, { detail: 'not available over the link' });
        }) as unknown as Fetcher;
        mounted.push(mount(PhoneLinkPanel, { target: document.body, props: { fetcher } }));
        for (let i = 0; i < 4; i++) await tick();
        flushSync();
        expect(q('[data-pl="panel"]')).toBeNull();
        expect(q('[data-pl="problem"]')).toBeNull();
    });

    test('an account_required 403 is the sign-in wall, not the link: the panel is not blanked', async () => {
        const fetcher = (async () => {
            throw new ApiError('sign in', 403, 'account_required', { code: 'account_required', feature: 'phone_link' });
        }) as unknown as Fetcher;
        mounted.push(mount(PhoneLinkPanel, { target: document.body, props: { fetcher } }));
        for (let i = 0; i < 4; i++) await tick();
        flushSync();
        expect(q('[data-pl="problem"]')).toBeNull();
        expect(document.body.textContent ?? '').not.toBe('');
    });

    test('revoke asks first, and only the second click sends DELETE for that device (u150-04)', async () => {
        const calls = await render();
        (q('[data-pl="revoke"]') as HTMLButtonElement).click();
        await new Promise((resolve) => setTimeout(resolve, 10));
        expect(calls).not.toContain('DELETE /phone-link/devices/d1');
        (q('[data-pl="revoke-keep"]') as HTMLButtonElement).click();
        await new Promise((resolve) => setTimeout(resolve, 10));
        expect(q('[data-pl="revoke"]')).not.toBeNull();
        (q('[data-pl="revoke"]') as HTMLButtonElement).click();
        await new Promise((resolve) => setTimeout(resolve, 10));
        (q('[data-pl="revoke-sure"]') as HTMLButtonElement).click();
        await new Promise((resolve) => setTimeout(resolve, 10));
        expect(calls).toContain('DELETE /phone-link/devices/d1');
    });

    test('signed out with mobile sync off: a sign-in panel replaces the switch and pair; its button asks for the account for phone_link', async () => {
        await account(false);
        const opened = vi.fn();
        registerSignInOpener(opened);
        await render({ ...STATUS, enabled: false, cert: null });
        expect(q('[data-pl="signin"]')).not.toBeNull();
        expect(q('[data-pl="switch"]')).toBeNull();
        expect(q('[data-pl="pair"]')).toBeNull();
        expect(q('[data-pl="signin"]')?.textContent).toContain('sign in with your free carnivore account');
        expect(q('[data-pl-device="d1"]')).not.toBeNull();
        (q('[data-pl="signin-btn"]') as HTMLButtonElement).click();
        await new Promise((resolve) => setTimeout(resolve, 10));
        expect(opened).toHaveBeenCalledWith({ feature: 'phone_link', src: 'phone_link' });
    });

    test('signed out with mobile sync already on: normal state, the paired list and disable, plus a later sign-in note', async () => {
        await account(false);
        const calls = await render();
        expect(q('[data-pl="signin"]')).toBeNull();
        expect(q('[data-pl="switch"]')).not.toBeNull();
        expect(q('[data-pl="grace"]')).not.toBeNull();
        expect(q('[data-pl-device="d1"]')).not.toBeNull();
        (q('[data-pl="switch"]') as HTMLElement).click();
        await new Promise((resolve) => setTimeout(resolve, 10));
        expect(calls).toContain('PUT /phone-link');
    });

    test('while opening the first pairing window (no cert yet), the panel shows certificate-request progress instead of a silent dimmed button', async () => {
        let release!: () => void;
        let windowOpened = false;
        const wait = new Promise<void>((resolve) => { release = resolve; });
        const fetcher = (async (path: string, init?: RequestInit) => {
            if (path === '/phone-link/pairing-window' && init?.method === 'POST') {
                await wait;
                windowOpened = true;
                const now = Date.now() / 1000;
                return { url: 'https://h/pair#s', pair_url: 'https://h/pair', code: 'ABCD2345', expires_at: now + 600, qr: 'data:image/png;base64,AA==', qr_expires_at: now + 120, qr_rotate_seconds: 60 };
            }
            if (path === '/phone-link/devices') return [];
            if (path === '/phone-link') {
                return {
                    ...STATUS,
                    running: windowOpened,
                    tunnel: windowOpened ? 'connected' : 'stopped',
                    devices: 0,
                    cert: null,
                    window_open: windowOpened,
                    pairing: { state: windowOpened ? 'open' : 'none', device: null },
                };
            }
            return {};
        }) as unknown as Fetcher;
        mounted.push(mount(PhoneLinkPanel, { target: document.body, props: { fetcher } }));
        for (let i = 0; i < 4; i++) await tick();
        flushSync();
        (q('[data-pl="pair"]') as HTMLButtonElement).click();
        for (let i = 0; i < 3; i++) await tick();
        flushSync();
        expect(q('[data-pl="pair"]')?.textContent).toContain('opening pairing window');
        expect(q('[data-pl="pairing-wait"]')?.textContent).toContain('requesting tls certificate');
        release();
        await settle();
        expect(q('[data-pl="pairing-wait"]')).toBeNull();
        expect(q('[data-pl="qr"]')).not.toBeNull();
    });

    test('a failed pairing-window request keeps its error visible after the trailing status reload', async () => {
        const fetcher = (async (path: string, init?: RequestInit) => {
            if (path === '/phone-link/pairing-window' && init?.method === 'POST') {
                throw new ApiError('Dns01Error: acme-txt set failed: unreachable', 503);
            }
            if (path === '/phone-link/devices') return [];
            if (path === '/phone-link') return { ...STATUS, running: false, tunnel: 'stopped', devices: 0, cert: null };
            return {};
        }) as unknown as Fetcher;
        mounted.push(mount(PhoneLinkPanel, { target: document.body, props: { fetcher } }));
        for (let i = 0; i < 4; i++) await tick();
        flushSync();
        (q('[data-pl="pair"]') as HTMLButtonElement).click();
        await settle();
        expect(q('[data-pl="problem"]')?.textContent).toContain('Dns01Error');
    });

    test('on a pack member, the panel tells the owner to pair on the alpha computer and hides switch/pair/custom domain', async () => {
        await render({ ...STATUS, enabled: false, running: false, tunnel: 'stopped', cert: null, pack_member: true } as any, []);
        expect(q('[data-pl="pack-member"]')?.textContent).toContain('pack member');
        expect(q('[data-pl="pack-member"]')?.textContent).toContain('alpha computer');
        expect(q('[data-pl="switch"]')).toBeNull();
        expect(q('[data-pl="pair"]')).toBeNull();
    });
});

import { afterEach, describe, expect, test, vi } from 'vitest';

const answers: Record<string, () => Promise<unknown>> = {};
vi.mock('../../opscenter/api/auth.svelte', () => ({ authFetch: (path: string) => answers[path]!() }));
vi.mock('../launch-profiles-page/api', () => ({
    createLaunchProfilesApi: () => ({ list: () => answers['/launch-profiles']!() }),
}));
vi.mock('./model', () => ({ filterProfilesForWizard: (rows: unknown[]) => rows }));

import { cachedBoot, forgetBoot, freshProject, keepChosen, loadBoot, settledProfile, type BootPart } from './boot';

const never = () => new Promise<never>(() => {});

function serve(overrides: Record<string, () => Promise<unknown>> = {}): void {
    Object.assign(answers, {
        '/projects': async () => [{ id: 1, name: 'a', path: '/p/a' }],
        '/launch-profiles': async () => ({ profiles: [{ id: 'claude' }] }),
        '/sessions/list': async () => [{ session: { working_dir: '/p/a/' } }],
        '/pack/machines': async () => ({ machines: [] }),
        '/provider-ledger/accounts': async () => [],
        '/filesystem/browse': async () => ({ path: '/Users/demo/dev' }),
        ...overrides,
    });
}

afterEach(() => {
    forgetBoot();
    delete (globalThis as Record<string, unknown>).ListingPush;
});

describe('loadBoot', () => {
    test('a slow read holds back nothing else', async () => {
        serve({ '/pack/machines': never, '/provider-ledger/accounts': never });
        const got: BootPart = {};
        void loadBoot((part) => Object.assign(got, part));
        await vi.waitFor(() => expect(got.defaultDir).toBe('/Users/demo/dev'));
        expect(got.projects?.map((p) => p.name)).toEqual(['a']);
        expect(got.profiles).toHaveLength(1);
        expect([...got.activeProjectRoots!]).toEqual(['/p/a']);
        expect(got.computers).toBeUndefined();
    });

    test('a linked computer is online exactly when its link is connected (issue #3655)', async () => {
        serve({ '/pack/machines': async () => ({ machines: [
            { host_key: 'local', label: 'here', state: 'self' },
            { host_key: 'peer-a', label: 'studio', state: 'connected' },
            { host_key: 'peer-b', label: 'laptop', state: 'unreachable' },
            { host_key: null, label: 'not linked', state: 'not_paired' },
        ] }) });
        const got: BootPart = {};
        await loadBoot((part) => Object.assign(got, part));
        expect(got.computers).toEqual([
            { key: 'local', label: '', online: true },
            { key: 'peer-a', label: 'studio', online: true },
            { key: 'peer-b', label: 'laptop', online: false },
        ]);
    });

    test('the next open paints the last answers, and a failed read keeps them', async () => {
        serve();
        await loadBoot(() => {});
        expect(cachedBoot().projects?.map((p) => p.name)).toEqual(['a']);
        serve({ '/projects': async () => { throw new Error('down'); } });
        const got: BootPart = {};
        const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
        await loadBoot((part) => Object.assign(got, part));
        warn.mockRestore();
        expect(got.projects).toBeUndefined();
        expect(cachedBoot().projects?.map((p) => p.name)).toEqual(['a']);
    });

    test('a slow answer of an earlier open does not replace what a later open remembered', async () => {
        let late!: (rows: unknown[]) => void;
        serve({ '/projects': () => new Promise((done) => { late = done; }) });
        const earlier = loadBoot(() => {});
        serve({ '/projects': async () => [{ id: 2, name: 'new', path: '/p/new' }] });
        await loadBoot(() => {});
        late([{ id: 1, name: 'old', path: '/p/old' }]);
        await earlier;
        expect(cachedBoot().projects?.map((p) => p.name)).toEqual(['new']);
    });

    test('an empty list from memory is never painted as "no projects"', async () => {
        serve({ '/projects': async () => [] });
        await loadBoot(() => {});
        expect(cachedBoot().projects).toBeUndefined();
    });

    test('the pushed listing stands in for the session read', async () => {
        (globalThis as Record<string, unknown>).ListingPush = { rows: () => [{ session: { working_dir: '/p/pushed' } }] };
        serve({ '/sessions/list': never });
        expect([...cachedBoot().activeProjectRoots!]).toEqual(['/p/pushed']);
        await loadBoot(() => {});
    });
});

describe('laying a late answer over the form', () => {
    const profiles = [{ id: 'claude' }, { id: 'codex' }] as never;

    test('the owner\'s profile stays; an unpicked one follows the project default', () => {
        expect(settledProfile(profiles, 'claude', true, 'codex')).toBe('claude');
        expect(settledProfile(profiles, 'claude', false, 'codex')).toBe('codex');
        expect(settledProfile(profiles, 'gone', true, 'codex')).toBe('');
        expect(settledProfile(profiles, '', false, null)).toBe('claude');
        expect(settledProfile(profiles, 'codex', false, null, 'codex')).toBe('claude');
        expect(settledProfile(profiles, 'codex', false, null)).toBe('codex');
    });

    test('a picked computer a fresh list lacks is still shown, as offline', () => {
        const held = [{ key: 'studio', online: true }];
        const out = keepChosen([{ key: 'local', online: true }], held, 'studio', (c) => c.key, (c) => ({ ...c, online: false }));
        expect(out).toEqual([{ key: 'local', online: true }, { key: 'studio', online: false }]);
    });

    test('a picked project takes the fresh row, a caller\'s keeps what it set', () => {
        const row = (over: object) => ({ id: 1, name: 'a', path: '/p/a', root: '/p/a', defaultLaunchProfile: null, companyId: null, color: null, ...over });
        const fresh = [row({ defaultLaunchProfile: 'codex' })];
        expect(freshProject(row({ defaultLaunchProfile: 'claude' }), fresh, false).defaultLaunchProfile).toBe('codex');
        expect(freshProject(row({ id: 0, defaultLaunchProfile: 'claude' }), fresh, true)).toMatchObject({ id: 1, defaultLaunchProfile: 'claude' });
    });
});

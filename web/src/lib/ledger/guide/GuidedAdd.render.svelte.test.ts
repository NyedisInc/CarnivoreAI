/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { mount, tick, unmount } from 'svelte';

import { createI18n } from '../../../../../client/js/i18n/runtime.js';
import type { ProviderKind } from '../accounts-model';
import GuidedAdd from './GuidedAdd.svelte';
import { resetGuideMemory } from './guide-flow.svelte';
import { GUIDE_POLL_MS, problemOf, sentenceKey, type ProviderSetup, type SetupReason } from './guide-model';
import { DONE, MISSING, NAMED, refused, server, state } from './test-support/guide-host';

const i18n = createI18n({ locale: 'en' }) as { t(key: string, params?: Record<string, unknown> | null): string };
const t = (key: string, params?: Record<string, unknown> | null) => i18n.t(key, params);

let panel: Record<string, unknown> | null = null;

/** Let promises and effects run, under fake timers. */
async function settle(): Promise<void> {
    for (let i = 0; i < 8; i += 1) {
        await Promise.resolve();
        await tick();
    }
}

const text = () => document.body.textContent?.replace(/\s+/g, ' ') ?? '';
const find = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector);
const button = (name: string) => find<HTMLButtonElement>(`[data-guide="${name}"]`);
const mark = (step: string) => find(`[data-step="${step}"]`)?.dataset.state;

async function press(selector: string): Promise<void> {
    const node = find(selector);
    if (!node) throw new Error(`nothing matched ${selector}`);
    node.focus();
    node.click();
    await settle();
}

async function paint(spy: ReturnType<typeof server>, props: Record<string, unknown> = {}): Promise<void> {
    const target = document.createElement('div');
    document.body.appendChild(target);
    panel = mount(GuidedAdd, {
        target,
        props: {
            host: spy.host, taken: [], open: true, t,
            onChanged: (p: string) => void spy.changed.push(p), onCloseScreen: () => (spy.closed += 1), ...props,
        },
    }) as never;
    await settle();
}

async function choose(provider: ProviderKind): Promise<void> {
    const select = find<HTMLSelectElement>('#ledger-account-provider')!;
    select.value = provider;
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
}

function typeName(value: string): void {
    const field = find<HTMLInputElement>('#ledger-account-name')!;
    field.value = value;
    field.dispatchEvent(new Event('input', { bubbles: true }));
}

beforeEach(() => {
    vi.useFakeTimers();
    (window as unknown as { Auth: unknown }).Auth = { isAuthenticated: () => true };
    resetGuideMemory();
});

afterEach(() => {
    if (panel) unmount(panel as never);
    panel = null;
    document.body.innerHTML = '';
    vi.useRealTimers();
});

const REASONS = [...(/SetupReason = Literal\[([^\]]*)\]/s.exec(readFileSync('../src/models/provider_setup.py', 'utf8'))?.[1] ?? '').matchAll(/"(\w+)"/g)]
    .map((found) => found[1] as SetupReason);

describe('every reason is one plain sentence, for every provider', () => {
    test('the list was read', () => expect(REASONS.length).toBe(35));

    test.each(REASONS.flatMap((reason) => (['claude', 'codex', 'antigravity'] as const).map((provider) => [provider, reason] as const)))(
        '%s %s',
        (provider, reason) => {
            for (const next of ['sign_in', 'wait_sign_in'] as const) {
                for (const account_id of [null, 'work']) {
                    const key = sentenceKey(state({ provider, reason, next, account_id }));
                    const words = t(key, { cli: 'codex', name: 'work', other: 'home', login: 'jo@example.com' });
                    expect(words).not.toBe(key);
                    expect(words).not.toMatch(/[{}\u2013\u2014]/);
                    expect(words).toMatch(/\.$/);
                }
            }
        },
    );
});

const SCREENS: Array<[string, Partial<ProviderSetup>, string | null]> = [
    ['not installed', { ...MISSING }, 'install'],
    ['installing', { ...MISSING, next: 'wait_install', reason: 'install_running', session_id: 'ses_1' }, null],
    ['the install stopped', { ...MISSING, reason: 'install_ended', session_id: 'ses_1' }, 'install'],
    ['the install check failed', { ...MISSING, installed: 'unknown', next: 'check_again', reason: 'install_check_failed' }, 'check'],
    ['the list could not be read', { next: 'check_again', reason: 'accounts_unreadable' }, 'check'],
    ['named, not signed in', { ...NAMED }, 'sign-in'],
    ['signing in', { ...NAMED, next: 'wait_sign_in', reason: 'sign_in_running', session_id: 'ses_1' }, null],
    ['the sign-in closed', { ...NAMED, reason: 'sign_in_closed' }, 'sign-in'],
    ['the sign-in timed out', { ...NAMED, reason: 'sign_in_timed_out', session_id: 'ses_1' }, 'sign-in'],
    ['the sign-in check failed', { ...NAMED, next: 'check_again', reason: 'sign_in_check_failed' }, 'check'],
    ['checking', { ...NAMED, next: 'wait_check', reason: 'checking' }, 'check'],
    ['same login', { ...DONE, reason: 'same_login', other_name: 'home' }, 'sign-in'],
    ['a different account', { ...DONE, reason: 'different_account' }, 'sign-in'],
    ['the same folder', { ...DONE, reason: 'same_folder', other_name: 'home', can_replace: false }, 'another'],
    ['same login, in a folder another one uses', { ...DONE, reason: 'same_login', other_name: 'home', can_replace: false }, 'another'],
    ['added', { ...DONE }, 'done'],
    ['agy: sign in', { provider: 'antigravity' }, 'sign-in'],
    ['agy: already added', { provider: 'antigravity', signed_in: 'yes', reason: 'already_added', other_name: 'home' }, 'sign-in'],
    ['agy: signed in, not listed', { provider: 'antigravity', signed_in: 'yes', next: 'add', reason: 'ready_to_add', login_name: 'jo@example.com' }, 'add'],
    ['agy: an old login, not listed', { provider: 'antigravity', signed_in: 'unknown', next: 'sign_in', reason: 'login_seen', login_name: 'jo@example.com' }, 'sign-in'],
    ['agy: open on a login that was there', { provider: 'antigravity', signed_in: 'yes', next: 'wait_sign_in', reason: 'unlisted_waiting', login_name: 'jo@example.com', session_id: 'ses_1' }, 'add'],
    ['agy: saved, now switch', { provider: 'antigravity', signed_in: 'yes', next: 'wait_sign_in', reason: 'already_added', other_name: 'home', session_id: 'ses_1' }, null],
    ['agy: the save failed', { provider: 'antigravity', signed_in: 'yes', next: 'wait_sign_in', reason: 'save_failed', other_name: 'home', session_id: 'ses_1' }, 'sign-in'],
    ['agy: another login showed up', { provider: 'antigravity', signed_in: 'yes', next: 'add', reason: 'login_changed', login_name: 'jo@example.com' }, 'add'],
    ['agy: the login moved', { provider: 'antigravity', signed_in: 'yes', reason: 'login_moved', login_name: 'jo@example.com', session_id: 'ses_1' }, 'sign-in'],
    ['agy: the login moved twice', { provider: 'antigravity', signed_in: 'yes', next: 'add', reason: 'login_moved_again', login_name: 'jo@example.com', session_id: 'ses_1' }, 'add-anyway'],
    ['agy: no login held any more', { provider: 'antigravity', signed_in: 'yes', reason: 'login_unheld', login_name: 'jo@example.com', session_id: 'ses_1' }, 'sign-in'],
    ['agy: a name and no login', { provider: 'antigravity', signed_in: 'unknown', next: 'wait_sign_in', reason: 'no_live_login', login_name: 'jo@example.com', session_id: 'ses_1' }, 'sign-in'],
    ['agy: the keychain refused', { provider: 'antigravity', signed_in: 'unknown', next: 'check_again', reason: 'live_unreadable' }, 'check'],
    ['agy: own status line', { provider: 'antigravity', next: 'check_again', reason: 'owner_statusline' }, 'check'],
    ['agy: add refused', { provider: 'antigravity', signed_in: 'yes', next: 'add', reason: 'add_failed' }, 'add'],
    ['codex: signed in, not listed', { provider: 'codex', signed_in: 'yes', next: 'add', reason: 'ready_to_add' }, 'add'],
];

test('antigravity: an add the keychain refused says to unlock it, and auto-switch says antigravity is switched by hand', () => {
    expect(t(sentenceKey(state({ provider: 'antigravity', reason: 'add_failed', next: 'add' })))).toContain('unlock it');
    expect(t(sentenceKey(state({ provider: 'codex', reason: 'add_failed', next: 'add' })))).not.toContain('keychain');
    expect(t('account_switch.auto.hint', { percent: 90 })).toContain('antigravity accounts you switch by hand');
});

describe('each state draws its sentence and its one main button', () => {
    test.each(SCREENS)('%s', async (_what, extra, main) => {
        const spy = server(state(extra));
        await paint(spy);
        if (extra.provider) await choose(extra.provider);
        const answer = spy.now as ProviderSetup;
        const cli = { claude: 'claude code', codex: 'codex', antigravity: 'antigravity' }[answer.provider];
        expect(text()).toContain(t(sentenceKey(answer), { cli, name: answer.account_name ?? '', other: answer.other_name ?? '', login: answer.login_name ?? '' }));
        expect(spy.calls.filter((call) => !call.startsWith('state'))).toEqual([]);
        const mains = [...document.querySelectorAll<HTMLElement>('[data-guide][data-btn="confirm"]')].map((node) => node.dataset.guide);
        expect(mains).toEqual(main ? [main] : []);
        expect(button('terminal') !== null).toBe(answer.session_id !== null && answer.next !== 'done');
    });
});

describe('the steps', () => {
    test('a missing CLI: install, watched, then it moves on by itself', async () => {
        const spy = server(state(MISSING));
        await paint(spy);
        expect([mark('install'), mark('sign_in'), mark('added')]).toEqual(['now', 'ahead', 'ahead']);
        expect(text()).toContain('run the installer');
        expect(button('install-page')?.getAttribute('href')).toBe('https://vendor.example/install');
        spy.next.install = state({ ...MISSING, next: 'wait_install', reason: 'install_running', session_id: 'ses_1' });
        await press('[data-guide="install"]');
        expect(find('[data-guide-terminal="ses_1"]')).not.toBeNull();
        expect(document.activeElement?.closest('[data-step]')?.getAttribute('data-step')).toBe('install');
        spy.now = state();
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS);
        await settle();
        expect([mark('install'), mark('sign_in')]).toEqual(['done', 'now']);
        expect(find('#ledger-account-name')).not.toBeNull();
    });

    test('a step already true says so', async () => {
        await paint(server(state()));
        expect(find('[data-step="install"]')?.textContent).toContain(t('ledger.guide.mark.already'));
    });

    test('a name is saved, signed in to, and told as added; the list behind is re-read', async () => {
        const spy = server(state());
        await paint(spy);
        typeName('Work Max');
        const id = { account_id: 'work-max', account_name: 'Work Max' };
        spy.next.signIn = state({ ...id, next: 'wait_sign_in', reason: 'sign_in_running', session_id: 'ses_1' });
        await press('[data-ledger="editor-submit"]');
        expect(spy.saved).toEqual([{ id: 'work-max', body: { name: 'Work Max', provider: 'claude', managed: true, color: null } }]);
        expect(spy.calls).toContain('signIn:work-max');
        expect(spy.changed).toHaveLength(1);
        spy.now = state({ ...DONE, ...id });
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS);
        await settle();
        expect(text()).toContain('Work Max is added and signed in.');
        expect(spy.changed).toHaveLength(2);
        spy.next.finish = state();
        await press('[data-guide="another"]');
        expect(spy.calls).toContain('finish');
        expect(find<HTMLInputElement>('#ledger-account-name')?.value).toBe('');
    });

    test('done closes the panel and what it opened', async () => {
        const spy = server(state(DONE));
        await paint(spy);
        await press('[data-guide="done"]');
        expect(find('[data-ledger="editor"]')?.hidden).toBe(true);
        expect(spy.calls.at(-1)).toBe('finish');
    });

    test('a folder the person already has is saved unmanaged and only checked', async () => {
        const spy = server(state({ provider: 'codex' }));
        await paint(spy);
        await choose('codex');
        await press('[data-ledger="advanced"] [data-btn="row"]');
        typeName('side');
        const path = find<HTMLInputElement>('#ledger-account-path')!;
        expect(path.value).toBe('~/.codex');
        path.value = '~/.codex-side';
        path.dispatchEvent(new Event('input', { bubbles: true }));
        await press('[data-ledger="editor-submit"]');
        expect(spy.saved[0]?.body).toEqual({
            name: 'side', provider: 'codex', managed: false, color: null, claude_config_dir: '~/.claude', codex_home: '~/.codex-side',
        });
        expect(spy.calls.filter((call) => call.startsWith('signIn'))).toEqual([]);
    });

    test('a login that just arrived in this panel is added without a press, once', async () => {
        const spy = server(state({ provider: 'antigravity', signed_in: 'yes', next: 'add', reason: 'signed_in_here', login_name: 'jo@example.com' }));
        spy.next.add = state({ ...DONE, provider: 'antigravity' });
        await paint(spy);
        await choose('antigravity');
        expect(spy.calls.filter((call) => call === 'add')).toHaveLength(1);
        expect(text()).toContain('work is added and signed in.');
    });

    test('antigravity signed in all along is offered by name and never added without a press', async () => {
        const spy = server(state({ provider: 'antigravity', signed_in: 'yes', next: 'add', reason: 'ready_to_add', login_name: 'jo@example.com' }));
        spy.next.add = state({ ...DONE, provider: 'antigravity' });
        await paint(spy);
        await choose('antigravity');
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS * 3);
        expect(spy.calls).not.toContain('add');
        expect(text()).toContain('jo@example.com');
        await press('[data-guide="add"]');
        expect(text()).toContain('work is added and signed in.');
    });

    test("antigravity's current login is saved by itself, once, before the way to switch is told", async () => {
        const open = { provider: 'antigravity', signed_in: 'yes', next: 'wait_sign_in', other_name: 'home', session_id: 'ses_1' } as const;
        const spy = server(state({ ...open, reason: 'save_login' }));
        spy.next.signIn = state({ ...open, reason: 'already_added' });
        await paint(spy);
        await choose('antigravity');
        expect(spy.calls.filter((call) => call.startsWith('signIn'))).toEqual(['signIn:null']);
        expect(text()).toContain('home is saved. now type /logout');
    });

    test('a save that failed is tried again, or left out only when the person says so', async () => {
        const spy = server(state({ provider: 'antigravity', next: 'wait_sign_in', reason: 'save_failed', other_name: 'home', session_id: 'ses_1' }));
        await paint(spy);
        await choose('antigravity');
        await press('[data-guide="sign-in"]');
        await press('[data-guide="unsaved"]');
        expect(spy.calls.filter((call) => call.startsWith('signIn'))).toEqual(['signIn:null', 'signIn:null:replace']);
    });

    test('a login not read yet is checked; signing in over it is a second, quiet choice', async () => {
        const spy = server(state({ ...NAMED, next: 'check_again', reason: 'sign_in_check_failed' }));
        await paint(spy);
        await press('[data-guide="check"]');
        expect(spy.calls.filter((call) => call.startsWith('signIn'))).toEqual([]);
        await press('[data-guide="sign-in"]');
        expect(spy.calls).toContain('signIn:work:replace');
        spy.now = state({ ...NAMED, next: 'check_again', reason: 'sign_in_check_failed', can_replace: false });
        await press('[data-guide="check"]');
        expect(button('sign-in')).toBeNull();
    });

    test("codex's own login is offered, and another account can be named instead", async () => {
        const spy = server(state({ provider: 'codex', signed_in: 'yes', next: 'add', reason: 'ready_to_add' }));
        await paint(spy);
        await choose('codex');
        await press('[data-guide="another-login"]');
        expect(find('#ledger-account-name')).not.toBeNull();
        expect(spy.calls).not.toContain('add');
    });

    test('codex added says its launch profiles are ready', async () => {
        const spy = server(state({ provider: 'codex', signed_in: 'yes', next: 'add', reason: 'ready_to_add' }));
        spy.next.add = state({ ...DONE, provider: 'codex' });
        await paint(spy);
        await choose('codex');
        await press('[data-guide="add"]');
        expect(text()).toContain(t('ledger.guide.codex_ready'));
    });

    test('a login already somewhere else can be kept or replaced', async () => {
        const spy = server(state({ ...DONE, reason: 'same_login', other_name: 'home' }));
        spy.next.signIn = state({ ...NAMED, signed_in: 'yes', added: 'yes', next: 'wait_sign_in', reason: 'sign_in_running', session_id: 'ses_2' });
        await paint(spy);
        expect(button('done')?.textContent?.trim()).toBe(t('ledger.guide.do.keep'));
        await press('[data-guide="sign-in"]');
        expect(spy.calls).toContain('signIn:work:replace');
        expect(mark('sign_in')).toBe('now');
    });
});

describe('names', () => {
    test('a blank and an unusable name are refused before the server is asked, and the sentence clears on typing', async () => {
        const spy = server(state());
        await paint(spy);
        await press('[data-ledger="editor-submit"]');
        expect(find('[data-ledger="editor-refusal"]')?.textContent).toContain(t('ledger.editor.name_blank'));
        typeName('###');
        await settle();
        expect(find('[data-ledger="editor-refusal"]')).toBeNull();
        await press('[data-ledger="editor-submit"]');
        expect(find('[data-ledger="editor-refusal"]')?.textContent).toContain(t('ledger.editor.id_blank'));
        expect(spy.saved).toEqual([]);
    });

    test('a name of a finished account is refused, because the write would replace it', async () => {
        const spy = server(state());
        await paint(spy, { taken: ['main'] });
        typeName('main');
        spy.now = state({ ...DONE, account_id: 'main' });
        await press('[data-ledger="editor-submit"]');
        expect(find('[data-ledger="editor-refusal"]')?.textContent).toContain(t('ledger.editor.id_taken', { id: 'main' }));
        expect(spy.saved).toEqual([]);
    });

    test('a name already on the list is said to be there, and going on with it opens no login by itself', async () => {
        const spy = server(state());
        await paint(spy);
        typeName('work');
        spy.now = state({ ...NAMED, next: 'wait_check', reason: 'checking' });
        await press('[data-ledger="editor-submit"]');
        expect(find('[data-guide-exists="work"]')?.textContent).toContain(t('ledger.guide.say.name_exists', { name: 'work' }));
        expect(spy.saved).toEqual([]);
        await press('[data-guide-exists] button');
        expect(text()).toContain(t('ledger.guide.say.checking', { name: 'work' }));
        expect(spy.calls.filter((call) => call.startsWith('signIn'))).toEqual([]);
    });
});

describe('the second review of #3555', () => {
    test.each([
        ['no answer', new TypeError('Failed to fetch')],
        ['an unreadable list', state({ signed_in: 'unknown', added: 'unknown', next: 'check_again', reason: 'accounts_unreadable' })],
    ])('a name that could not be looked up is not added: %s', async (_name, answer) => {
        const spy = server(state());
        await paint(spy);
        typeName('work');
        spy.now = answer;
        await press('[data-ledger="editor-submit"]');
        expect(spy.saved).toEqual([]);
        expect(find('[data-guide-unchecked]')?.textContent).toContain(t('ledger.guide.say.name_unchecked'));
        spy.now = state();
        await press('[data-guide-unchecked] button');
        expect(spy.saved).toHaveLength(1);
    });

    test('a login that cannot be tied to its account offers a fresh look first and going on without it second', async () => {
        const spy = server(state({ provider: 'antigravity', next: 'wait_sign_in', reason: 'save_unsure', session_id: 'ses_1', other_name: 'jo' }));
        await paint(spy);
        await choose('antigravity');
        expect(text()).toContain(t('ledger.guide.say.save_unsure', { other: 'jo' }));
        expect(button('sign-in')?.textContent?.trim()).toBe(t('ledger.guide.do.reopen_agy'));
        expect(spy.calls.filter((call) => call.startsWith('signIn'))).toEqual([]);
        await press('[data-guide="unsaved"]');
        expect(spy.calls).toContain('signIn:null:replace');
    });

    test('an expired reading checks again first, and signing in again is the quiet choice', async () => {
        const spy = server(state({ ...NAMED, signed_in: 'unknown', next: 'check_again', reason: 'sign_in_expired' }));
        await paint(spy);
        expect(button('check')?.textContent?.trim()).toBe(t('ledger.guide.do.check'));
        expect(button('sign-in')?.textContent?.trim()).toBe(t('ledger.guide.do.sign_in_anyway'));
    });

    test('an expired login that can only be renewed in the tool says so, and only checks again', async () => {
        const spy = server(state({ ...NAMED, signed_in: 'unknown', next: 'check_again', reason: 'sign_in_expired', can_replace: false }));
        await paint(spy);
        expect(text()).toContain('sign in from claude code itself');
        expect(button('check')?.textContent?.trim()).toBe(t('ledger.guide.do.check'));
        expect(button('sign-in')).toBeNull();
    });

    test('a process list that cannot be read is said plainly, with check again and cancel and no way to open another session', async () => {
        const spy = server(state({ provider: 'antigravity', signed_in: 'unknown', added: 'unknown', next: 'wait_check', reason: 'processes_unreadable' }));
        await paint(spy);
        await choose('antigravity');
        expect(text()).toContain('carnivore cannot read what is running on this computer');
        const offered = [...document.querySelectorAll<HTMLElement>('.guide__actions [data-guide]')].map((node) => node.dataset.guide);
        expect(offered).toEqual(['check', 'cancel']);
    });

    test('after a second miss going on without the save comes first, and one more look second', async () => {
        const spy = server(state({ provider: 'antigravity', next: 'wait_sign_in', reason: 'save_unsure_again', session_id: 'ses_1', other_name: 'jo' }));
        await paint(spy);
        await choose('antigravity');
        const offered = [...document.querySelectorAll<HTMLElement>('.guide__actions [data-guide]')].map((node) => node.dataset.guide);
        expect(offered.slice(0, 2)).toEqual(['unsaved', 'sign-in']);
        await press('[data-guide="unsaved"]');
        expect(spy.calls).toContain('signIn:null:replace');
    });
});

describe('antigravity holds no login the panel can add as it is', () => {
    const agy = { provider: 'antigravity', login_name: 'jo@example.com', session_id: 'ses_1' } as const;

    test('a login that moved twice is added only by the press that says so', async () => {
        const spy = server(state({ ...agy, signed_in: 'yes', next: 'add', reason: 'login_moved_again' }));
        await paint(spy);
        await choose('antigravity');
        expect(spy.calls.some((call) => call.startsWith('add'))).toBe(false);
        expect(button('sign-in')?.textContent).toContain(t('ledger.guide.do.reopen_agy'));
        await press('[data-guide="add-anyway"]');
        expect(spy.calls.filter((call) => call.startsWith('add'))).toEqual(['add:anyway']);
    });

    test.each(['no_live_login', 'login_unheld'] as const)('%s offers no add, only antigravity again', async (reason) => {
        const spy = server(state({ ...agy, next: 'wait_sign_in', reason }));
        await paint(spy);
        await choose('antigravity');
        expect(button('add')).toBeNull();
        expect(button('sign-in')?.textContent).toContain(t('ledger.guide.do.reopen_agy'));
        await press('[data-guide="sign-in"]');
        expect(spy.calls).toContain('signIn:null');
    });
});

describe('a call that fails is a sentence and a button, never its own text', () => {
    test.each([
        ['unreachable', new TypeError('Failed to fetch')],
        ['signed_out', refused(401)],
        ['action_failed', refused(500)],
        ['profile_failed', refused(409, 'agy_no_profile')],
        ['folder_failed', refused(409, 'managed_dir_unavailable')],
        ['name_refused', refused(422)],
    ] as const)('%s', async (problem, error) => {
        const spy = server(state(NAMED));
        spy.next.signIn = error;
        await paint(spy);
        await press('[data-guide="sign-in"]');
        const said = find(`[data-guide-problem="${problem}"]`);
        expect(said?.getAttribute('role')).toBe('alert');
        expect(said?.textContent).toContain(t(`ledger.guide.problem.${problem}`));
        expect(said?.querySelector('button')).not.toBeNull();
        expect(text()).not.toMatch(/HTTP|Traceback|fetch|_/);
    });

    test('a press that failed stays said while the panel keeps looking, until the person acts', async () => {
        const open = { provider: 'antigravity', next: 'wait_sign_in', session_id: 'ses_1', login_name: 'jo@example.com' } as const;
        const spy = server(state({ ...open, reason: 'unlisted_waiting' }));
        spy.next.add = refused(500);
        await paint(spy);
        await choose('antigravity');
        await press('[data-guide="add"]');
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS * 3);
        await settle();
        expect(find('[data-guide-problem="action_failed"]')).not.toBeNull();
        spy.next.add = state({ ...DONE, provider: 'antigravity' });
        await press('[data-guide-problem] button');
        expect(spy.calls.filter((call) => call === 'add')).toHaveLength(2);
        expect(find('[data-guide-problem]')).toBeNull();
    });

    test('FastAPI detail codes read the same as the app fetch', () => {
        expect(problemOf({ status: 409, detail: { code: 'managed_dir_unavailable' } })).toBe('folder_failed');
    });

    test('try again repeats what failed, and what was typed stays', async () => {
        const spy = server(state());
        spy.next.save = refused(500);
        await paint(spy);
        typeName('work');
        await press('[data-ledger="editor-submit"]');
        expect(find<HTMLInputElement>('#ledger-account-name')?.value).toBe('work');
        spy.next.save = undefined;
        spy.next.signIn = state({ ...NAMED, next: 'wait_sign_in', reason: 'sign_in_running', session_id: 'ses_1' });
        await press('[data-guide-problem] button');
        expect(spy.saved).toHaveLength(1);
        expect(find('[data-guide-problem]')).toBeNull();
        expect(mark('sign_in')).toBe('now');
    });

    test('a first read that fails offers the retry, and a waiting step heals by itself', async () => {
        const spy = server(new TypeError('Failed to fetch'));
        await paint(spy);
        expect(find('[data-step]')).toBeNull();
        spy.now = state({ ...NAMED, next: 'wait_sign_in', reason: 'sign_in_running', session_id: 'ses_1' });
        await press('[data-guide-problem] button');
        const waiting = spy.now;
        spy.now = new TypeError('Failed to fetch');
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS);
        await settle();
        expect(find('[data-guide-problem="unreachable"]')).not.toBeNull();
        spy.now = waiting;
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS);
        await settle();
        expect(find('[data-guide-problem]')).toBeNull();
    });

    test('an account that went away starts over instead of asking for it again', async () => {
        const spy = server(state(NAMED));
        spy.next.signIn = refused(404, 'not_found');
        await paint(spy);
        await press('[data-guide="sign-in"]');
        spy.now = state();
        await press('[data-guide-problem] button');
        expect(spy.calls.at(-1)).toBe('state:claude:null');
        expect(find('#ledger-account-name')).not.toBeNull();
    });
});

describe('waiting', () => {
    const WAITING = state({ ...NAMED, next: 'wait_sign_in', reason: 'sign_in_running', session_id: 'ses_1' });

    test('nothing is asked on a step that waits for the person, when closed, or from a hidden tab', async () => {
        const still = server(state());
        await paint(still);
        const asked = still.calls.length;
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS * 5);
        expect(still.calls).toHaveLength(asked);
        unmount(panel as never);
        document.body.innerHTML = '';

        const spy = server(WAITING);
        await paint(spy);
        const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
        const before = spy.calls.length;
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS * 3);
        expect(spy.calls).toHaveLength(before);
        hidden.mockRestore();
        await press('.oc-card__toggle');
        await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS * 3);
        expect(spy.calls).toHaveLength(before);
    });

    test('the full terminal opens and the screen steps aside; a reopened panel comes back to the same provider', async () => {
        const spy = server({ ...WAITING, provider: 'codex' });
        await paint(spy);
        await choose('codex');
        await press('[data-guide="terminal"]');
        expect([spy.opened, spy.closed]).toEqual([['ses_1'], 1]);
        unmount(panel as never);
        document.body.innerHTML = '';
        await paint(spy);
        expect(find<HTMLSelectElement>('#ledger-account-provider')?.value).toBe('codex');
        expect(find('[data-guide-terminal="ses_1"]')).not.toBeNull();
    });

    test('cancel closes what was opened', async () => {
        const spy = server(WAITING);
        await paint(spy);
        await press('[data-guide="cancel"]');
        expect(spy.calls.at(-1)).toBe('finish');
        expect(find('[data-ledger="editor"]')?.hidden).toBe(true);
    });

    test('cancel names only a row this panel added itself', async () => {
        const spy = server(state());
        await paint(spy);
        typeName('work');
        spy.next.signIn = { ...WAITING };
        await press('[data-ledger="editor-submit"]');
        unmount(panel as never);
        document.body.innerHTML = '';
        await paint(spy);
        await press('[data-guide="cancel"]');
        expect(spy.calls.at(-1)).toBe('finish:work');
        expect(spy.changed).toHaveLength(2);
    });

    test('an answer for the provider that was left is dropped', async () => {
        const spy = server(state());
        let release: (value: ProviderSetup) => void = () => {};
        spy.host.guide!.state = (provider) =>
            provider === 'claude' ? new Promise((resolve) => (release = resolve)) : Promise.resolve(state({ ...MISSING, provider }));
        await paint(spy);
        await choose('codex');
        release(state(DONE));
        await settle();
        expect(text()).toContain('codex is not on this computer yet');
    });
});

test('an empty list opens the panel and the first account does not close it', async () => {
    const spy = server(state());
    const target = document.body.appendChild(document.createElement('div'));
    const props = $state({ host: spy.host, taken: [], startOpen: true, onChanged: () => {}, t });
    panel = mount(GuidedAdd, { target, props }) as never;
    await settle();
    expect(find('[data-ledger="editor"]')?.hidden).toBe(false);
    props.startOpen = false;
    await settle();
    expect(find('[data-ledger="editor"]')?.hidden).toBe(false);
    typeName('a');
    await settle();
    expect(find('[data-ledger="editor"]')?.hidden).toBe(false);
});

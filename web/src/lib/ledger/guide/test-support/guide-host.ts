import type { AccountBody, ProviderKind } from '../../accounts-model';
import type { LedgerHost } from '../../ledger-host';
import type { ProviderSetup } from '../guide-model';

export function state(extra: Partial<ProviderSetup> = {}): ProviderSetup {
    return {
        provider: 'claude', installed: 'yes', signed_in: 'no', added: 'no', next: 'sign_in', reason: 'sign_in_needed',
        install_command: 'run the installer', install_page: 'https://vendor.example/install', session_id: null, account_id: null,
        account_name: null, other_name: null, login_name: null, can_replace: true, ...extra,
    };
}

export const MISSING = { installed: 'no', signed_in: 'unknown', added: 'unknown', next: 'install', reason: 'not_installed' } as const;
export const NAMED = { account_id: 'work', account_name: 'work' } as const;
export const DONE = { ...NAMED, signed_in: 'yes', added: 'yes', next: 'done', reason: 'added' } as const;

export type Answer = ProviderSetup | Error;

export function server(first: Answer) {
    const spy = {
        now: first,
        next: {} as Partial<Record<'install' | 'signIn' | 'add' | 'finish' | 'save', Answer>>,
        calls: [] as string[],
        saved: [] as Array<{ id: string; body: AccountBody }>,
        changed: [] as string[],
        opened: [] as string[],
        closed: 0,
    };
    const give = (answer: Answer) => (answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer));
    const act = (name: 'install' | 'signIn' | 'add' | 'finish') => {
        const answer = spy.next[name];
        if (answer && !(answer instanceof Error)) spy.now = answer;
        return give(answer ?? spy.now);
    };
    const host = {
        saveAccount: (id: string, body: AccountBody) => {
            spy.calls.push('save');
            if (spy.next.save instanceof Error) return Promise.reject(spy.next.save);
            spy.saved.push({ id, body });
            return Promise.resolve({});
        },
        openSession: (id: string) => Promise.resolve(void spy.opened.push(id)),
        setupCodexProfiles: () => Promise.resolve({ profiles_ready: true }),
        guide: {
            state: (provider: ProviderKind, id: string | null) => (spy.calls.push(`state:${provider}:${id}`), give(spy.now)),
            install: () => (spy.calls.push('install'), act('install')),
            signIn: (_p: ProviderKind, id: string | null, replace: boolean) => (spy.calls.push(`signIn:${id}${replace ? ':replace' : ''}`), act('signIn')),
            add: (_p: ProviderKind, anyway: boolean) => (spy.calls.push(anyway ? 'add:anyway' : 'add'), act('add')),
            finish: (_p: ProviderKind, created: string | null) => (spy.calls.push(created ? `finish:${created}` : 'finish'), act('finish')),
        },
    } as unknown as LedgerHost;
    return Object.assign(spy, { host });
}

export const refused = (status: number, code?: string) => Object.assign(new Error(`HTTP ${status} Traceback at line 3`), { status, code });

import { accountBody, slugFromName, type AccountDraft, type ProviderKind } from '../accounts-model';
import type { LedgerHost } from '../ledger-host';
import { isWaiting, problemOf, type GuideHost, type ProviderSetup, type SetupProblem } from './guide-model';

let lastProvider: ProviderKind = 'claude';

const CREATED_KEY = 'carnivore.guide.created.';

function setCreated(provider: ProviderKind, id: string | null): void {
    try {
        if (id) sessionStorage.setItem(CREATED_KEY + provider, id);
        else sessionStorage.removeItem(CREATED_KEY + provider);
    } catch {
    }
}

function createdBy(provider: ProviderKind): string | null {
    try {
        return sessionStorage.getItem(CREATED_KEY + provider);
    } catch {
        return null;
    }
}

export function resetGuideMemory(): void {
    lastProvider = 'claude';
    for (const provider of ['claude', 'codex', 'antigravity'] as const) setCreated(provider, null);
}

export class GuideFlow {
    provider = $state<ProviderKind>(lastProvider);
    accountId = $state<string | null>(null);
    setup = $state<ProviderSetup | null>(null);
    problem = $state<SetupProblem | null>(null);
    busy = $state(false);
    before = $state({ installed: false, signedIn: false });
    profilesReady = $state(false);
    readonly waiting = $derived(isWaiting(this.setup));

    #call = 0;
    #kept = false;
    #again: () => Promise<void> = () => this.refresh();
    readonly #host: LedgerHost;
    readonly #changed: (provider: ProviderKind) => void | Promise<void>;

    constructor(host: LedgerHost, changed: (provider: ProviderKind) => void | Promise<void>) {
        this.#host = host;
        this.#changed = changed;
    }

    async choose(provider: ProviderKind): Promise<void> {
        this.provider = lastProvider = provider;
        this.accountId = null;
        this.setup = null;
        this.#say(null);
        await this.refresh();
        const found = this.setup as ProviderSetup | null;
        this.before = { installed: found?.installed === 'yes', signedIn: found?.signed_in === 'yes' };
    }

    refresh(): Promise<void> {
        return this.#run((guide) => guide.state(this.provider, this.accountId), true);
    }

    install(): Promise<void> {
        return this.#act((guide) => guide.install(this.provider));
    }

    signIn(replace = false): Promise<void> {
        return this.#act((guide) => guide.signIn(this.provider, this.accountId, replace));
    }

    check(): Promise<void> {
        this.#say(null);
        return this.refresh();
    }

    add(anyway = false): Promise<void> {
        return this.#act((guide) => guide.add(this.provider, anyway));
    }

    addNamed(draft: AccountDraft): Promise<void> {
        return this.#act(async (guide) => {
            const id = slugFromName(draft.name);
            await this.#host.saveAccount(id, accountBody(draft));
            this.accountId = id;
            if (draft.managed) setCreated(draft.provider, id);
            await this.#changed(draft.provider);
            return draft.managed ? guide.signIn(draft.provider, id, false) : guide.state(draft.provider, id);
        });
    }

    /* could not look */
    async existing(id: string): Promise<ProviderSetup | null | 'unchecked'> {
        const found = await this.#host.guide?.state(this.provider, id).catch(() => null);
        if (!found || found.installed !== 'yes' || found.reason === 'accounts_unreadable') return 'unchecked';
        return found.account_id === id ? found : null;
    }

    take(id: string): Promise<void> {
        this.accountId = id;
        return this.check();
    }

    async finish(canceled = false): Promise<void> {
        const provider = this.provider;
        const mine = canceled ? createdBy(provider) : null;
        setCreated(provider, null);
        this.#call += 1;
        this.accountId = null;
        this.setup = null;
        this.#say(null);
        this.busy = false;
        await this.#host.guide?.finish(provider, mine).catch(() => null);
        if (mine) await this.#changed(provider);
    }

    #say(problem: SetupProblem | null, kept = false): void {
        this.problem = problem;
        this.#kept = problem !== null && kept;
    }

    again(): Promise<void> {
        return this.#again();
    }

    async #landed(call: number): Promise<void> {
        await this.#changed(this.provider);
        if (this.provider !== 'codex') return;
        const made = await this.#host.setupCodexProfiles?.().catch(() => null);
        if (call === this.#call) this.profilesReady = made?.profiles_ready === true;
    }

    #act(work: (guide: GuideHost) => Promise<ProviderSetup>): Promise<void> {
        return this.busy ? Promise.resolve() : this.#run(work, false);
    }

    async #run(work: (guide: GuideHost) => Promise<ProviderSetup>, quiet: boolean): Promise<void> {
        const guide = this.#host.guide;
        if (quiet && this.busy) return;
        const call = ++this.#call;
        if (!quiet || !this.#kept) this.#again = () => this.#run(work, quiet);
        if (!quiet) this.busy = true;
        try {
            if (!guide) throw new Error('no_setup_routes');
            const answer = await work(guide);
            if (call !== this.#call) return;
            const landed = answer.next === 'done' && this.setup?.next !== 'done';
            this.setup = answer;
            this.accountId = answer.account_id ?? this.accountId;
            if (!quiet || !this.#kept || landed) this.#say(null);
            if (landed) await this.#landed(call);
        } catch (error) {
            if (call !== this.#call) return;
            if (quiet && this.#kept) return;
            this.#say(problemOf(error), !quiet);
            if ((error as { status?: unknown } | null)?.status === 404) {
                this.accountId = null;
                this.#again = () => this.refresh();
            }
        } finally {
            if (!quiet && call === this.#call) this.busy = false;
        }
    }
}

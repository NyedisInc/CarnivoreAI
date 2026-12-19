import { authFetch } from '../../opscenter/api/auth.svelte';
import { autoSleep, autoSleepActivity, saveAutoSleep, saveUnreadPolicy } from '../auto-sleep/auto-sleep-store.svelte';
import { settingById, type ConfigField } from './settings-registry';
import { failureReason } from '../errors/failure-reason';

export interface MaskedSecret {
    configured: boolean;
}

export interface SettingsSummary {
    workspace?: { development_root?: string; default_shell?: string; default_editor?: string; codex_fold_commands?: boolean; env?: Record<string, string> };
    server_prefs?: { bind_host?: string; effective_bind_host?: string | null; tls_preferred?: boolean; developer_mode?: boolean };
    server?: { host?: string; wildcard_bind?: boolean };
    notifications?: Record<string, unknown>;
    workspace_warnings?: string[] | null;
}

export type SettingsPatch = Partial<Record<ConfigField['group'], Record<string, unknown>>>;

export interface EnvRow {
    name: string;
    value: string;
}

export type RowStatus = { state: 'saving' } | { state: 'saved' } | { state: 'error'; message: string };

export interface SettingsDocApi {
    get(): Promise<SettingsSummary>;
    patch(body: SettingsPatch): Promise<SettingsSummary>;
    saveMinutes(minutes: number): Promise<boolean>;
    minutes(): { value: number; min: number; max: number } | null;
    saveUnreadMinutes?(minutes: number): Promise<boolean>;
    unreadMinutes?(): number | null;
    minutesError?(): string | null;
}

export const SAVED_MARK_MS = 2400;

const defaultApi: SettingsDocApi = {
    get: () => authFetch<SettingsSummary>('/config/settings'),
    patch: (body) => authFetch<SettingsSummary>('/config/settings', { method: 'PATCH', body: JSON.stringify(body) }),
    saveMinutes: (minutes) => saveAutoSleep(autoSleep.data?.enabled ?? true, minutes),
    saveUnreadMinutes: (minutes) => saveUnreadPolicy({ unread_idle_minutes: minutes }),
    unreadMinutes: () => autoSleep.data?.unread_idle_minutes ?? null,
    minutesError: () => autoSleepActivity.error,
    minutes: () => {
        const data = autoSleep.data;
        return data ? { value: data.idle_minutes, min: data.min_idle_minutes, max: data.max_idle_minutes } : null;
    },
};

export function envMap(rows: readonly EnvRow[]): Record<string, string> {
    const out: Record<string, string> = {};
    for (const row of rows) {
        const name = row.name.trim();
        if (name) out[name] = row.value;
    }
    return out;
}

function envKey(map: Record<string, string>): string {
    return JSON.stringify(Object.keys(map).sort().map((k) => [k, String(map[k] ?? '')]));
}

export function envRows(map: Record<string, string> | undefined): EnvRow[] {
    const rows = Object.keys(map ?? {}).sort().map((name) => ({ name, value: String(map?.[name] ?? '') }));
    return rows.length ? rows : [{ name: '', value: '' }];
}

/* address in force */
export function bindState(saved: string, effective: string | null | undefined): 'unmeasured' | 'unset' | 'in-force' | 'pending' {
    if (!effective) return 'unmeasured';
    if (!saved) return 'unset';
    return saved === effective ? 'in-force' : 'pending';
}

const MINUTES_IDS: readonly string[] = ['auto_sleep_minutes', 'auto_sleep_unread_minutes'];

export class SettingsDoc {
    summary = $state<SettingsSummary | null>(null);
    loadError = $state<string | null>(null);
    drafts = $state<Record<string, unknown>>({});
    warnings = $state<string[]>([]);
    status = $state<Record<string, RowStatus>>({});

    readonly #api: SettingsDocApi;
    readonly #timers = new Map<string, ReturnType<typeof setTimeout>>();
    readonly #uncommitted = new Set<string>();
    #queue: Promise<unknown> = Promise.resolve();

    constructor(api: SettingsDocApi = defaultApi) {
        this.#api = api;
    }

    async load(): Promise<void> {
        try {
            this.summary = await this.#api.get();
            this.loadError = null;
        } catch (error) {
            this.loadError = failureReason(error);
        }
    }

    seed(id: string): unknown {
        const def = settingById(id);
        const s = this.summary ?? {};
        if (!def) return undefined;
        const control = def.control;
        if (control.kind === 'text') return String((s[control.field.group] as Record<string, unknown> | undefined)?.[control.field.key] ?? '');
        if (control.kind === 'secret') return '';
        if (control.kind === 'env') return envRows(s.workspace?.env);
        if (control.kind === 'bind') return s.server_prefs?.bind_host ?? '';
        if (control.kind === 'auto-sleep-minutes') return this.#api.minutes()?.value ?? null;
        if (control.kind === 'auto-sleep-unread-minutes') return this.#api.unreadMinutes?.() ?? null;
        return undefined;
    }

    value(id: string): unknown {
        return id in this.drafts ? this.drafts[id] : this.seed(id);
    }

    #differs(id: string, value: unknown): boolean {
        const def = settingById(id);
        if (!def) return false;
        if (def.control.kind === 'env') {
            return envKey(envMap(value as EnvRow[])) !== envKey(envMap(this.seed(id) as EnvRow[]));
        }
        if (def.control.kind === 'secret') return value !== '';
        return value !== this.seed(id);
    }

    #holds(id: string, value: unknown): boolean {
        if (this.#differs(id, value)) return true;
        if (settingById(id)?.control.kind !== 'env') return false;
        const rows = value as EnvRow[];
        return rows.some((row) => !row.name.trim()) && JSON.stringify(rows) !== JSON.stringify(this.seed(id));
    }

    setDraft(id: string, value: unknown): void {
        const next = { ...this.drafts };
        if (this.#holds(id, value)) {
            next[id] = value;
            this.#uncommitted.add(id);
        } else {
            delete next[id];
            this.#uncommitted.delete(id);
        }
        this.drafts = next;
    }

    isEdited(id: string): boolean {
        return id in this.drafts && this.#differs(id, this.drafts[id]);
    }

    get unresolvedIds(): string[] {
        const invalid = this.invalidIds;
        return Object.keys(this.drafts).filter((id) => invalid.includes(id) || this.status[id]?.state === 'error');
    }

    get invalidIds(): string[] {
        const bad: string[] = [];
        const range = this.#api.minutes();
        if (!range) return bad;
        for (const id of MINUTES_IDS) {
            if (!(id in this.drafts)) continue;
            const n = Number(this.drafts[id]);
            if (!Number.isInteger(n) || n < range.min || n > range.max) bad.push(id);
        }
        return bad;
    }

    patchFor(id: string, value: unknown): SettingsPatch {
        const control = settingById(id)?.control;
        const body: SettingsPatch = {};
        const put = (field: ConfigField, v: unknown): void => {
            (body[field.group] ??= {})[field.key] = v;
        };
        if (control?.kind === 'text' || control?.kind === 'secret') put(control.field, value);
        else if (control?.kind === 'env') put({ group: 'workspace', key: 'env' }, envMap(value as EnvRow[]));
        else if (control?.kind === 'bind') put({ group: 'server_prefs', key: 'bind_host' }, value);
        return body;
    }

    #mark(id: string, status: RowStatus | null): void {
        const timer = this.#timers.get(id);
        if (timer) clearTimeout(timer);
        const next = { ...this.status };
        if (status) next[id] = status;
        else delete next[id];
        this.status = next;
        if (status?.state === 'saved') {
            this.#timers.set(id, setTimeout(() => this.#mark(id, null), SAVED_MARK_MS));
        }
    }

    #settle(id: string, sent: string): void {
        if (!(id in this.drafts) || JSON.stringify(this.drafts[id]) !== sent) return;
        const keep = settingById(id)?.control.kind === 'env' && this.#holds(id, this.drafts[id]);
        if (keep) return;
        const rest = { ...this.drafts };
        delete rest[id];
        this.drafts = rest;
    }

    commit(id: string): Promise<boolean> {
        this.#uncommitted.delete(id);
        const run = this.#queue.then(() => this.#write(id));
        this.#queue = run;
        return run;
    }

    flush(id: string): void {
        if (this.#uncommitted.has(id)) void this.commit(id);
    }

    revert(id: string): void {
        this.#uncommitted.delete(id);
        if (id in this.drafts) {
            const rest = { ...this.drafts };
            delete rest[id];
            this.drafts = rest;
        }
        if (this.status[id]?.state === 'error') this.#mark(id, null);
    }

    async #write(id: string): Promise<boolean> {
        if (!(id in this.drafts)) return true;
        const value = this.drafts[id];
        const sent = JSON.stringify(value);
        if (!this.#differs(id, value)) {
            this.#settle(id, sent);
            return true;
        }
        if (this.invalidIds.includes(id)) return false;
        this.#mark(id, { state: 'saving' });
        try {
            await this.#send(id, value);
            this.#settle(id, sent);
            this.#mark(id, { state: 'saved' });
            return true;
        } catch (error) {
            this.#mark(id, { state: 'error', message: failureReason(error) });
            return false;
        }
    }

    async #send(id: string, value: unknown): Promise<void> {
        if (MINUTES_IDS.includes(id)) {
            const write = id === 'auto_sleep_minutes' ? this.#api.saveMinutes : this.#api.saveUnreadMinutes;
            if (!write) throw new Error(id);
            if (!(await write.call(this.#api, Number(value)))) throw new Error(this.#api.minutesError?.() ?? id);
            return;
        }
        this.summary = await this.#api.patch(this.patchFor(id, value));
        this.warnings = this.summary?.workspace_warnings ?? [];
    }

    discard(): void {
        this.drafts = {};
        this.#uncommitted.clear();
        for (const id of Object.keys(this.status)) {
            if (this.status[id]?.state === 'error') this.#mark(id, null);
        }
    }

    async applyToggle(id: string, field: ConfigField, value: boolean): Promise<boolean> {
        this.#mark(id, { state: 'saving' });
        try {
            this.summary = await this.#api.patch({ [field.group]: { [field.key]: value } });
            this.#mark(id, { state: 'saved' });
            return true;
        } catch (error) {
            this.#mark(id, { state: 'error', message: failureReason(error) });
            return false;
        }
    }

    async track(id: string, run: () => Promise<string | null>): Promise<void> {
        this.#mark(id, { state: 'saving' });
        const why = await run();
        this.#mark(id, why ? { state: 'error', message: why } : { state: 'saved' });
    }
}

export const settingsDoc = new SettingsDoc();

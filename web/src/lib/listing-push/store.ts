import { switchTiming } from '../switch-timing';

export interface CollectionState {
    rows: Record<string, unknown>[];
    ok: boolean;
    status: number | null;
    detail: unknown;
    meta: Record<string, unknown>;
}

export interface CollectionChange {
    upsert?: Array<{
        key: string;
        fields?: Record<string, unknown>;
        nested?: Record<string, Record<string, unknown>>;
        drop?: string[];
    }>;
    remove?: string[];
    order?: string[];
    status?: { ok: boolean; status: number | null; detail: unknown; meta: Record<string, unknown> };
}

export interface DeltaFrame {
    type: 'listing.delta';
    stream: string;
    seq: number;
    changes: Record<string, CollectionChange>;
}

export interface StatusNoticeFrame {
    type: 'session.status';
    session_id: string;
    activity_status?: string;
    unread?: boolean;
    startup_gate?: string | null;
}

export interface Snapshot {
    stream: string;
    seq: number;
    collections: Record<string, CollectionState>;
}

export const LIVENESS = '$live';

export const PROVISIONAL_FIELDS: Readonly<Record<string, unknown>> = {
    provisional: true,
    activity_status: 'unknown',
    status_source: 'none',
    startup_gate: null,
    unread: null,
    ...Object.fromEntries([
        'usage_limit', 'login_expired', 'stuck', 'stuck_expected', 'parked_summary', 'activity_hint', 'prompt_suggestion',
        'subagents_state', 'subagents_running', 'subagents_total', 'subagents_stalled', 'workflow_active', 'stalled_agents',
        'timers_state', 'timers_live', 'timers_next_fire_at', 'background_open', 'background_processes', 'local_servers',
        'sleep_hold', 'sleep_verdict', 'agent_update', 'codex_helpers', 'mcp_health', 'rotate_offer', 'running_context_used_pct',
        'stats',
    ].map((field) => [field, null])),
};

const LIVE_ROW_COLLECTIONS: ReadonlySet<string> = new Set(['list', 'companions']);

export const PROVISIONAL_WINDOW_MS = 15000;

export const PROVISIONAL_CLOSED_MS = 4000;

const KEY_OF: Record<string, (row: Record<string, unknown>) => string | null> = {
    list: (row) => {
        const session = row.session as { id?: unknown } | null | undefined;
        return session && typeof session.id === 'string' ? session.id : null;
    },
    attachable: (row) => (typeof row.name === 'string' ? row.name : null),
};

function keyOf(name: string, row: Record<string, unknown>): string | null {
    const fn = KEY_OF[name];
    if (fn) return fn(row);
    return typeof row.session_uuid === 'string' ? row.session_uuid : null;
}

function withAsleep<T>(records: T[], asleep: T[]): T[] {
    type Row = { id?: number; session_uuid?: string };
    const held = new Set(records.map((row) => (row as Row).session_uuid));
    const extra = asleep.filter((row) => !held.has((row as Row).session_uuid));
    if (!extra.length) return records;
    return [...records, ...extra].sort((a, b) => Number((b as Row).id ?? 0) - Number((a as Row).id ?? 0));
}

function cloneRow(row: Record<string, unknown>): Record<string, unknown> {
    const copy: Record<string, unknown> = { ...row };
    const session = copy.session;
    if (session && typeof session === 'object' && !Array.isArray(session)) {
        copy.session = { ...(session as Record<string, unknown>) };
    }
    return copy;
}

function cloneShallow<T extends Record<string, unknown>>(value: T): T {
    return { ...value };
}

export interface StoreDeps {
    fetchSnapshot(): Promise<Snapshot>;
    setTimer?(fn: () => void, ms: number): unknown;
    clearTimer?(handle: unknown): void;
    random?(): number;
}

export type ChangeListener = (names: string[]) => void;

export const RESYNC_RETRY_MS = 5000;
export const LANDING_MS = 100;

export const RESYNC_RETRY_MAX_MS = 60000;

export const RESYNC_JITTER_MS = 300;

export class ListingStore {
    private stream: string | null = null;
    private seq = 0;
    private live = false;
    private syncing: Promise<void> | null = null;
    private buffered: DeltaFrame[] = [];
    private collections = new Map<string, { byKey: Map<string, Record<string, unknown>>; order: string[]; status: Omit<CollectionState, 'rows'> }>();
    private listeners = new Set<ChangeListener>();
    private retry: unknown = null;
    private retryFailures = 0;
    private jitterTimer: unknown = null;
    private jitterRun: Promise<void> | null = null;
    private hasSynced = false;
    private cached: Snapshot | null = null;
    private cachedUntil = 0;

    constructor(private readonly deps: StoreDeps) {}

    isLive(): boolean {
        return this.live;
    }

    sessionField(id: string, field: 'activity_status' | 'agent_family'): string | null | undefined {
        const held = this.live && this.collections.get('list');
        if (!held || !held.status.ok) return undefined;
        const value = held.byKey.get(id)?.[field];
        return typeof value === 'string' ? value : null;
    }

    rows<T = Record<string, unknown>>(name: string): T[] | null {
        const own = this.held<T>(name);
        const asleep = own && name === 'records' ? this.held<T>('asleep') : null;
        return own && asleep ? withAsleep(own, asleep) : own;
    }

    private held<T>(name: string): T[] | null {
        if (!this.live) return null;
        const held = this.collections.get(name);
        if (!held || !held.status.ok) return null;
        const out: Record<string, unknown>[] = [];
        for (const key of held.order) {
            const row = held.byKey.get(key);
            if (row) out.push(cloneRow(row));
        }
        return out as T[];
    }

    snapshot(): Snapshot | null {
        if (!this.live || this.stream === null) return null;
        const collections: Record<string, CollectionState> = {};
        for (const [name, held] of this.collections) {
            if (!held.status.ok) continue;
            const rows: Record<string, unknown>[] = [];
            for (const key of held.order) {
                const row = held.byKey.get(key);
                if (row) rows.push(row);
            }
            collections[name] = {
                rows,
                ok: held.status.ok,
                status: held.status.status,
                detail: held.status.detail,
                meta: cloneShallow(held.status.meta),
            };
        }
        return { stream: this.stream, seq: this.seq, collections };
    }

    hydrate(snap: Snapshot | null): void {
        if (this.hasSynced || !snap || typeof snap !== 'object' || !snap.collections) return;
        if (!['list', 'asleep', 'attachable', 'companions'].some((name) => snap.collections[name]?.rows?.length)) return;
        this.cached = snap;
        this.cachedUntil = Date.now() + PROVISIONAL_WINDOW_MS;
    }

    provisionalRows<T = Record<string, unknown>>(name: string): T[] | null {
        if (this.live || this.hasSynced || !this.cached) return null;
        if (!this.syncing && Date.now() > this.cachedUntil) {
            this.cached = null;
            return null;
        }
        const col = this.cached.collections[name];
        if (!col || col.ok === false || !Array.isArray(col.rows)) return null;
        const asleep = name === 'records' ? this.cached.collections.asleep : undefined;
        const rows = asleep && asleep.ok !== false && Array.isArray(asleep.rows) ? withAsleep(col.rows, asleep.rows) : col.rows;
        return rows.map((row) => (
            LIVE_ROW_COLLECTIONS.has(name) ? { ...cloneRow(row), ...PROVISIONAL_FIELDS } : { ...cloneRow(row), provisional: true }
        )) as T[];
    }

    meta(name: string): Record<string, unknown> | null {
        if (!this.live) return null;
        const held = this.collections.get(name);
        return held && held.status.ok ? cloneShallow(held.status.meta || {}) : null;
    }

    onChange(fn: ChangeListener): () => void {
        this.listeners.add(fn);
        return () => this.listeners.delete(fn);
    }

    hello(): Promise<void> {
        return this.hasSynced ? this.resyncJittered() : this.resync();
    }

    closed(): void {
        this.cachedUntil = Math.min(this.cachedUntil, Date.now() + PROVISIONAL_CLOSED_MS);
        this.cancelJitter();
        this.syncing = null;
        this.buffered = [];
        this.setLive(false);
    }

    frame(frame: DeltaFrame): void {
        if (!frame || typeof frame.seq !== 'number' || !frame.changes) return;
        if (this.syncing) {
            this.buffered.push(frame);
            return;
        }
        if (!this.live) return;
        if (frame.stream !== this.stream) {
            void this.resyncJittered();
            return;
        }
        if (frame.seq > this.seq + 1) {
            void this.resync();
            return;
        }
        if (frame.seq <= this.seq) return;
        this.apply(frame);
        this.notify(Object.keys(frame.changes));
    }

    applyStatusNotice(frame: StatusNoticeFrame): boolean {
        if (!this.live || !frame || typeof frame.session_id !== 'string' || !frame.session_id) return false;
        const held = this.collections.get('list');
        if (!held || !held.status.ok) return false;
        const row = held.byKey.get(frame.session_id);
        if (!row) return false;
        let changed = false;
        if (typeof frame.activity_status === 'string' && row.activity_status !== frame.activity_status) {
            row.activity_status = frame.activity_status;
            changed = true;
        }
        if (typeof frame.unread === 'boolean' && row.unread !== frame.unread) {
            row.unread = frame.unread;
            changed = true;
        }
        if ('startup_gate' in frame && frame.startup_gate !== undefined && row.startup_gate !== frame.startup_gate) {
            row.startup_gate = frame.startup_gate;
            changed = true;
        }
        if (changed) this.notify(['list']);
        return changed;
    }

    clearUnreadAtRest(sessionId: string): boolean {
        if (!this.live || typeof sessionId !== 'string' || !sessionId) return false;
        const held = this.collections.get('list');
        if (!held || !held.status.ok) return false;
        const row = held.byKey.get(sessionId);
        if (!row) return false;
        const status = row.activity_status;
        const atRest = status === 'finished_unread' || status === 'idle' || status === 'unknown' || status == null;
        if (!atRest) return false;
        if (status !== 'finished_unread' && row.unread !== true) return false;
        row.unread = false;
        if (status === 'finished_unread') row.activity_status = 'idle';
        this.notify(['list']);
        return true;
    }

    resync(): Promise<void> {
        if (this.syncing) return this.syncing;
        this.buffered = [];
        let run: Promise<void> | null = null;
        run = (async () => {
            let snap: Snapshot;
            try {
                snap = await this.deps.fetchSnapshot();
            } catch (err) {
                console.warn('ListingPush: snapshot unavailable, readers poll their routes:', (err as Error)?.message);
                if (this.syncing === run) {
                    this.syncing = null;
                    this.cached = null;
                }
                this.setLive(false);
                this.scheduleRetry();
                return;
            }
            if (this.syncing !== run) return;
            this.load(snap);
            this.hasSynced = true;
            this.cached = null;
            this.retryFailures = 0;
            const pending = this.buffered.filter((f) => f.stream === snap.stream && f.seq > snap.seq)
                .sort((a, b) => a.seq - b.seq);
            this.buffered = [];
            this.syncing = null;
            for (const f of pending) {
                if (f.seq !== this.seq + 1) {
                    void this.resync();
                    return;
                }
                this.apply(f);
            }
            this.live = true;
            switchTiming()?.mark('live_ms');
            this.notify([LIVENESS, ...this.collections.keys()]);
        })();
        this.syncing = run;
        return run;
    }

    async landing(): Promise<void> {
        if (this.syncing) await Promise.race([this.syncing, new Promise((resolve) => setTimeout(resolve, LANDING_MS))]);
    }

    private resyncJittered(): Promise<void> {
        if (this.jitterRun) return this.jitterRun;
        const set = this.deps.setTimer ?? ((fn: () => void, ms: number) => setTimeout(fn, ms));
        const run: Promise<void> = new Promise<void>((resolve) => {
            this.jitterTimer = set(() => {
                this.jitterTimer = null;
                this.jitterRun = null;
                void this.resync().then(resolve);
            }, this.spread(RESYNC_JITTER_MS));
        });
        this.jitterRun = run;
        return run;
    }

    private cancelJitter(): void {
        if (this.jitterTimer === null) return;
        const clear = this.deps.clearTimer ?? ((h: unknown) => clearTimeout(h as ReturnType<typeof setTimeout>));
        clear(this.jitterTimer);
        this.jitterTimer = null;
        this.jitterRun = null;
    }

    private spread(max: number): number {
        return Math.floor((this.deps.random ?? Math.random)() * max);
    }

    private scheduleRetry(): void {
        const set = this.deps.setTimer ?? ((fn: () => void, ms: number) => setTimeout(fn, ms));
        if (this.retry !== null) return;
        const ceiling = Math.min(RESYNC_RETRY_MS * 2 ** this.retryFailures, RESYNC_RETRY_MAX_MS);
        this.retryFailures += 1;
        this.retry = set(() => {
            this.retry = null;
            if (!this.live && !this.syncing) void this.resync();
        }, Math.floor(ceiling / 2) + this.spread(Math.ceil(ceiling / 2)));
    }

    private load(snap: Snapshot): void {
        this.stream = snap.stream;
        this.seq = snap.seq;
        this.collections.clear();
        for (const [name, col] of Object.entries(snap.collections || {})) {
            const byKey = new Map<string, Record<string, unknown>>();
            const order: string[] = [];
            for (const row of col.rows || []) {
                const key = keyOf(name, row);
                if (key === null || byKey.has(key)) continue;
                byKey.set(key, row);
                order.push(key);
            }
            this.collections.set(name, {
                byKey, order,
                status: { ok: col.ok !== false, status: col.status ?? null, detail: col.detail ?? null, meta: col.meta || {} },
            });
        }
    }

    private apply(frame: DeltaFrame): void {
        for (const [name, change] of Object.entries(frame.changes)) {
            let held = this.collections.get(name);
            if (!held) {
                held = { byKey: new Map(), order: [], status: { ok: true, status: null, detail: null, meta: {} } };
                this.collections.set(name, held);
            }
            for (const up of change.upsert || []) {
                const prev = held.byKey.get(up.key);
                const row: Record<string, unknown> = prev ? { ...prev } : {};
                if (!prev) held.order.push(up.key);
                Object.assign(row, up.fields || {});
                for (const [field, part] of Object.entries(up.nested || {})) {
                    const inner = row[field];
                    row[field] = { ...(inner && typeof inner === 'object' ? inner as Record<string, unknown> : {}), ...part };
                }
                for (const field of up.drop || []) delete row[field];
                held.byKey.set(up.key, row);
            }
            for (const key of change.remove || []) held.byKey.delete(key);
            if (change.order || change.remove?.length) {
                held.order = (change.order ?? held.order).filter((key) => held!.byKey.has(key));
            }
            if (change.status) {
                held.status = { ok: change.status.ok !== false, status: change.status.status ?? null,
                    detail: change.status.detail ?? null, meta: change.status.meta || {} };
            }
        }
        this.seq = frame.seq;
    }

    private setLive(on: boolean): void {
        if (this.live === on) return;
        this.live = on;
        this.notify([LIVENESS]);
    }

    private notify(names: string[]): void {
        if (names.includes('asleep') && !names.includes('records')) names = [...names, 'records'];
        for (const fn of [...this.listeners]) {
            try {
                fn(names);
            } catch (err) {
                console.warn('ListingPush: a listener threw and was skipped', err);
            }
        }
    }
}

export function pushOrPoll(
    store: Pick<ListingStore, 'isLive' | 'onChange'>,
    refresh: () => void,
    intervalMs: number,
    collections: readonly string[],
): () => void {
    let timer: ReturnType<typeof setInterval> | null = null;
    const arm = (): void => {
        if (store.isLive()) {
            if (timer !== null) clearInterval(timer);
            timer = null;
        } else if (timer === null) {
            timer = setInterval(refresh, intervalMs);
        }
    };
    const off = store.onChange((names) => {
        arm();
        if (store.isLive() && (names.includes(LIVENESS) || names.some((n) => collections.includes(n)))) refresh();
    });
    arm();
    return () => {
        off();
        if (timer !== null) clearInterval(timer);
        timer = null;
    };
}

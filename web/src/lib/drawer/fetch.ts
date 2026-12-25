import type { LoginExpired, StuckItem, UsageLimit } from '../../opscenter/api/types';
import { addRows } from './asleep';
import { addClosedRows } from './closed';
import { closedShown } from './closed-visibility.svelte';
import { isPinnedRow } from './closed-pinned';
import { noteSleepingCount, sectionShown } from './section-visibility.svelte';
import { searchLists } from './search';
import { filterAwakeSleeping, isSleepingSession } from './bucketing';
import { archivedRows } from './archived-rows';
import * as Archived from './archived-visibility';
import { fromError, type ListingVerdict } from './listing-state';
import * as Identity from './row-identity';
import * as GroupStore from './group-store';
import { liveRuleContext } from './group-rule-live';
import { reconcile } from './store-rebind';
import { noteRows } from './sync';
import { drawerEnv } from './env';
import { rows as browserRows } from './browser-rows';
import { refreshGroups } from '../sidebar-shell/interaction-globals';
import { openFiles } from '../open-files/api.svelte';
import { isDirty } from '../open-files/buffers.svelte';
import { fileDrawerRows } from '../open-files/rows';
import { rowLooks, stampLooks } from '../open-files/row-looks';

export type DrawerRow = Record<string, unknown> & { name: string };

export interface LiveInfo {
    tmux_session?: string;
    session_uuid?: string | null;
    session?: { id?: string; working_dir?: string | null; tmux_created_epoch?: number | null } | null;
    activity_status?: string;
    provisional?: boolean;
    unread?: boolean;
    created_by_us?: boolean;
    created_by_cloude?: boolean;
    host_key?: string;
    host_label?: string;
    host_state?: string;
    parked_summary?: string | null;
    usage_limit?: UsageLimit | null;
    login_expired?: LoginExpired | null;
    stuck?: StuckItem[] | null;
    stuck_expected?: number | null;
    background_open?: number | null;
    stalled_agents?: number | null;
    agent_update?: { running: string; installed: string; ready: boolean } | null;
    codex_helpers?: { verdict: string; version: string | null; text: string | null; checked_at: string } | null;
    conversation_bytes?: number | null;
    rotate_offer?: boolean;
    mcp_health?: {
        servers?: { name: string; transport: string; state: string; reason: string; source: string;
                    detail?: string | null; at?: string | null; exact?: boolean }[];
        dropped: { name: string; state: string; at?: string | null; exact?: boolean; source?: string }[];
    } | null;
    account_id?: string | null;
    automation?: { automation_id: string; run_id: string; name: string } | null;
    automations_state?: string | null;
    automations_total?: number | null;
    automations_enabled?: number | null;
    automations_next?: unknown;
    messaging?: { directions: string[]; held: number } | null;
    local_servers?: { port: number; url: string; address?: string | null }[] | null;
    pr?: Record<string, unknown> | null;
    notifications_muted?: boolean;
    agent_managed?: boolean;
    task_lead?: boolean | null;
    do_not_disturb?: boolean | null;
    claude_session_uuid?: string | null;
    [field: string]: unknown;
}

interface SavedToo { saved: true }
const SAVED_TOO: SavedToo = { saved: true };

interface FetchGlobals {
    API?: {
        listAttachableSessions(options?: SavedToo): Promise<unknown>;
        listSessions?(options?: SavedToo): Promise<unknown>;
        listSessionCompanions?(options?: SavedToo): Promise<unknown>;
        listSessionRecords?(options?: SavedToo): Promise<unknown>;
    };
    UIFlags?: { ensure?(): unknown };
    SessionHeaderLed?: {
        beginRequest?(): unknown;
        update?(rows: unknown[], active: string | null, request?: unknown): void;
    };
    SessionSidebarLayouts?: { rows(rows: DrawerRow[]): DrawerRow[]; memberUuids?(): Set<string> };
    CloudeWeb?: { layoutPage?: { isActive?(): boolean } };
}

function g(): FetchGlobals {
    return drawerEnv() as FetchGlobals;
}

export function statusOf(err: unknown): number {
    const s = (err as { status?: unknown } | null)?.status;
    return typeof s === 'number' ? s : 0;
}

let loadGeneration = 0;

export function inLayoutPage(): boolean {
    const page = g().CloudeWeb?.layoutPage;
    return !!(page && typeof page.isActive === 'function' && page.isActive());
}

export async function load(activeTmuxName: string | null): Promise<{ rows: DrawerRow[]; listing: ListingVerdict }> {
    const generation = ++loadGeneration;
    const G = g();
    const headerRequest = G.SessionHeaderLed?.beginRequest?.();
    let rows: DrawerRow[] = [];
    let listing: ListingVerdict = { ok: true, reason: null, detail: null };

    if (G.UIFlags && typeof G.UIFlags.ensure === 'function') G.UIFlags.ensure();

    const api = G.API;
    const [attachableRes, liveRes, companionsRes, recordsRes] = await Promise.allSettled([
        api!.listAttachableSessions(SAVED_TOO),
        api && typeof api.listSessions === 'function' ? api.listSessions(SAVED_TOO) : Promise.resolve([]),
        api && typeof api.listSessionCompanions === 'function' ? api.listSessionCompanions(SAVED_TOO) : Promise.resolve([]),
        api && typeof api.listSessionRecords === 'function' ? api.listSessionRecords(SAVED_TOO) : Promise.resolve([]),
    ]);

    if (attachableRes.status === 'fulfilled') {
        rows = Array.isArray(attachableRes.value) ? (attachableRes.value as DrawerRow[]).slice() : [];
    } else {
        console.error('SessionSidebar: listAttachableSessions failed:', attachableRes.reason);
        listing = fromError(attachableRes.reason, statusOf(attachableRes.reason));
        rows = [];
    }

    const byName = new Map<string, DrawerRow>();
    for (const row of rows) {
        if (row && row.name) byName.set(row.name, row);
    }

    if (liveRes.status === 'fulfilled') {
        for (const info of Array.isArray(liveRes.value) ? liveRes.value as LiveInfo[] : []) mergeLiveRow(rows, info, byName);
        if (!listing.ok && rows.length > 0) {
            listing = {
                ok: false,
                reason: listing.reason,
                detail: `${listing.detail}; only sessions with a live backend are listed`,
            };
        }
    } else {
        console.warn('SessionSidebar: listSessions unavailable:', (liveRes.reason as Error)?.message);
    }

    if (companionsRes.status === 'fulfilled') {
        for (const info of Array.isArray(companionsRes.value) ? companionsRes.value as LiveInfo[] : []) mergeLiveRow(rows, info, byName);
    } else {
        console.warn('SessionSidebar: companion shells unavailable:', (companionsRes.reason as Error)?.message);
    }

    let workByName = new Map<string, string>();
    let workByUuid = new Map<string, string>();
    let records: unknown[] = [];
    if (recordsRes.status === 'fulfilled') {
        records = Array.isArray(recordsRes.value) ? recordsRes.value : [];
        workByName = workStampIndex(records);
        workByUuid = workStampByUuid(records);
    } else {
        console.warn('SessionSidebar: session records unavailable:', (recordsRes.reason as Error)?.message);
    }
    Identity.stamp(rows, records as Identity.SessionRecord[]);
    addRows(rows, records, G.SessionSidebarLayouts?.memberUuids?.());
    if (closedShown() || searchLists()) addClosedRows(rows, records);
    else addClosedRows(rows, records, isPinnedRow);
    noteIdentities(rows, records as Identity.SessionRecord[], true);

    const inLayout = inLayoutPage();
    for (const row of rows) {
        row.is_this_tab = !inLayout && !!activeTmuxName && row.name === activeTmuxName;
        row.last_work_at = workStampFor(row, workByUuid, workByName);
        row.project_id = row.project_id !== undefined ? row.project_id : null;
        row.project_name = row.project_name !== undefined ? row.project_name : null;
        row.working_dir = row.working_dir !== undefined ? row.working_dir : null;
        row.running_model = row.running_model !== undefined ? row.running_model : null;
        row.running_model_effort = row.running_model_effort !== undefined ? row.running_model_effort : null;
        row.running_model_tier = row.running_model_tier !== undefined ? row.running_model_tier : null;
        row.running_context_used_pct = row.running_context_used_pct !== undefined ? row.running_context_used_pct : null;
    }
    if (generation === loadGeneration) noteSleepingCount(rows.filter(isSleepingSession).length);
    let viewHidden: DrawerRow[] = [];
    if (!searchLists()) {
        const unfiltered = rows;
        rows = filterAwakeSleeping(rows, sectionShown('open'), sectionShown('sleeping'));
        const kept = new Set(rows);
        viewHidden = unfiltered.filter((r) => !kept.has(r));
    }
    if (Archived.archivedShown()) {
        await Archived.freshen();
        rows.push(...archivedRows(Archived.archivedRecords(), Archived.archivedShown(), rows));
    }
    rows.push(...(browserRows() as unknown as DrawerRow[]));
    rows.push(...fileDrawerRows(openFiles.data ?? [], isDirty));
    stampLooks(rows, rowLooks.data);
    if (G.SessionSidebarLayouts) rows.push(...G.SessionSidebarLayouts.rows([...rows, ...viewHidden]));
    const sorted = defaultSort(rows);
    if (G.SessionHeaderLed && typeof G.SessionHeaderLed.update === 'function' && generation === loadGeneration) {
        G.SessionHeaderLed.update(sorted, activeTmuxName, headerRequest);
    }
    return { rows: sorted, listing };
}

export function noteIdentities(rows: DrawerRow[], records: readonly Identity.SessionRecord[], alreadyStamped = false): void {
    if (!alreadyStamped) Identity.stamp(rows, records);
    reconcile(rows as Array<{ name: string; session_uuid?: string | null }>);
    noteRows(rows as Array<{ name: string; session_uuid?: string | null }>);
    GroupStore.setRuleContext(liveRuleContext);
    GroupStore.setIdentities(rows as Array<{ name: string; session_uuid?: string | null }>);
    if (Identity.namesChanged(rows)) void refreshGroups();
}

function createdByUs(info: LiveInfo): boolean {
    if (typeof info.created_by_us === 'boolean') return info.created_by_us;
    return !!info.created_by_cloude;
}

function orNull(v: unknown): unknown {
    return v !== undefined ? v : null;
}

function liveFields(info: LiveInfo): Partial<DrawerRow> {
    return {
        is_active: true,
        session_id: (info.session && info.session.id) || null,
        working_dir: (info.session && info.session.working_dir) || null,
        status: info.activity_status || 'unknown',
        unread: !!info.unread,
        created_by_cloude: createdByUs(info),
        startup_gate: info.startup_gate,
        status_source: info.status_source,
        activity_hint: orNull(info.activity_hint),
        parked_summary: orNull(info.parked_summary),
        usage_limit: orNull(info.usage_limit),
        login_expired: orNull(info.login_expired),
        stuck: orNull(info.stuck),
        stuck_expected: orNull(info.stuck_expected),
        project_id: orNull(info.project_id),
        project_name: orNull(info.project_name),
        claude_session_uuid: orNull(info.claude_session_uuid),
        running_model: orNull(info.running_model),
        running_model_effort: orNull(info.running_model_effort),
        running_model_tier: orNull(info.running_model_tier),
        running_context_used_pct: orNull(info.running_context_used_pct),
        spectator_expires_at: orNull(info.spectator_expires_at),
        subagents_running: orNull(info.subagents_running),
        subagents_total: orNull(info.subagents_total),
        subagents_stalled: orNull(info.subagents_stalled),
        workflow_active: orNull(info.workflow_active),
        timers_live: orNull(info.timers_live),
        timers_next_fire_at: orNull(info.timers_next_fire_at),
        automations_state: orNull(info.automations_state),
        automations_total: orNull(info.automations_total),
        automations_enabled: orNull(info.automations_enabled),
        automations_next: orNull(info.automations_next),
        background_open: orNull(info.background_open),
        stalled_agents: orNull(info.stalled_agents),
        agent_update: orNull(info.agent_update),
        codex_helpers: orNull(info.codex_helpers),
        conversation_bytes: orNull(info.conversation_bytes),
        rotate_offer: info.rotate_offer === true,
        mcp_health: orNull(info.mcp_health),
        account_id: orNull(info.account_id),
        automation: orNull(info.automation),
        messaging: orNull(info.messaging),
        local_servers: orNull(info.local_servers),
        pr: orNull(info.pr),
        notifications_muted: !!info.notifications_muted,
        agent_managed: !!info.agent_managed,
        task_lead: orNull(info.task_lead),
        do_not_disturb: orNull(info.do_not_disturb),
        host_key: info.host_key ?? 'local',
        host_label: info.host_label ?? 'this machine',
        host_state: info.host_state ?? 'up',
    };
}

function liveEpoch(info: LiveInfo): number {
    const ep = info.session?.tmux_created_epoch;
    return typeof ep === 'number' && Number.isFinite(ep) && ep > 0 ? ep : 0;
}

export function mergeLiveRow(rows: DrawerRow[], info: LiveInfo, byName?: Map<string, DrawerRow>): void {
    const tmuxName = info && info.tmux_session;
    if (!tmuxName) return;
    const rowId = typeof info.session_row_id === 'number' ? info.session_row_id : null;
    const epoch = liveEpoch(info);
    const existing = byName ? byName.get(tmuxName) : rows.find((r) => r.name === tmuxName);
    if (existing) {
        Object.assign(existing, liveFields(info));
        if (rowId !== null) existing.session_row_id = rowId;
        if (epoch > 0 && !(typeof existing.created_at_epoch === 'number' && existing.created_at_epoch > 0)) {
            existing.created_at_epoch = epoch;
        }
        existing.session_uuid = info.session_uuid || existing.session_uuid || null;
        if (info.label !== undefined) existing.label = info.label;
        if (info.agent_family !== undefined) existing.agent_family = info.agent_family;
        if (info.agent_family_source !== undefined) existing.agent_family_source = info.agent_family_source;
        if (info.agent_wrapper_icon !== undefined) existing.agent_wrapper_icon = info.agent_wrapper_icon;
        if (info.pinned_theme) existing.pinned_theme = info.pinned_theme;
        return;
    }
    const created = {
        name: tmuxName,
        label: orNull(info.label),
        created_at_epoch: epoch,
        session_row_id: rowId,
        session_uuid: orNull(info.session_uuid),
        agent_family: orNull(info.agent_family),
        agent_family_source: orNull(info.agent_family_source),
        agent_wrapper_icon: orNull(info.agent_wrapper_icon),
        pinned_theme: info.pinned_theme || null,
        ...(info.provisional ? { provisional: true } : {}),
        ...liveFields(info),
    } as DrawerRow;
    rows.push(created);
    if (byName) byName.set(tmuxName, created);
}

export function workStampIndex(records: readonly unknown[]): Map<string, string> {
    const index = new Map<string, string>();
    for (const raw of Array.isArray(records) ? records : []) {
        const row = raw as { tmux_name?: string; last_work_at?: string } | null;
        if (!row || !row.tmux_name || !row.last_work_at) continue;
        const seen = index.get(row.tmux_name);
        if (!seen || row.last_work_at > seen) index.set(row.tmux_name, row.last_work_at);
    }
    return index;
}

export function workStampByUuid(records: readonly unknown[]): Map<string, string> {
    const index = new Map<string, string>();
    for (const raw of Array.isArray(records) ? records : []) {
        const row = raw as { session_uuid?: string; last_work_at?: string } | null;
        if (row && row.session_uuid && row.last_work_at) index.set(row.session_uuid, row.last_work_at);
    }
    return index;
}

export function workStampFor(row: DrawerRow, byUuid: ReadonlyMap<string, string>, byName: ReadonlyMap<string, string>): string | null {
    if ('last_work_at' in row) return (row.last_work_at as string | null | undefined) || null;
    if (typeof row.session_uuid === 'string' && row.session_uuid) return byUuid.get(row.session_uuid) ?? null;
    return byName.get(row.name) ?? null;
}

export function defaultSort(rows: DrawerRow[]): DrawerRow[] {
    return rows.sort((a, b) => {
        const aw = a && a.last_work_at as string | null;
        const bw = b && b.last_work_at as string | null;
        if (!!aw !== !!bw) return aw ? -1 : 1;
        if (aw && bw && aw !== bw) return aw < bw ? 1 : -1;
        return ((b.created_at_epoch as number) || 0) - ((a.created_at_epoch as number) || 0);
    });
}

export function workAttr(row: Record<string, unknown> | null | undefined): string {
    if (row && row.last_work_at) {
        const safe = String(row.last_work_at).replace(/[^0-9TZ:.+-]/g, '');
        return `data-work="recorded" data-work-at="${safe}" `;
    }
    return 'data-work="unrecorded" ';
}

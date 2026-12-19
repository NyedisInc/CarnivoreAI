/* could not measure */

export interface DataRow extends Record<string, unknown> {
    session_uuid: string;
    title: string | null;
    state: 'live' | 'asleep' | 'closed' | 'offloaded' | 'unknown';
    archived: boolean;
    created_at: string | null;
    last_active_at: string | null;
    idle_days: number | null;
    bytes_on_disk: number | null;
    backup: 'covered' | 'behind' | 'none' | null;
    offload_state: string | null;
    offloaded_at: string | null;
    hold_until: string | null;
    offloaded_bytes: number | null;
    conversations: { conversation_id: string; bytes: number; offloaded: boolean }[];
    creator: 'owner' | 'agent' | 'swarm' | 'automation' | 'adopted' | 'imported' | 'observed' | null;
}

export interface DataProject {
    project_id: number | null;
    name: string | null;
    sessions: DataRow[];
}

export interface DataSummary {
    sessions: number;
    projects: number;
    live: number;
    asleep: number;
    closed: number;
    offloaded: number;
    disk_bytes: number | null;
    offloaded_bytes: number | null;
    vault_bytes: number | null;
    backup_behind: number | null;
}

export interface DataAnswer {
    generated_at: string;
    save_available: boolean;
    save_reason: string | null;
    summary: DataSummary;
    projects: DataProject[];
}

export const STATE_FILTERS = ['all', 'live', 'asleep', 'closed', 'offloaded'] as const;
export const OFFLOAD_FILTERS = ['all', 'yes', 'no'] as const;
export const BACKUP_FILTERS = ['all', 'ok', 'attn', 'unk'] as const;
export const SORTS = ['idle', 'size', 'created', 'last', 'state'] as const;

export type StateFilter = (typeof STATE_FILTERS)[number];
export type OffloadFilter = (typeof OFFLOAD_FILTERS)[number];
export type BackupFilter = (typeof BACKUP_FILTERS)[number];
export type DataSort = (typeof SORTS)[number];

export interface DataFilters {
    state: StateFilter;
    offload: OffloadFilter;
    backup: BackupFilter;
    sort: DataSort;
    q: string;
}

const LAST_NAME = '\uffff';

export const NO_DATA_FILTERS: DataFilters = { state: 'all', offload: 'all', backup: 'all', sort: 'idle', q: '' };

export interface DataGroup {
    key: string;
    name: string | null;
    rows: DataRow[];
    bytes: number | null;
    live: number;
    offloaded: number;
}

export function passes(row: DataRow, f: DataFilters, project: string | null): boolean {
    if (f.state !== 'all' && row.state !== f.state) return false;
    if (f.offload !== 'all' && (row.state === 'offloaded') !== (f.offload === 'yes')) return false;
    if (f.backup === 'ok' && row.backup !== 'covered') return false;
    if (f.backup === 'attn' && row.backup !== 'behind' && row.backup !== 'none') return false;
    if (f.backup === 'unk' && row.backup !== null) return false;
    const q = f.q.trim().toLowerCase();
    return q === '' || `${row.title ?? ''} ${project ?? ''}`.toLowerCase().includes(q);
}

function largerFirst(a: number | null, b: number | null): number {
    return (b ?? -1) - (a ?? -1);
}

function newerFirst(a: string | null, b: string | null): number {
    return (b ?? '').localeCompare(a ?? '');
}

function comparator(sort: DataSort): (a: DataRow, b: DataRow) => number {
    switch (sort) {
        case 'size':
            return (a, b) => largerFirst(a.bytes_on_disk ?? a.offloaded_bytes, b.bytes_on_disk ?? b.offloaded_bytes);
        case 'created':
            return (a, b) => newerFirst(a.created_at, b.created_at);
        case 'last':
            return (a, b) => newerFirst(a.last_active_at, b.last_active_at);
        case 'state':
            return (a, b) => a.state.localeCompare(b.state);
        default:
            return (a, b) => largerFirst(a.idle_days, b.idle_days);
    }
}

export function visibleGroups(answer: DataAnswer, f: DataFilters): DataGroup[] {
    const order = comparator(f.sort);
    const groups = answer.projects.flatMap((p): DataGroup[] => {
        const rows = p.sessions.filter((r) => passes(r, f, p.name)).sort(order);
        if (rows.length === 0) return [];
        const convs = new Map(rows.flatMap((r) => r.conversations).map((c) => [c.conversation_id, c.bytes] as const));
        return [{
            key: String(p.project_id ?? 'none'),
            name: p.name,
            rows,
            bytes: convs.size ? [...convs.values()].reduce((sum, n) => sum + n, 0) : null,
            live: rows.filter((r) => r.state === 'live').length,
            offloaded: rows.filter((r) => r.state === 'offloaded').length,
        }];
    });
    return groups.sort((a, b) => b.rows.length - a.rows.length || (a.name ?? LAST_NAME).localeCompare(b.name ?? LAST_NAME));
}

export function counts(groups: readonly DataGroup[], answer: DataAnswer): { shown: number; total: number } {
    return { shown: groups.reduce((n, g) => n + g.rows.length, 0), total: answer.summary.sessions };
}

export function formatBytes(bytes: number | null): string | null {
    if (bytes === null) return null;
    if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
    if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(bytes >= 1e7 ? 0 : 1)} MB`;
    return `${Math.round(bytes / 1e3)} KB`;
}

export function formatIdle(days: number | null): string | null {
    if (days === null) return null;
    return days < 1 ? `${Math.round(days * 24)}h` : `${Math.round(days)}d`;
}

export function formatWhen(iso: string | null): string | null {
    if (!iso) return null;
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return null;
    const two = (n: number): string => String(n).padStart(2, '0');
    return `${two(at.getMonth() + 1)}/${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}`;
}

export function formatDay(iso: string | null): string | null {
    return formatWhen(iso)?.slice(0, 5) ?? null;
}

export type BandRow = { kind: 'band'; key: string; group: DataGroup };
export type SessionTableRow = { kind: 'row'; key: string; row: DataRow };
export type TableRow = BandRow | SessionTableRow;

export function tableRows(groups: readonly DataGroup[]): TableRow[] {
    return groups.flatMap((g): TableRow[] => [{ kind: 'band', key: `band:${g.key}`, group: g }, ...g.rows.map((row): TableRow => ({ kind: 'row', key: row.session_uuid, row }))]);
}

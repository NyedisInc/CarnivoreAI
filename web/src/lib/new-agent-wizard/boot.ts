import { authFetch } from '../../opscenter/api/auth.svelte';
import { createLaunchProfilesApi, type ProfileRow } from '../launch-profiles-page/api';
import type { ListingPushGlobal } from '../listing-push/boot';
import type { BrowseResult, WizardBootstrap } from './api';
import { filterProfilesForWizard, type WizardAccount, type WizardComputer, type WizardProject } from './model';

export type BootPart = Partial<WizardBootstrap>;

interface RawProjectRow {
    id: number;
    name: string;
    path?: string;
    root?: string;
    default_launch_profile?: string | null;
    company_id?: number | null;
    color?: string | null;
    archived_at?: string | null;
}

interface RawSessionRow {
    session?: { working_dir?: string | null };
    working_dir?: string | null;
}

interface RawMachineRow {
    host_key?: string | null;
    label?: string;
    state?: string;
}

interface RawAccountRow {
    id?: string;
    name?: string;
    provider?: string;
}

let remembered: BootPart = {};
let loads = 0;

function inferHomeDir(path: string): string | null {
    const m = /^(\/Users\/[^/]+|\/home\/[^/]+)/.exec(path || '');
    return m ? (m[1] ?? null) : null;
}

function projectsPart(rows: RawProjectRow[]): BootPart {
    const projects: WizardProject[] = (Array.isArray(rows) ? rows : [])
        .filter((p) => !p.archived_at)
        .map((p) => ({
            id: p.id,
            name: p.name,
            path: p.path || p.root || '',
            root: p.root || p.path || '',
            defaultLaunchProfile: p.default_launch_profile ?? null,
            companyId: p.company_id ?? null,
            color: p.color ?? null,
        }));
    return { projects };
}

function sessionsPart(rows: RawSessionRow[]): BootPart {
    const activeProjectRoots = new Set<string>();
    for (const row of Array.isArray(rows) ? rows : []) {
        const wd = (row.session?.working_dir || row.working_dir || '').replace(/\/+$/, '');
        if (wd) activeProjectRoots.add(wd);
    }
    return { activeProjectRoots };
}

function computersPart(body: { machines?: RawMachineRow[] } | RawMachineRow[]): BootPart {
    const computers: WizardComputer[] = [{ key: 'local', label: '', online: true }];
    for (const m of Array.isArray(body) ? body : (body?.machines ?? [])) {
        const key = m.host_key || '';
        if (!key || key === 'local') continue;
        computers.push({ key, label: m.label || key, online: m.state === 'connected' });
    }
    return { computers };
}

function accountsPart(rows: RawAccountRow[]): BootPart {
    const accounts: WizardAccount[] = [];
    for (const a of Array.isArray(rows) ? rows : []) {
        if (a.id && a.name) accounts.push({ id: a.id, name: a.name, provider: a.provider || 'claude' });
    }
    return { accounts };
}

function folderPart(body: BrowseResult): BootPart {
    const defaultDir = body?.path || '/tmp';
    return { defaultDir, homeDir: inferHomeDir(defaultDir) };
}

function pushedRows(): RawSessionRow[] | null {
    const push = (globalThis as { ListingPush?: Pick<ListingPushGlobal, 'rows'> }).ListingPush;
    return push?.rows<RawSessionRow>('list') ?? null;
}

export function cachedBoot(): BootPart {
    const pushed = pushedRows();
    const part: BootPart = { ...remembered, ...(pushed ? sessionsPart(pushed) : {}) };
    if (!part.projects?.length) delete part.projects;
    if (!part.profiles?.length) delete part.profiles;
    return part;
}

export function forgetBoot(): void {
    remembered = {};
}

export async function loadBoot(apply: (part: BootPart) => void): Promise<void> {
    const mine = ++loads;
    const land = <T>(name: string, read: Promise<T>, toPart: (value: T) => BootPart, fallback?: BootPart) =>
        read.then(
            (value) => {
                const part = toPart(value);
                if (mine === loads) remembered = { ...remembered, ...part };
                apply(part);
            },
            (error: unknown) => {
                console.warn(`new agent wizard: the ${name} read failed`, error);
                if (fallback) apply(fallback);
            },
        );
    const pushed = pushedRows();
    await Promise.all([
        land('projects', authFetch<RawProjectRow[]>('/projects'), projectsPart),
        land('profiles', createLaunchProfilesApi().list(), (r: { profiles: ProfileRow[] }) => ({
            profiles: filterProfilesForWizard(r.profiles),
        })),
        land('sessions', pushed ? Promise.resolve(pushed) : authFetch<RawSessionRow[]>('/sessions/list'), sessionsPart),
        land('computers', authFetch<{ machines?: RawMachineRow[] } | RawMachineRow[]>('/pack/machines'), computersPart),
        land('accounts', authFetch<RawAccountRow[]>('/provider-ledger/accounts'), accountsPart),
        land(
            'folder',
            authFetch<BrowseResult>('/filesystem/browse'),
            folderPart,
            remembered.defaultDir ? undefined : { defaultDir: '/tmp', homeDir: null },
        ),
    ]);
}

export function keepChosen<T>(
    fresh: T[],
    held: readonly T[],
    chosen: string | null,
    keyOf: (row: T) => string,
    gone: (row: T) => T = (row) => row,
): T[] {
    if (!chosen || fresh.some((row) => keyOf(row) === chosen)) return fresh;
    const old = held.find((row) => keyOf(row) === chosen);
    return old ? [...fresh, gone(old)] : fresh;
}

export function settledProfile(
    profiles: readonly ProfileRow[],
    shown: string,
    picked: boolean,
    wanted: string | null | undefined,
    fromDefault = '',
): string {
    const has = (id: string) => profiles.some((p) => p.id === id);
    if (picked) return has(shown) ? shown : '';
    if (wanted && has(wanted)) return wanted;
    return shown !== fromDefault && has(shown) ? shown : (profiles[0]?.id ?? '');
}

export function freshProject(selected: WizardProject, rows: readonly WizardProject[], fromCaller: boolean): WizardProject {
    const folder = (p: WizardProject) => (p.path || p.root || '').replace(/\/+$/, '');
    const target = folder(selected);
    const matched = rows.find((p) => (selected.id > 0 && p.id === selected.id) || (target && folder(p) === target));
    if (!matched) return selected;
    if (!fromCaller) return matched;
    return {
        ...selected,
        id: matched.id,
        defaultLaunchProfile: selected.defaultLaunchProfile ?? matched.defaultLaunchProfile,
        companyId: selected.companyId ?? matched.companyId,
        color: selected.color ?? matched.color,
    };
}

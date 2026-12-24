import { authFetch } from '../../opscenter/api/auth.svelte';
import type { ProfileRow } from '../launch-profiles-page/api';
import type { CreatedSession } from '../launchpad/create-host';
import { refusedWith } from '../launchpad/refusal-shape';
import { UNIQUE_NAME_ATTEMPTS, type KeyedError } from '../launchpad/open-folder-flow';
import { PROJECT_CREATE_KEYS } from '../../../../client/js/labels/project-create.js';
import type { SameTitleMatch } from './same-title';
import type { WizardAccount, WizardComputer, WizardProject } from './model';
import { cachedBoot, loadBoot, type BootPart } from './boot';

export interface BrowseEntry {
    name: string;
    path: string;
}

export interface BrowseResult {
    path: string;
    parent: string | null;
    entries: BrowseEntry[];
}

export interface WizardBootstrap {
    projects: WizardProject[];
    activeProjectRoots: Set<string>;
    profiles: ProfileRow[];
    computers: WizardComputer[];
    accounts: WizardAccount[];
    defaultDir: string;
    homeDir: string | null;
}

export interface ClonedProjectResult {
    name: string;
    path: string;
    description?: string | null;
}

export interface WizardApi {
    cachedBootstrap?(): BootPart;
    loadBootstrap(apply: (part: BootPart) => void): Promise<void>;
    browseFolder(path?: string): Promise<BrowseResult>;
    createFolder(path: string): Promise<BrowseResult>;
    probeWorktree(workingDir: string): Promise<{ isGit: boolean; suggestedBranch: string }>;
    createProject(row: { name: string; path: string; description?: string | null }): Promise<void>;
    saveProjectUnique?(row: { name: string; path: string; description?: string | null }): Promise<{ name: string; path: string }>;
    cloneProject?(payload: {
        repoUrl: string;
        parentDir?: string;
        projectName?: string;
        description?: string;
    }): Promise<ClonedProjectResult>;
    findSameTitle?(workingDir: string, title: string): Promise<SameTitleMatch[]>;
    createSession(payload: Record<string, unknown>): Promise<CreatedSession>;
    loadRecentFolders(): string[];
    rememberRecentFolder(path: string): void;
}

const RECENT_STORAGE_KEY = 'carnivore.new_agent.recent_folders';
const MAX_RECENTS = 6;

export function loadRecentFolders(seed: readonly string[] = []): string[] {
    const out: string[] = [];
    const seen = new Set<string>();
    const add = (p: string) => {
        const norm = (p || '').trim().replace(/\/+$/, '') || '/';
        if (!norm || seen.has(norm)) return;
        seen.add(norm);
        out.push(norm);
    };
    try {
        const raw = localStorage.getItem(RECENT_STORAGE_KEY);
        if (raw) {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed)) {
                for (const item of parsed) {
                    if (typeof item === 'string') add(item);
                }
            }
        }
    } catch {
    }
    for (const s of seed) add(s);
    add('/tmp');
    return out.slice(0, MAX_RECENTS);
}

export function rememberRecentFolder(path: string): void {
    const clean = (path || '').trim().replace(/\/+$/, '');
    if (!clean) return;
    const prev = loadRecentFolders().filter((p) => p !== clean);
    const next = [clean, ...prev].slice(0, MAX_RECENTS);
    try {
        localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next));
    } catch {
    }
}

export const liveWizardApi: WizardApi = {
    cachedBootstrap: cachedBoot,
    loadBootstrap: loadBoot,

    browseFolder(path?: string): Promise<BrowseResult> {
        const qs = path ? `?path=${encodeURIComponent(path)}` : '';
        return authFetch<BrowseResult>(`/filesystem/browse${qs}`);
    },

    createFolder(path: string): Promise<BrowseResult> {
        return authFetch<BrowseResult>('/filesystem/mkdir', {
            method: 'POST',
            body: JSON.stringify({ path }),
        });
    },

    async probeWorktree(workingDir: string): Promise<{ isGit: boolean; suggestedBranch: string }> {
        try {
            const res = await authFetch<{ is_git?: boolean; git?: boolean; suggested_branch?: string }>(
                `/worktrees/probe?working_dir=${encodeURIComponent(workingDir)}`,
            );
            return {
                isGit: Boolean(res?.is_git ?? res?.git ?? false),
                suggestedBranch: res?.suggested_branch || 'feat/agent-task',
            };
        } catch {
            return { isGit: false, suggestedBranch: 'feat/agent-task' };
        }
    },

    async createProject(row: { name: string; path: string; description?: string | null }): Promise<void> {
        await authFetch('/projects', { method: 'POST', body: JSON.stringify(row) });
    },

    async saveProjectUnique(row: {
        name: string;
        path: string;
        description?: string | null;
    }): Promise<{ name: string; path: string }> {
        let attempt = row.name;
        for (let i = 0; i < UNIQUE_NAME_ATTEMPTS; i += 1) {
            try {
                await authFetch('/projects', {
                    method: 'POST',
                    body: JSON.stringify({
                        name: attempt,
                        path: row.path,
                        description: row.description ?? null,
                    }),
                });
                return { name: attempt, path: row.path };
            } catch (error) {
                const err = error as { status?: number; body?: { existing_project?: { name?: string | null } | null } | null } | null;
                if (err?.status === 409) {
                    const existing = err.body?.existing_project?.name;
                    if (existing) return { name: String(existing), path: row.path };
                    return { name: attempt, path: row.path };
                }
                if (!refusedWith(error, { code: 'project_name_taken', phrase: 'already exists' })) throw error;
                attempt = `${row.name} (${i + 2})`;
            }
        }
        const failure: KeyedError = new Error(PROJECT_CREATE_KEYS.uniqueNameFailed);
        failure.cloudeKey = PROJECT_CREATE_KEYS.uniqueNameFailed;
        throw failure;
    },

    async cloneProject(payload: {
        repoUrl: string;
        parentDir?: string;
        projectName?: string;
        description?: string;
    }): Promise<ClonedProjectResult> {
        const body: Record<string, unknown> = { repo_url: payload.repoUrl };
        if (payload.parentDir) body.parent_dir = payload.parentDir;
        if (payload.projectName) body.project_name = payload.projectName;
        if (payload.description) body.description = payload.description;
        return authFetch<ClonedProjectResult>('/projects/clone', {
            method: 'POST',
            body: JSON.stringify(body),
        });
    },

    async findSameTitle(workingDir: string, title: string): Promise<SameTitleMatch[]> {
        const query = new URLSearchParams({ working_dir: workingDir, title });
        const body = await authFetch<{ matches?: SameTitleMatch[] }>(`/sessions/same-title?${query.toString()}`);
        return body.matches ?? [];
    },

    createSession(payload: Record<string, unknown>): Promise<CreatedSession> {
        return authFetch<CreatedSession>('/sessions', {
            method: 'POST',
            body: JSON.stringify(payload),
        });
    },

    loadRecentFolders: () => loadRecentFolders(),
    rememberRecentFolder,
};

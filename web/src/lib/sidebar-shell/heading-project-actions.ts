import { t } from '../i18n/index.svelte';
import { confirmOk } from '../confirm-ok/confirm-ok';
import { releaseThisTab } from '../drawer/row-menu-sleep';
import { companySource } from './company-source.svelte';
import { closeItemMenu } from '../item-menu/open.svelte';
import { headingDrawn, openHeadingRename } from './heading-rename.svelte';
import {
    announce, announceFailure, hg, reasonOf, refetchDrawer, usableGroups,
} from './interaction-globals';
import type { SidebarRow } from './legacy';
import { BAND_PROJECT_PREFIX, groupByUuid, projectBandKeyFor } from '../drawer/group-store';
import { isAgentKind, isBrowser, isConsoleProject, isTerminal } from '../drawer/bucketing';
import { rowsForGroup } from '../drawer/nested-groups';
import { showPath } from './show-path';
import { setProjectColorPreview } from '../project-colors/preview.svelte';
import { projects } from '../../opscenter/api/projects.svelte';

type Row = SidebarRow & {
    asleep?: boolean;
    label?: string;
    session_id?: string | null;
    session_uuid?: string | null;
};

function allRows(): readonly Row[] {
    return hg().SessionSidebar?.rows?.<Row>() ?? [];
}

export function awakeRows(rows: Row[]): Row[] {
    return rows.filter((r) => !r.asleep && r.closed !== true && !isBrowser(r));
}

export function projectRows(key: string): Row[] {
    const all = allRows();
    const agents = all.filter((r) => {
        if (!isAgentKind(r)) return false;
        if (r.project_id === null || r.project_id === undefined) return false;
        return projectBandKeyFor(r.project_id) === key;
    });
    if (agents.length > 0) return agents;
    return all.filter((r) => {
        if (!isTerminal(r) || r.asleep === true || r.closed === true || r.archived === true) return false;
        if (r.project_id === null || r.project_id === undefined || isConsoleProject(r)) return false;
        return projectBandKeyFor(r.project_id) === key;
    });
}

export function groupRows(groupUuid: string): Row[] {
    const G = usableGroups();
    if (!G) return [];
    const group = G.groupByUuid(groupUuid);
    if (group?.parent_key) return rowsForGroup(groupUuid, allRows(), companySource());
    return allRows().filter((r) => G.groupOf(r.name) === groupUuid);
}

export function projectNameFor(key: string): string | null {
    const row = projectRows(key).find((r) => r.project_name);
    if (row) return row.project_name as string;
    const known = companySource().projectNameOf?.(key.slice(BAND_PROJECT_PREFIX.length)) ?? null;
    if (known) return known;
    const anyRow = allRows().find((r) => r.project_id != null && projectBandKeyFor(r.project_id) === key && r.project_name);
    return anyRow ? (anyRow.project_name as string) : null;
}

/* no working directory */
export async function newAgentInProject(key: string): Promise<void> {
    const lp = hg().CloudeWeb?.launchpad;
    if (!lp || typeof lp.selectProject !== 'function') {
        announceFailure(t('sidebar.project.launcher_missing'));
        return;
    }
    const found = await projectFolderFor(key, 'sidebar.project.outcome.no_agent');
    if (!found) return;
    await lp.selectProject(found);
}

async function projectFolderFor(key: string, outcome: string): Promise<{ name: string; path: string } | null> {
    const name = projectNameFor(key);
    if (!name) { announceFailure(t('sidebar.project.no_name')); return null; }
    const anyRow = projectRows(key)[0];
    const projectId = anyRow ? anyRow.project_id : key.slice(BAND_PROJECT_PREFIX.length);
    let path: string | null = null;
    const api = hg().API;
    if (projectId != null && api) {
        try {
            const projects = await api.getProjects();
            const match = projects.find((p) => p && String(p.id) === String(projectId));
            path = (match && match.path) || null;
        } catch (err) {
            announceFailure(t('sidebar.project.list_read_failed', { reason: reasonOf(err) }));
            return null;
        }
    }
    if (!path) {
        announceFailure(t('sidebar.project.folder_unknown', { name, outcome: t(outcome) }));
        return null;
    }
    return { name, path };
}

export async function showProjectPath(key: string): Promise<void> {
    const found = await projectFolderFor(key, 'sidebar.project.outcome.nothing_shown');
    if (found) await showPath(found.path, found.name);
}

function releaseIfThisTab(row: Row): void {
    releaseThisTab({ name: row.name });
}

export async function sleepRows(rows: Row[], label: string): Promise<{ slept: number; failed: number }> {
    const api = hg().API;
    const targets = awakeRows(rows);
    if (!targets.length || !api) {
        announce(t('sidebar.heading.sleep_none', { name: label }));
        return { slept: 0, failed: 0 };
    }
    let slept = 0;
    const failures: string[] = [];
    for (const row of targets) {
        const who = row.label || row.name;
        if (!row.session_uuid) {
            failures.push(`${who}: ${t('session.sleep.no_uuid')}`);
            continue;
        }
        try {
            const res = await api.sleepSession(row.session_uuid);
            if (res && res.status === 'asleep') {
                slept += 1;
                releaseIfThisTab(row);
            } else {
                failures.push(`${who}: ${(res && res.detail) || 'refused'}`);
            }
        } catch (err) {
            failures.push(`${who}: ${reasonOf(err)}`);
        }
    }
    await refetchDrawer();
    if (failures.length) {
        announceFailure(t('sidebar.heading.sleep_partial', {
            name: label, slept, total: targets.length, reasons: failures.join('; '),
        }));
    } else {
        announce(t('sidebar.heading.slept', { name: label, count: slept }));
    }
    return { slept, failed: failures.length };
}

export function sleepProject(key: string): Promise<{ slept: number; failed: number }> {
    return sleepRows(projectRows(key), projectNameFor(key) || t('sidebar.project.unnamed'));
}

export function sleepGroup(groupUuid: string): Promise<{ slept: number; failed: number }> {
    const group = groupByUuid(groupUuid);
    return sleepRows(groupRows(groupUuid), group ? group.name : groupUuid);
}

async function closeRow(row: Row): Promise<void> {
    const api = hg().API!;
    if (row.archived === true) return;
    if (row.asleep || row.closed === true) {
        if (!row.session_uuid) throw new Error('no session id recorded');
        await api.deleteSessionRecord(row.session_uuid, 'archive_anyway');
        return;
    }
    releaseIfThisTab(row);
    if (row.session_id) await api.destroySession(row.session_id);
    else await api.destroyExternalSession(row.name);
}

export async function archiveProject(key: string): Promise<boolean> {
    const name = projectNameFor(key);
    const { API: api } = hg();
    if (!name) { announceFailure(t('sidebar.project.no_name')); return false; }
    if (!api) return false;
    const rows = projectRows(key);
    const ok = await confirmOk({
        title: t('sidebar.project.archive.title'),
        message: t('sidebar.project.archive.message', { name }),
        details: rows.length
            ? t('sidebar.project.archive.detail', { count: rows.length })
            : t('sidebar.project.archive.detail_empty'),
        okLabel: t('sidebar.project.archive.confirm'),
        cancelLabel: t('sidebar.group.remove.cancel'),
        variant: 'danger',
    });
    if (!ok) return false;
    const failures: string[] = [];
    for (const row of rows) {
        try {
            await closeRow(row);
        } catch (err) {
            failures.push(`${row.label || row.name}: ${reasonOf(err)}`);
        }
    }
    if (failures.length) {
        await refetchDrawer();
        announceFailure(t('sidebar.project.archive_partial', {
            name, failed: failures.length, total: rows.length, reasons: failures.join('; '),
        }));
        return false;
    }
    try {
        await api.archiveProject(name);
    } catch (err) {
        await refetchDrawer();
        announceFailure(t('sidebar.project.archive_failed', { name, reason: reasonOf(err) }));
        return false;
    }
    await refetchDrawer();
    if (projects.status === 'ok') void projects.refresh?.();
    announce(t('sidebar.project.archived', { name, count: rows.length }));
    return true;
}

export function renameProject(key: string): boolean {
    const name = projectNameFor(key);
    const api = hg().API;
    if (!name) { announceFailure(t('sidebar.project.no_name')); return false; }
    if (!api || !headingDrawn(key)) {
        announceFailure(t('sidebar.heading.rename.no_editor'));
        return false;
    }
    return openHeadingRename({
        key,
        seed: name,
        ariaLabel: t('sidebar.project.rename.aria', { name }),
        save: (value) => api.updateProject(name, { newName: value }),
        successText: (value) => t('sidebar.project.renamed', { name: value }),
        afterSuccess: () => refetchDrawer(),
    });
}

export async function setProjectColor(name: string, color: string, projectId: number): Promise<void> {
    closeItemMenu();
    const api = hg().API;
    try {
        if (!api) { announceFailure(t('sidebar.project.color_unavailable', { name })); return; }
        await api.updateProject(name, { color });
    } catch (err) {
        announceFailure(t('sidebar.project.color_failed', { name, reason: reasonOf(err) }));
    } finally {
        setProjectColorPreview(projectId, null);
    }
}

/** @vitest-environment jsdom */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { loadLegacyDrawer, paintDrawer, type LegacyWindow } from './legacy-fixture';
import { resetSleepFoldBands, setSleepingFolded } from '../drawer/sleep-fold.svelte';
import { unmountPanel } from '../mount';
import { sidebarShell } from './shell.svelte';

let w: LegacyWindow;
let listEl: HTMLElement;

describe('all-asleep project folding (#3411)', () => {
    beforeAll(() => {
        listEl = document.createElement('div');
        listEl.id = 'session-sidebar-list';
        listEl.className = 'session-sidebar-list';
        document.body.appendChild(listEl);
        w = loadLegacyDrawer();
        w.CloudeWeb = {
            layouts: { list: () => [], get: () => null, isUnavailable: () => false },
            sidebarShell,
        };
    });

    beforeEach(() => {
        w.SessionSidebarStore.save([], [], [], {}, {});
        w.SessionSidebarSearch.setQuery('');
        w.SessionSidebarGroupStore.apply({ status: 'ok', groups: [] });
        resetSleepFoldBands();
        setSleepingFolded(true);
    });

    function paint(rows: Record<string, unknown>[]): void {
        const ctrl: Record<string, unknown> = { _rows: rows, _listing: { ok: true }, _dragging: false, _missing: [], listEl };
        ctrl.repaint = () => paintDrawer(ctrl);
        w.SessionSidebar = ctrl;
        unmountPanel(listEl.id);
        paintDrawer(ctrl);
    }

    it('hides SleepFoldRow on an all-asleep project and expands asleep agents directly when clicking the heading', () => {
        paint([
            {
                name: 'cloude_nap1', label: 'nap1', created_by_cloude: true, status: 'asleep', asleep: true,
                unread: false, is_pinned: false, project_id: 10, project_name: 'Legal Review',
                session_id: 'ses_1', session_uuid: 'su-1', kind: 'agent', agent_family: 'claude',
            },
            {
                name: 'cloude_nap2', label: 'nap2', created_by_cloude: true, status: 'asleep', asleep: true,
                unread: false, is_pinned: false, project_id: 10, project_name: 'Legal Review',
                session_id: 'ses_2', session_uuid: 'su-2', kind: 'agent', agent_family: 'claude',
            },
        ]);
        const projectBand = listEl.querySelector('.session-sidebar-group[data-group="p:10"]') as HTMLElement;
        expect(projectBand).not.toBeNull();
        expect(projectBand.getAttribute('data-all-asleep')).toBe('1');
        expect(projectBand.getAttribute('data-collapsed')).toBe('1');
        expect(projectBand.querySelector('.sb-sleep-fold')).toBeNull();
        expect(projectBand.querySelector('[data-name="cloude_nap1"]')).toBeNull();

        (projectBand.querySelector('[data-group-toggle="p:10"]') as HTMLElement).click();
        const expandedBand = listEl.querySelector('.session-sidebar-group[data-group="p:10"]') as HTMLElement;
        expect(expandedBand.getAttribute('data-collapsed')).toBe('0');
        expect(expandedBand.querySelector('.sb-sleep-fold')).toBeNull();
        expect(expandedBand.querySelector('[data-name="cloude_nap1"]')).not.toBeNull();
        expect(expandedBand.querySelector('[data-name="cloude_nap2"]')).not.toBeNull();

        (expandedBand.querySelector('[data-group-toggle="p:10"]') as HTMLElement).click();
        const recollapsed = listEl.querySelector('.session-sidebar-group[data-group="p:10"]') as HTMLElement;
        expect(recollapsed.getAttribute('data-collapsed')).toBe('1');
        expect(recollapsed.querySelector('[data-name="cloude_nap1"]')).toBeNull();
    });

    it('keeps SleepFoldRow when a project has both awake and asleep agents', () => {
        paint([
            {
                name: 'cloude_live', label: 'live', created_by_cloude: true, status: 'working', asleep: false,
                unread: false, is_pinned: false, project_id: 20, project_name: 'MixedProj',
                session_id: 'ses_live', session_uuid: 'su-live', kind: 'agent', agent_family: 'claude',
            },
            {
                name: 'cloude_nap', label: 'nap', created_by_cloude: true, status: 'asleep', asleep: true,
                unread: false, is_pinned: false, project_id: 20, project_name: 'MixedProj',
                session_id: 'ses_nap', session_uuid: 'su-nap', kind: 'agent', agent_family: 'claude',
            },
        ]);
        const projectBand = listEl.querySelector('.session-sidebar-group[data-group="p:20"]') as HTMLElement;
        expect(projectBand).not.toBeNull();
        expect(projectBand.getAttribute('data-collapsed')).toBe('0');
        expect(projectBand.querySelector('[data-name="cloude_live"]')).not.toBeNull();
        expect(projectBand.querySelector('.sb-sleep-fold')).not.toBeNull();
        expect(projectBand.querySelector('[data-name="cloude_nap"]')).toBeNull();
    });
});

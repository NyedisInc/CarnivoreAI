/** @vitest-environment jsdom */
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { loadLegacyDrawer, paintDrawer, type LegacyWindow } from './legacy-fixture';
import { resetSleepFoldBands, setSleepingFolded } from '../drawer/sleep-fold.svelte';
import { unmountPanel } from '../mount';
import { sidebarShell } from './shell.svelte';
import { installSharedTooltip, SHOW_DELAY_MS } from '../tooltip/tooltip';

let w: LegacyWindow;
let listEl: HTMLElement;

function sleeper(n: number, family: string): Record<string, unknown> {
    return {
        name: `cloude_nap${n}`, label: `nap${n}`, created_by_cloude: true, status: 'asleep', asleep: true,
        unread: false, is_pinned: false, project_id: 20, project_name: 'MixedProj',
        session_id: `ses_${n}`, session_uuid: `su-${n}`, kind: 'agent', agent_family: family,
    };
}

describe('asleep fold tooltip (#3433)', () => {
    beforeAll(() => {
        installSharedTooltip();
        listEl = document.createElement('div');
        listEl.id = 'session-sidebar-list';
        listEl.className = 'session-sidebar-list';
        document.body.appendChild(listEl);
        w = loadLegacyDrawer();
        w.CloudeWeb = { layouts: { list: () => [], get: () => null, isUnavailable: () => false }, sidebarShell };
    });

    beforeEach(() => {
        vi.useFakeTimers();
        w.SessionSidebarStore.save([], [], [], {}, {});
        w.SessionSidebarSearch.setQuery('');
        w.SessionSidebarGroupStore.apply({ status: 'ok', groups: [] });
        resetSleepFoldBands();
        setSleepingFolded(true);
        const live = { ...sleeper(0, 'claude'), name: 'cloude_live', label: 'live', status: 'working', asleep: false, session_id: 'ses_0', session_uuid: 'su-0' };
        const ctrl: Record<string, unknown> = { _rows: [live, sleeper(1, 'claude'), sleeper(2, 'codex')], _listing: { ok: true }, _dragging: false, _missing: [], listEl };
        ctrl.repaint = () => paintDrawer(ctrl);
        w.SessionSidebar = ctrl;
        unmountPanel(listEl.id);
        paintDrawer(ctrl);
    });

    function shownRows(): HTMLElement[] {
        const box = document.querySelector<HTMLElement>('.cc-tooltip');
        return box && !box.hidden ? [...box.querySelectorAll<HTMLElement>('.sb-sleep-fold__tip-row')] : [];
    }

    it('lists each sleeping session on its own line with its own icon on hover', () => {
        const toggle = listEl.querySelector('[data-sleep-fold-toggle]') as HTMLElement;
        toggle.dispatchEvent(new MouseEvent('pointerover', { bubbles: true }));
        vi.advanceTimersByTime(SHOW_DELAY_MS + 50);
        const rows = shownRows();
        expect(rows.map((r) => r.querySelector('.sb-sleep-fold__tip-name')?.textContent)).toEqual(['nap1', 'nap2']);
        expect(rows.every((r) => r.querySelector('.sb-sleep-fold__tip-icon svg'))).toBe(true);
    });

    it('shows the same list on keyboard focus', () => {
        const toggle = listEl.querySelector('[data-sleep-fold-toggle]') as HTMLElement;
        toggle.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
        vi.advanceTimersByTime(SHOW_DELAY_MS + 50);
        expect(shownRows()).toHaveLength(2);
    });

    it('draws the whole rows on the click that opens the line, and takes them away on the one that closes it', () => {
        const toggle = (): HTMLElement => listEl.querySelector('[data-sleep-fold-toggle]') as HTMLElement;
        const drawn = (): number => listEl.querySelectorAll('.sb-sleep-fold [data-asleep="1"]').length;
        expect(drawn()).toBe(0);
        toggle().click();
        expect(drawn()).toBe(2);
        toggle().click();
        expect(drawn()).toBe(0);
    });
});

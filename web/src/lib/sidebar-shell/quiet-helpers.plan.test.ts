/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as GroupStore from '../drawer/group-store';
import * as Store from '../drawer/store';
import { setQuery } from '../drawer/search';
import { setCountFilter } from '../drawer/count-filter.svelte';
import { rowCounts } from '../drawer/agent-counts';
import { cometKind } from '../comet/comet';
import { faceFacts } from '../sessions/agent-marks';
import { isFoldedGhost } from '../sessions/ghost-row';
import { buildListPlan, type ListPlan, type PaintInput, type SectionPlan } from './plan';
import type { LegacyDrawer, SidebarRow } from './legacy';

vi.mock('./pack-source.svelte', () => ({ packSource: () => [{ install_id: 'self', label: 'this one', is_self: true }], watchPack: () => {} }));

const stubs = (): LegacyDrawer => ({
    projectHeader: {
        ledHtml: (rows, collapsed) => { return collapsed ? `<led ${rows.map((r) => r.name).join(',')}>` : ''; },
        iconHtml: (n) => (n ? `<i ${n}>` : ''),
        iconForBand: (_k, p) => (p ? 'folder' : null),
    },
});

const row = (name: string, over: Partial<SidebarRow> = {}): SidebarRow =>
    ({ name, project_id: 1, project_name: 'one', agent_family: 'claude', status_source: 'transcript', status: 'idle', ...over }) as SidebarRow;

const SILENT = row('silent', { agent_managed: true, notifications_muted: true, status: 'question' });
const QUIET = row('quiet', { agent_managed: true, notifications_muted: false, status: 'idle' });
const QUIET_ASKING = row('asking', { agent_managed: true, notifications_muted: false, status: 'question' });
const QUIET_GATE = row('gate', { agent_managed: true, notifications_muted: false, status: 'idle', startup_gate: 'awaiting_startup_prompt' });
const QUIET_LOGIN = row('login', { agent_managed: true, notifications_muted: false, status: 'idle', login_expired: { message: 'please run /login' } });
const HUMAN = row('human');

function project(plan: ListPlan): SectionPlan {
    const found: SectionPlan[] = [];
    const walk = (node: unknown): void => {
        if (Array.isArray(node)) node.forEach(walk);
        else if (node && typeof node === 'object') {
            const o = node as Record<string, unknown>;
            if (o.type === 'section' && o.key === 'p:1') found.push(o as unknown as SectionPlan);
            Object.values(o).forEach(walk);
        }
    };
    walk(plan.parts);
    return found[0]!;
}

const paint = (rows: SidebarRow[], over: Partial<PaintInput> = {}): ListPlan =>
    buildListPlan(stubs(), { rows, density: 'compact', listing: { ok: true }, missing: [], arrangement: null, opts: {}, ...over })!;

const names = (plan: { name?: string }[] | undefined): string[] => (plan ?? []).map((r) => (r as { attrs: Record<string, string> }).attrs['data-name']!);

beforeEach(() => {
    setCountFilter(null);
    localStorage.clear();
    Store.load();
    setQuery('');
    GroupStore.apply({ status: 'ok', groups: [] });
});

describe('the fold rule', () => {
    it('keeps a silent ghost folded in every state and a quiet helper folded only while it is not waiting', () => {
        expect(isFoldedGhost(SILENT)).toBe(true);
        expect(isFoldedGhost(QUIET)).toBe(true);
        expect(isFoldedGhost(QUIET_ASKING)).toBe(false);
        expect(isFoldedGhost(QUIET_GATE)).toBe(false);
        expect(isFoldedGhost(QUIET_LOGIN)).toBe(false);
        expect(isFoldedGhost({ ...QUIET_LOGIN, notifications_muted: true })).toBe(true);
        expect(isFoldedGhost({ ...QUIET, status: 'notice' })).toBe(false);
        expect(isFoldedGhost(HUMAN)).toBe(false);
    });
});

describe('the sidebar plan', () => {
    it('folds the silent and the quiet rows and draws the waiting helper outside the fold', () => {
        const section = project(paint([HUMAN, SILENT, QUIET, QUIET_ASKING, QUIET_GATE]));
        expect(names(section.ghostRows as never)).toEqual(['silent', 'quiet']);
        expect(names(section.rows as never).sort()).toEqual(['asking', 'gate', 'human']);
    });

    it('lets the folded project light count a waiting helper and never a folded one', () => {
        const folded = { ...Store.current(), collapsed: ['p:1'] };
        expect(project(paint([SILENT, QUIET], { arrangement: folded })).heading.ledHtml).toBe('<led >');
        expect(project(paint([SILENT, QUIET, QUIET_ASKING], { arrangement: folded })).heading.ledHtml).toBe('<led asking>');
    });

    it('never loses an agent-managed row: each is folded or drawn, in every state', () => {
        const all = [SILENT, QUIET, QUIET_ASKING, QUIET_GATE];
        const section = project(paint(all));
        expect([...names(section.rows as never), ...names(section.ghostRows as never)].sort()).toEqual(['asking', 'gate', 'quiet', 'silent']);
    });

    it('draws every ghost as a normal row while a query or the count filter is on, so search and the filter find it', () => {
        const all = [HUMAN, SILENT, QUIET];
        setQuery('quiet');
        let section = project(paint(all, { opts: { query: 'quiet' } }));
        expect(section.ghostRows).toBeUndefined();
        expect(names(section.rows as never)).toContain('quiet');
        setQuery('');
        setCountFilter('active');
        section = project(paint(all));
        expect(section.ghostRows).toBeUndefined();
        expect(names(section.rows as never)).toContain('quiet');
    });

    it('finds a folded helper through the flat search list', () => {
        setQuery('quiet');
        const plan = paint([HUMAN, QUIET], { opts: { query: 'quiet', searchList: true } });
        expect(JSON.stringify(plan.parts)).toContain('quiet');
    });
});

describe('what a waiting quiet helper wears', () => {
    it('earns its comet and its place in the counts, and a folded one earns neither', () => {
        const facts = (r: SidebarRow) => faceFacts({ ...r, activity_status: r.status as string });
        expect(cometKind({ ...facts(QUIET_ASKING), startupGate: null, status: 'question' } as never)).toBe('question');
        expect(cometKind(facts(QUIET) as never)).toBeNull();
        expect(cometKind(facts(SILENT) as never)).toBeNull();
        expect(rowCounts(QUIET_ASKING)).toEqual({ active: true, working: false, unread: false });
        expect(rowCounts(QUIET)).toBeNull();
        expect(rowCounts(SILENT)).toBeNull();
    });
});

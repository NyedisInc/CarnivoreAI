/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as Store from '../drawer/store';
import { buildListPlan, type PaintInput } from './plan';
import type { LegacyDrawer, SidebarRow } from './legacy';

vi.mock('./company-source.svelte', () => ({
    companySource: () => ({ companies: [], companyOf: () => null }),
    watchCompanies: () => {},
}));
vi.mock('./leaders-source.svelte', async () => {
    const real = await import('./leaders');
    return { leaderIndex: () => real.indexLeaders([]), watchLeaders: () => {}, leaderRoster: () => [], projectNameOf: () => null };
});

const stubs = (): LegacyDrawer => ({ projectHeader: { ledHtml: () => '', iconHtml: () => '', iconForBand: () => null } });
const input = (rows: SidebarRow[]): PaintInput => ({ rows, density: 'compact', listing: { ok: true }, missing: [], arrangement: null, opts: { query: '' } });

interface Led { stuck?: string | null; stuckSession?: string | null }

function leds(rows: Array<Record<string, unknown>>): Record<string, Led | null> {
    const plan = buildListPlan(stubs(), input(rows as SidebarRow[]))!;
    const out: Record<string, Led | null> = {};
    const walk = (node: unknown): void => {
        if (Array.isArray(node)) { node.forEach(walk); return; }
        if (!node || typeof node !== 'object') return;
        const o = node as Record<string, unknown>;
        if (o.type === 'session' && typeof o.key === 'string') out[o.key] = (o.led as Led | null) ?? null;
        Object.values(o).forEach(walk);
    };
    walk(plan.parts);
    return out;
}

beforeEach(() => {
    (globalThis as { SessionLabel?: unknown }).SessionLabel = { resolve: (r: { label?: string | null }) => r.label ?? null };
    localStorage.clear();
    Store.load();
});

describe('the sidebar row light and the stuck mark', () => {
    it('carries the mark label and the session id for a row with something stuck, and nothing for one without', () => {
        const base = { status: 'idle', agent_family: 'claude', project_id: 5, project_name: 'p' };
        const out = leds([
            { ...base, name: 'carnivore_a', session_row_id: 1, session_id: 'ses_1', stuck: [{ kind: 'long_shell', detail: 'make build' }] },
            { ...base, name: 'carnivore_b', session_row_id: 2, session_id: 'ses_2', stuck: [] },
            { ...base, name: 'carnivore_c', session_row_id: 3, session_id: 'ses_3', stuck: null },
        ]);
        expect(out['carnivore_a']?.stuck).toContain('make build');
        expect(out['carnivore_a']?.stuckSession).toBe('ses_1');
        expect(out['carnivore_b']?.stuck).toBeNull();
        expect(out['carnivore_c']?.stuck).toBeNull();
    });
});

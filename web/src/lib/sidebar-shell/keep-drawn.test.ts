/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as Store from '../drawer/store';
import { resetSleepFoldBands, toggleSleepFoldBand } from '../drawer/sleep-fold.svelte';
import { keepUnchanged } from './keep-unchanged';
import { buildListPlan, type ListPlan, type PaintInput } from './plan';
import { keepDrawn } from './shell.svelte';
import type { LegacyDrawer, SidebarRow } from './legacy';

vi.mock('./company-source.svelte', () => ({
    companySource: () => ({ companies: [], companyOf: () => null }),
    watchCompanies: () => {},
}));
vi.mock('./leaders-source.svelte', async () => {
    const real = await import('./leaders');
    return { leaderIndex: () => real.indexLeaders([]), watchLeaders: () => {}, leaderRoster: () => [], projectNameOf: () => null };
});

function rows(status = 'idle'): SidebarRow[] {
    return [
        { name: 'a', label: 'a', status, agent_family: 'claude', session_row_id: 1, session_id: 'ses_1', project_id: 5, project_name: 'p' },
        { name: 'b', label: 'b', status: 'idle', agent_family: 'codex', session_row_id: 2, session_id: 'ses_2', project_id: 5, project_name: 'p' },
        { name: 'nap', label: 'nap', status: 'asleep', asleep: true, agent_family: 'claude', session_uuid: 'u-nap', project_id: 5, project_name: 'p' },
    ] as SidebarRow[];
}

function picture(from: SidebarRow[]): ListPlan {
    const L: LegacyDrawer = { projectHeader: { ledHtml: () => '', iconHtml: () => '<svg></svg>', iconForBand: () => 'folder' } };
    const input: PaintInput = { rows: from, density: 'detailed', listing: { ok: true }, missing: [], arrangement: null, opts: { query: '' } };
    return buildListPlan(L, input)!;
}

type Bag = Record<string, unknown>;
function drawn(node: unknown, type: string, out: Record<string, Bag> = {}): Record<string, Bag> {
    if (!node || typeof node !== 'object') return out;
    const o = node as Bag;
    if (o.type === type) out[String(o.key)] = o;
    Object.values(o).forEach((v) => drawn(v, type, out));
    return out;
}

function places(node: unknown, out: Array<[Bag, string]> = []): Array<[Bag, string]> {
    if (!node || typeof node !== 'object') return out;
    for (const [key, value] of Object.entries(node)) {
        out.push([node as Bag, key]);
        places(value, out);
    }
    return out;
}

beforeEach(() => {
    localStorage.clear();
    Store.load();
    resetSleepFoldBands();
});

describe('the next picture of the drawer', () => {
    it('is the same objects when nothing changed, and one new row when one row did', () => {
        const last = picture(rows());
        const again = keepDrawn(last, picture(rows()));
        expect(again).not.toBe(last);
        again.parts.forEach((part, i) => expect(part).toBe(last.parts[i]));

        const working = keepDrawn(last, picture(rows('working')));
        expect(working).toStrictEqual(picture(rows('working')));
        const [was, now] = [drawn(last, 'session'), drawn(working, 'session')];
        expect(now.b).toBe(was.b);
        expect(now.a).not.toBe(was.a);
    });

    it('never shows an old value: every field of a real picture, changed or removed, comes through', () => {
        const last = picture(rows('working'));
        const count = places(structuredClone(last)).length;
        expect(count).toBeGreaterThan(150);
        for (let i = 0; i < count; i += 1) {
            for (const change of ['set', 'remove'] as const) {
                const next = structuredClone(last);
                const [holder, key] = places(next)[i]!;
                if (change === 'set') holder[key] = 'moved';
                else delete holder[key];
                const want = structuredClone(next);
                expect(keepUnchanged(last, next), `${change} ${key}`).toStrictEqual(want);
                expect(next).toStrictEqual(want);
            }
        }
    });

    it('drops what left the end of a list, down to an empty one', () => {
        const three = [{ n: 1 }, { n: 2 }, { n: 3 }];
        const two = keepUnchanged(three, [{ n: 1 }, { n: 2 }]);
        expect(two).toStrictEqual([{ n: 1 }, { n: 2 }]);
        expect(two[0]).toBe(three[0]);
        expect(keepUnchanged(two, [])).toStrictEqual([]);
    });

    it('sees a field that appears, and treats what it cannot look into as changed', () => {
        const last = { a: { n: 1 }, m: new Map([[1, 1]]) };
        const next = { a: { n: 1, extra: undefined }, m: new Map([[1, 2]]) };
        const kept = keepUnchanged(last, next);
        expect('extra' in kept.a).toBe(true);
        expect(kept.m).toBe(next.m);
    });

    it('hands a part that reads the clock or a live store over new on every paint', () => {
        const list = (): ListPlan => ({ parts: [{ type: 'pack', key: 'pack' }, { type: 'section', key: 's' }] }) as unknown as ListPlan;
        const last = list();
        const next = list();
        const kept = keepDrawn(last, next);
        expect(kept.parts[0]).toBe(next.parts[0]);
        expect(kept.parts[1]).toBe(last.parts[1]);
    });
});

describe('the "N asleep" line', () => {
    it('plans a closed line as names and marks only, an open one as whole rows', () => {
        const closed = picture(rows());
        expect(Object.keys(drawn(closed, 'session'))).toEqual(['a', 'b']);
        expect(Object.keys(drawn(closed, 'folded'))).toEqual(['nap']);
        const mark = drawn(closed, 'folded').nap!;

        toggleSleepFoldBand('p:5');
        const open = picture(rows());
        const row = drawn(open, 'session').nap!;
        expect(row.name).toMatchObject(mark.name as object);
        expect(row.provider).toMatchObject(mark.provider as object);
    });
});

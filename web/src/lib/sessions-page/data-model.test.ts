import { describe, expect, test } from 'vitest';
import { NO_DATA_FILTERS, type DataGroup, counts, tableRows, formatBytes, formatDay, formatIdle, formatWhen, passes, visibleGroups, type DataAnswer, type DataRow } from './data-model';

function row(over: Partial<DataRow>): DataRow {
    return { session_uuid: 'u', title: 't', state: 'asleep', archived: false, created_at: null, last_active_at: null, idle_days: null, bytes_on_disk: null, backup: null, offload_state: null,
        offloaded_at: null, hold_until: null, offloaded_bytes: null, conversations: [], creator: 'owner', ...over };
}

const ANSWER: DataAnswer = {
    generated_at: 'x', save_available: true, save_reason: null,
    summary: { sessions: 5, projects: 2, live: 1, asleep: 2, closed: 1, offloaded: 1, disk_bytes: 30, offloaded_bytes: 700, vault_bytes: 99, backup_behind: 2 },
    projects: [
        { project_id: 1, name: 'alpha', sessions: [row({ session_uuid: 'a1', title: 'old', idle_days: 40, bytes_on_disk: 10, backup: 'behind', conversations: [{ conversation_id: 'k1', bytes: 10, offloaded: false }, { conversation_id: 'hub', bytes: 500, offloaded: false }] }), row({ session_uuid: 'a2', title: 'new', idle_days: 2, bytes_on_disk: 20, backup: 'covered', state: 'live', conversations: [{ conversation_id: 'k2', bytes: 20, offloaded: false }, { conversation_id: 'hub', bytes: 500, offloaded: false }] }),
            row({ session_uuid: 'a3', title: 'gone', state: 'offloaded', idle_days: 90, offloaded_bytes: 700, backup: 'covered', conversations: [{ conversation_id: 'k3', bytes: 700, offloaded: true }] })] },
        { project_id: 2, name: 'beta', sessions: [row({ session_uuid: 'b1', title: 'x', backup: 'none', idle_days: 1 }), row({ session_uuid: 'b2', title: 'unmeasured', state: 'closed' })] },
        { project_id: 3, name: 'empty', sessions: [] },
    ],
};

describe('filters', () => {
    test('backup attention keeps behind and none, covered keeps only covered, not measured keeps only null', () => {
        const ids = (backup: 'ok' | 'attn' | 'unk') => visibleGroups(ANSWER, { ...NO_DATA_FILTERS, backup }).flatMap((g) => g.rows.map((r) => r.session_uuid)).sort();
        expect(ids('attn')).toEqual(['a1', 'b1']);
        expect(ids('ok')).toEqual(['a2', 'a3']);
        expect(ids('unk')).toEqual(['b2']);
    });
    test('offload yes is exactly the offloaded state and no is everything else; the state filter and the find stack', () => {
        expect(visibleGroups(ANSWER, { ...NO_DATA_FILTERS, offload: 'yes' }).flatMap((g) => g.rows).map((r) => r.session_uuid)).toEqual(['a3']);
        expect(visibleGroups(ANSWER, { ...NO_DATA_FILTERS, offload: 'no' }).flatMap((g) => g.rows)).toHaveLength(4);
        expect(passes(ANSWER.projects[0]!.sessions[0]!, { ...NO_DATA_FILTERS, state: 'live' }, 'alpha')).toBe(false);
        expect(visibleGroups(ANSWER, { ...NO_DATA_FILTERS, q: 'BETA' }).map((g) => g.name)).toEqual(['beta']);
    });
});

describe('sort and groups', () => {
    test('idle puts the longest first with an unknown idle last; size uses offloaded bytes for an offloaded row; groups with no visible row are left out', () => {
        const groups = visibleGroups(ANSWER, NO_DATA_FILTERS);
        expect(groups.map((g) => g.name)).toEqual(['alpha', 'beta']);
        expect(groups[0]!.rows.map((r) => r.session_uuid)).toEqual(['a3', 'a1', 'a2']);
        expect(groups[1]!.rows.map((r) => r.session_uuid)).toEqual(['b1', 'b2']);
        expect(visibleGroups(ANSWER, { ...NO_DATA_FILTERS, sort: 'size' })[0]!.rows.map((r) => r.session_uuid)).toEqual(['a3', 'a2', 'a1']);
    });
    test('a group heading counts its visible live and offloaded rows and sums only measured bytes (null when none is measured)', () => {
        const [alpha, beta] = visibleGroups(ANSWER, NO_DATA_FILTERS) as [DataGroup, DataGroup];
        expect([alpha.bytes, alpha.live, alpha.offloaded]).toEqual([1230, 1, 1]);
        expect(beta.bytes).toBeNull();
        expect(counts([alpha, beta], ANSWER)).toEqual({ shown: 5, total: 5 });
    });
});

describe('cells', () => {
    test('null stays null, never zero', () => {
        expect([formatBytes(null), formatIdle(null), formatWhen(null), formatDay(null)]).toEqual([null, null, null, null]);
        expect(formatBytes(0)).toBe('0 KB');
        expect(formatWhen('not a time')).toBeNull();
    });
    test('sizes, idle and times read the way the mock drew them', () => {
        expect(formatBytes(6316155)).toBe('6.3 MB');
        expect(formatBytes(17970472)).toBe('18 MB');
        expect(formatBytes(1_250_000_000)).toBe('1.3 GB');
        expect([formatIdle(0.1), formatIdle(283.2)]).toEqual(['2h', '283d']);
        expect(formatWhen('2026-12-03T16:44:25+00:00')).toMatch(/^12\/0[34] \d\d:\d\d$/);
        expect(formatDay('2026-12-07T12:00:00+00:00')).toMatch(/^12\/0[78]$/);
    });
});

describe('the flat table rows', () => {
    test('each visible group is one band row then its sessions, in order, with unique keys', () => {
        const flat = tableRows(visibleGroups(ANSWER, NO_DATA_FILTERS));
        expect(flat.map((r) => r.kind)).toEqual(['band', 'row', 'row', 'row', 'band', 'row', 'row']);
        expect(new Set(flat.map((r) => r.key)).size).toBe(flat.length);
    });
});

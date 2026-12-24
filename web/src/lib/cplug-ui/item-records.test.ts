import { afterEach, describe, expect, test } from 'vitest';
import { pluginsStore, type SlotContribution, type StoreCplugRow } from '../plugins/store.svelte';
import { ITEM_RECORDS_SLOT, itemRecordGroups } from './item-records';

const row = (over: Partial<StoreCplugRow> = {}): StoreCplugRow =>
    ({ id: 'handoffs', name: 'Handoffs', enabled: true, state: 'active', runtime_paused: false, granted_ui_slots: [ITEM_RECORDS_SLOT],
       ui_contribute: { [ITEM_RECORDS_SLOT]: [{ label: 'handoffs' }] }, routes: [], declared_tools: [], ...over }) as StoreCplugRow;
const rec = (item: Record<string, unknown>, pluginId = 'handoffs'): SlotContribution => ({
    plugin_id: pluginId, install_key: `k-${pluginId}`, slot: ITEM_RECORDS_SLOT, declared_slot: ITEM_RECORDS_SLOT, item,
});
function seed(rows: StoreCplugRow[], slots: SlotContribution[]): void {
    pluginsStore.rows = rows;
    pluginsStore.slots = { [ITEM_RECORDS_SLOT]: slots };
}
const ran = { item_id: 2944, title: 'printer-reset', state: 'ran', tone: 'ok', at: 1797700000 };

afterEach(() => seed([], []));

describe('itemRecordGroups', () => {
    test('a task shows only its own records, under the manifest label', () => {
        seed([row()], [rec(ran), rec({ ...ran, item_id: 7, title: 'other' })]);
        expect(itemRecordGroups(2944)).toEqual([{ pluginId: 'handoffs', label: 'handoffs', records: [{ ...ran }] }]);
    });
    test('an off, paused or unconsented plugin shows nothing', () => {
        for (const over of [{ enabled: false }, { runtime_paused: true }, { granted_ui_slots: [] }]) {
            seed([row(over)], [rec(ran)]);
            expect(itemRecordGroups(2944)).toEqual([]);
        }
    });
    test('a record with an unknown tone is dropped', () => {
        seed([row()], [rec({ ...ran, tone: 'red' })]);
        expect(itemRecordGroups(2944)).toEqual([]);
    });
    test('no label in the manifest falls back to the plugin name', () => {
        seed([row({ ui_contribute: {} } as Partial<StoreCplugRow>)], [rec(ran)]);
        expect(itemRecordGroups(2944)[0].label).toBe('Handoffs');
    });
});

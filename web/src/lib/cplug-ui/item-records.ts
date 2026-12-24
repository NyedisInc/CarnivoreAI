import { hasSlotConsent, isPluginRowActive } from '../plugins/slot-actions';
import { pluginsStore, type StoreCplugRow } from '../plugins/store.svelte';

export const ITEM_RECORDS_SLOT = 'taskmanager.item_records';
export const ITEM_RECORD_TONES = ['waiting', 'running', 'ok', 'failed', 'none'] as const;
export type ItemRecordTone = (typeof ITEM_RECORD_TONES)[number];

export interface ItemRecord {
    readonly item_id: number;
    readonly title: string;
    readonly state: string;
    readonly tone: ItemRecordTone;
    readonly at?: number;
}

/* the plugin's own */
export interface ItemRecordGroup {
    readonly pluginId: string;
    readonly label: string;
    readonly records: readonly ItemRecord[];
}

function recordsLabel(row: StoreCplugRow): string {
    const entry = (row.ui_contribute as Readonly<Record<string, readonly Readonly<Record<string, unknown>>[]>> | undefined)?.[ITEM_RECORDS_SLOT]?.[0];
    const label = entry?.label;
    return typeof label === 'string' && label.trim() ? label.trim() : String(row.name ?? row.id);
}

function asRecord(raw: Readonly<Record<string, unknown>>): ItemRecord | null {
    const { item_id: id, title, state, tone, at } = raw;
    if (typeof id !== 'number' || typeof title !== 'string' || typeof state !== 'string') return null;
    if (!ITEM_RECORD_TONES.includes(tone as ItemRecordTone)) return null;
    const out: ItemRecord = { item_id: id, title, state, tone: tone as ItemRecordTone };
    return typeof at === 'number' ? { ...out, at } : out;
}

export function itemRecordGroups(itemId: number): readonly ItemRecordGroup[] {
    const byPlugin = new Map<string, ItemRecord[]>();
    for (const entry of pluginsStore.slotsFor(ITEM_RECORDS_SLOT)) {
        const record = asRecord(entry.item);
        if (!record || record.item_id !== itemId) continue;
        byPlugin.set(entry.plugin_id, [...(byPlugin.get(entry.plugin_id) ?? []), record]);
    }
    const groups: ItemRecordGroup[] = [];
    for (const [pluginId, records] of [...byPlugin].sort(([a], [b]) => a.localeCompare(b))) {
        const row = pluginsStore.rowOf(pluginId);
        if (!isPluginRowActive(row) || !hasSlotConsent(row, ITEM_RECORDS_SLOT)) continue;
        groups.push({ pluginId, label: recordsLabel(row), records });
    }
    return groups;
}

/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { setLocale } from '../../lib/i18n/index.svelte';
import { pluginsStore, type StoreCplugRow } from '../../lib/plugins/store.svelte';
import { ITEM_RECORDS_SLOT } from '../../lib/cplug-ui/item-records';
import TaskManagerRecords from './TaskManagerRecords.svelte';

setLocale('en');
const row = { id: 'handoffs', name: 'Handoffs', enabled: true, state: 'active', runtime_paused: false, granted_ui_slots: [ITEM_RECORDS_SLOT],
  ui_contribute: { [ITEM_RECORDS_SLOT]: [{ label: 'handoffs' }] }, routes: [], declared_tools: [] } as unknown as StoreCplugRow;
const rec = (item_id: number, title: string, state: string, tone: string) => ({
  plugin_id: 'handoffs', install_key: 'k', slot: ITEM_RECORDS_SLOT, declared_slot: ITEM_RECORDS_SLOT, item: { item_id, title, state, tone, at: 1797700000 } });

let host: HTMLElement;
let app: Record<string, unknown> | null = null;
afterEach(() => { if (app) unmount(app); app = null; host?.remove(); pluginsStore.rows = []; pluginsStore.slots = {}; });

describe('TaskManagerRecords', () => {
  test("a task draws its own records under the plugin's label, each state in its tone", () => {
    pluginsStore.rows = [row];
    pluginsStore.slots = { [ITEM_RECORDS_SLOT]: [rec(2944, 'printer-reset', '3 ran', 'ok'), rec(7, 'other-task', 'queued', 'waiting')] };
    host = document.body.appendChild(document.createElement('div'));
    app = mount(TaskManagerRecords, { target: host, props: { itemId: 2944 } });
    flushSync();
    const line = host.querySelector('[data-task-manager-records="handoffs"]');
    expect(line?.textContent).toContain('handoffs');
    expect(line?.textContent).toContain('printer-reset');
    expect(line?.textContent).not.toContain('other-task');
    expect(host.querySelector('.tkm-records-state--ok')?.textContent).toBe('3 ran');
  });
  test('a task with no records draws nothing', () => {
    pluginsStore.rows = [row];
    host = document.body.appendChild(document.createElement('div'));
    app = mount(TaskManagerRecords, { target: host, props: { itemId: 2944 } });
    flushSync();
    expect(host.querySelector('[data-task-manager-records]')).toBeNull();
  });
});

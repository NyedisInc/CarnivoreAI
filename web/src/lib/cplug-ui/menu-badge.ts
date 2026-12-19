import type { TabTone } from '../dynamic-tabs/types';
import { hasSlotConsent, isPluginRowActive } from '../plugins/slot-actions';
import { pluginsStore } from '../plugins/store.svelte';

export const MENU_BADGE_SLOT = 'menu.badge';

/* there is nothing */
export function menuBadgeCount(pluginId: string): number | null {
    const row = pluginsStore.rowOf(pluginId);
    if (!isPluginRowActive(row) || !hasSlotConsent(row, MENU_BADGE_SLOT)) return null;
    const mine = pluginsStore.slotsFor(MENU_BADGE_SLOT).find((entry) => entry.plugin_id === pluginId);
    const count = mine?.item.count;
    return typeof count === 'number' && Number.isInteger(count) && count > 0 ? count : null;
}

export function menuBadgeTone(pluginId: string): TabTone {
    return menuBadgeCount(pluginId) === null ? 'default' : 'question';
}

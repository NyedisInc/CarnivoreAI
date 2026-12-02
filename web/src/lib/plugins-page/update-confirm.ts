import type { Translate } from '../sessions/types';
import { permissionLabel, type CplugItem, type CplugSheet } from './cplugs-adapter';

export interface UpdateCard {
    readonly title: string;
    readonly holds: string;
    readonly dropped: string | null;
}

export function updateCard(plugin: CplugItem, sheet: CplugSheet | undefined, t: Translate): UpdateCard | null {
    if (plugin.state !== 'needs_approval' || sheet?.update_kind !== 'code_only') return null;
    const held = [...sheet.permissions.map((p) => permissionLabel(p.name, t)), ...(sheet.ui_slots ?? []).map((s) => s.slot)];
    const gone = sheet.dropped ?? {};
    const dropped = [...(gone.permissions ?? []).map((p) => permissionLabel(p, t)), ...(gone.ui_slots ?? []), ...(gone.secrets ?? [])];
    return {
        title: t(sheet.direction === 'update' ? 'plugins.page.update.title' : 'plugins.page.update.title_changed',
            { name: plugin.name, from: sheet.from_version ?? '', to: sheet.to_version ?? plugin.version }),
        holds: held.length > 0 ? t('plugins.page.update.holds', { list: held.join(', ') }) : t('plugins.page.update.holds_none'),
        dropped: dropped.length > 0 ? t('plugins.page.update.dropped', { list: dropped.join(', ') }) : null,
    };
}

import { t } from '../i18n/index.svelte';
import { confirmOk, MIDDLE_BUTTON, onMiddleClick } from '../confirm-ok/confirm-ok';
import { announce } from './interaction-globals';
import { awakeRows, groupRows, sleepGroup } from './heading-project-actions';
import { groupByUuid } from '../drawer/group-store';

const GROUP_KEBAB = '[data-group-menu]';

function groupUuidOfRow(row: Element): string | null {
    return row.querySelector(GROUP_KEBAB)?.getAttribute('data-group-menu') || null;
}

export async function sleepGroupAfterConfirm(groupUuid: string): Promise<boolean> {
    const name = groupByUuid(groupUuid)?.name ?? groupUuid;
    const count = awakeRows(groupRows(groupUuid)).length;
    if (count === 0) {
        announce(t('sidebar.heading.sleep_none', { name }));
        return false;
    }
    const ok = await confirmOk({
        title: t('sidebar.group.sleep_confirm.title'),
        message: t('sidebar.group.sleep_confirm.message', { count, name }),
    });
    if (!ok) return false;
    return (await sleepGroup(groupUuid)).slept > 0;
}

export function onGroupMiddleDown(e: MouseEvent): void {
    if (e.button !== MIDDLE_BUTTON || !(e.currentTarget instanceof Element) || !groupUuidOfRow(e.currentTarget)) return;
    e.preventDefault();
}

export function onGroupAuxClick(e: MouseEvent): void {
    const row = e.currentTarget;
    const uuid = row instanceof Element ? groupUuidOfRow(row) : null;
    if (!uuid) return;
    onMiddleClick(e, () => void sleepGroupAfterConfirm(uuid));
}

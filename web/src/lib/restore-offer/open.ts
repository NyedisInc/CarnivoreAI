import { mountPanel, unmountPanel } from '../mount';
import NotifyTick from './NotifyTick.svelte';

export interface NotifyTickHandle {
    checked(): boolean;
    destroy(): void;
}

export function mountRestoreNotify(containerId: string, checked = true): NotifyTickHandle | null {
    const host = mountPanel(containerId, NotifyTick, { checked });
    if (!host) return null;
    const call = host as unknown as { isChecked: () => boolean };
    return { checked: () => call.isChecked(), destroy: () => { unmountPanel(containerId); } };
}

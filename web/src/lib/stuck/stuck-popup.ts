import { mountInto } from '../mount';
import type { FieldBox } from '../dropdown/placement';
import StuckPopup from './StuckPopup.svelte';
import { stuckApi, type StuckApi } from './stuck-api';

let closeOpen: (() => void) | null = null;

export interface OpenStuckPopup {
    sessionId: string;
    from?: Element | null;
    api?: StuckApi;
}

export function openStuckPopup(options: OpenStuckPopup): () => void {
    closeOpen?.();
    const host = document.createElement('div');
    document.body.appendChild(host);
    const rect = options.from?.getBoundingClientRect();
    const box: FieldBox | null = rect ? { top: rect.top, bottom: rect.bottom, left: rect.left, width: rect.width } : null;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    let stop: (() => void) | null = null;
    const close = (): void => {
        if (!stop) return;
        const unmount = stop;
        stop = null;
        unmount();
        host.remove();
        if (closeOpen === close) closeOpen = null;
    };
    stop = mountInto(host, StuckPopup, { sessionId: options.sessionId, box, opener, api: options.api ?? stuckApi, onClose: close });
    closeOpen = close;
    return close;
}

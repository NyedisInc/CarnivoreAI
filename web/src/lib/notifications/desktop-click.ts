import { goTo, type NavTarget } from '../nav-items/nav-items';
import { openNotifyMedia } from './notify-media-popup';

export const NOTIFY_CLICK_MESSAGE = 'carnivore.notify-click';

const ID = /^[A-Za-z0-9_:.-]{0,200}$/;
const HEX32 = /^[0-9a-f]{32}$/;

export interface NotifyClickMedia {
    toastId: string;
    mediaId: string;
}

export function targetOf(data: unknown): NavTarget | null {
    const d = data as { type?: unknown; session_id?: unknown; tmux_name?: unknown } | null;
    if (!d || typeof d !== 'object' || d.type !== NOTIFY_CLICK_MESSAGE) return null;
    const id = typeof d.session_id === 'string' && ID.test(d.session_id) ? d.session_id : '';
    const tmuxName = typeof d.tmux_name === 'string' && ID.test(d.tmux_name) ? d.tmux_name : '';
    return id || tmuxName ? { kind: 'session', id, tmuxName } : null;
}

export function mediaOf(data: unknown): NotifyClickMedia | null {
    const d = data as { type?: unknown; toast_id?: unknown; media_id?: unknown } | null;
    if (!d || typeof d !== 'object' || d.type !== NOTIFY_CLICK_MESSAGE) return null;
    const toastId = typeof d.toast_id === 'string' && ID.test(d.toast_id) ? d.toast_id : '';
    const mediaId = typeof d.media_id === 'string' && HEX32.test(d.media_id) ? d.media_id : '';
    return toastId || mediaId ? { toastId, mediaId } : null;
}

let installed = false;

export function installDesktopClick(
    go: (target: NavTarget) => Promise<boolean> = goTo,
    openMedia: (opts: { toastId?: string; mediaId?: string }) => Promise<boolean> = openNotifyMedia,
): void {
    if (installed) return;
    installed = true;
    window.addEventListener('message', (event: MessageEvent) => {
        if (event.source !== window || event.origin !== window.location.origin) return;
        const target = targetOf(event.data);
        const media = mediaOf(event.data);
        if (target) void go(target);
        if (media) void openMedia(media);
    });
}

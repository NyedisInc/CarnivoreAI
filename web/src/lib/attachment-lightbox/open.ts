import { mountPanel, unmountPanel } from '../mount';
import { hostDocument } from '../sessions/env';
import { t } from '../i18n/index.svelte';
import MediaLightbox from '../help/MediaLightbox.svelte';

export const ATTACHMENT_LIGHTBOX_ID = 'attachment-lightbox';

let liveUrl: string | null = null;

export function closeAttachmentLightbox(): boolean {
    const was = unmountPanel(ATTACHMENT_LIGHTBOX_ID);
    if (liveUrl) {
        URL.revokeObjectURL(liveUrl);
        liveUrl = null;
    }
    return was;
}

export interface AttachmentLightboxOptions {
    kind?: 'image' | 'video';
    detail?: string;
    poster?: string;
    initialFullscreen?: boolean;
    shareUrl?: string;
}

export function openAttachmentLightbox(
    source: Blob | string,
    name: string,
    returnFocus?: HTMLElement | null,
    opts?: AttachmentLightboxOptions,
): boolean {
    const doc = hostDocument();
    if (!doc || !source) return false;
    closeAttachmentLightbox();
    let host = doc.getElementById(ATTACHMENT_LIGHTBOX_ID);
    if (!host) {
        host = doc.createElement('div');
        host.id = ATTACHMENT_LIGHTBOX_ID;
        doc.body.appendChild(host);
    }
    returnFocus?.focus();
    const src = typeof source === 'string' ? source : (liveUrl = URL.createObjectURL(source));
    const mounted = mountPanel(ATTACHMENT_LIGHTBOX_ID, MediaLightbox, {
        src,
        alt: name || t('toast.attachment.preview_alt'),
        caption: name || undefined,
        kind: opts?.kind,
        poster: opts?.poster,
        detail: opts?.detail,
        initialFullscreen: opts?.initialFullscreen,
        shareUrl: opts?.shareUrl,
        onClose: () => void closeAttachmentLightbox(),
    });
    if (mounted === null) closeAttachmentLightbox();
    return mounted !== null;
}

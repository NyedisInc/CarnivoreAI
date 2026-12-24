import { authFetch, authFetchBlob } from '../../opscenter/api/auth.svelte';
import { openAttachmentLightbox, type AttachmentLightboxOptions } from '../attachment-lightbox/open';
import { goTo, type NavTarget } from '../nav-items/nav-items';
import { hostWindow } from '../sessions/env';

export const NOTIFY_TOAST_PARAM = 'notify_toast';
export const NOTIFY_MEDIA_PARAM = 'notify_media';
export const NOTIFY_SESSION_PARAM = 'notify_session';
export const NOTIFY_FULLSCREEN_PARAM = 'notify_fullscreen';

const ID_RX = /^[A-Za-z0-9_:.-]{1,200}$/;
const HEX32_RX = /^[0-9a-f]{32}$/;

export interface NotifyCardMediaResponse {
    kind?: string;
    type?: string;
    title?: string;
    body?: string;
    remote_origin?: string | null;
    card?: {
        strip?: string[];
        agent?: string;
        computer?: string;
        caption?: string;
        w?: number;
        h?: number;
        dur?: number;
    };
    media?: {
        id?: string;
        mime?: string;
        bytes?: number;
        w?: number;
        h?: number;
        dur?: number;
        name?: string;
        source_path?: string;
    };
}

export interface NotifyMediaTicketResponse {
    url: string;
    poster_url?: string | null;
    kind?: 'image' | 'video';
    mime?: string;
    bytes?: number;
    expires_in?: number;
    remote_origin?: string | null;
}

function isLocalOrigin(origin: string): boolean {
    try {
        const parsed = new URL(origin);
        const h = parsed.hostname.toLowerCase();
        if (parsed.protocol !== 'https:') return true;
        return (
            h === 'localhost'
            || h === '127.0.0.1'
            || h === '::1'
            || h.endsWith('.local')
            || h.startsWith('10.')
            || h.startsWith('192.168.')
            || /^172\.(1[6-9]|2\d|3[01])\./.test(h)
        );
    } catch {
        return true;
    }
}

export function buildReviewMediaUrl(opts: {
    remoteOrigin?: string | null;
    toastId?: string | null;
    mediaId?: string | null;
    sessionId?: string | null;
    fullscreen?: boolean;
}): string | null {
    const toastId = typeof opts.toastId === 'string' && ID_RX.test(opts.toastId) ? opts.toastId : '';
    const mediaId = typeof opts.mediaId === 'string' && HEX32_RX.test(opts.mediaId) ? opts.mediaId : '';
    const sessionId = typeof opts.sessionId === 'string' && ID_RX.test(opts.sessionId) ? opts.sessionId : '';
    if (!toastId && !mediaId) return null;

    const currentOrigin = hostWindow()?.location?.origin ?? '';
    const remote = typeof opts.remoteOrigin === 'string' && /^https:\/\/[^/\s]+$/i.test(opts.remoteOrigin.trim())
        ? opts.remoteOrigin.trim()
        : '';
    const origin = (currentOrigin && !isLocalOrigin(currentOrigin)) ? currentOrigin : (remote || currentOrigin);
    if (!origin) return null;

    const params = new URLSearchParams();
    if (toastId) params.set(NOTIFY_TOAST_PARAM, toastId);
    if (mediaId) params.set(NOTIFY_MEDIA_PARAM, mediaId);
    if (sessionId) params.set(NOTIFY_SESSION_PARAM, sessionId);
    if (opts.fullscreen !== false) params.set(NOTIFY_FULLSCREEN_PARAM, '1');
    return `${origin}/?${params.toString()}`;
}

export interface OpenNotifyMediaDeps {
    fetchCard?: (toastId: string) => Promise<NotifyCardMediaResponse | null>;
    fetchTicket?: (mediaId: string) => Promise<NotifyMediaTicketResponse | null>;
    fetchMedia?: (mediaId: string) => Promise<Blob>;
    openLightbox?: (source: Blob | string, name: string, returnFocus?: HTMLElement | null, opts?: AttachmentLightboxOptions) => boolean;
}

export function fetchNotifyMediaTicket(mediaId: string): Promise<NotifyMediaTicketResponse | null> {
    if (!HEX32_RX.test(mediaId)) return Promise.resolve(null);
    return authFetch<NotifyMediaTicketResponse>(`/notifications/media/${mediaId}/ticket`, { method: 'POST' }).catch(() => null);
}

const cardCache = new Map<string, Promise<NotifyCardMediaResponse | null>>();
const CARD_CACHE_MAX = 64;

export function fetchNotifyCard(toastId: string): Promise<NotifyCardMediaResponse | null> {
    if (!ID_RX.test(toastId)) return Promise.resolve(null);
    const existing = cardCache.get(toastId);
    if (existing) return existing;
    const req = authFetch<NotifyCardMediaResponse>(`/notifications/cards/${encodeURIComponent(toastId)}`).catch(() => null);
    cardCache.set(toastId, req);
    if (cardCache.size > CARD_CACHE_MAX) {
        const oldest = cardCache.keys().next().value;
        if (oldest !== undefined) cardCache.delete(oldest);
    }
    return req;
}

export function resetNotifyCardCache(): void {
    cardCache.clear();
}

function formatDuration(sec: number): string {
    const whole = Math.max(0, Math.round(sec));
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

export function formatNotifyMediaMeta(
    kind: 'image' | 'video',
    data: NotifyCardMediaResponse | null,
): { title: string; detail: string | undefined } {
    const card = data?.card;
    const where = [card?.agent || card?.strip?.[1], card?.computer || card?.strip?.[2]]
        .filter((s): s is string => typeof s === 'string' && s.trim().length > 0)
        .join(' · ');
    const label = kind === 'video' ? 'VIDEO' : 'IMAGE';
    const title = where ? `${label} · ${where}` : label;

    const text = (card?.caption || data?.body || '').trim();
    const parts: string[] = [];
    if (text) parts.push(text);
    const w = card?.w ?? data?.media?.w;
    const h = card?.h ?? data?.media?.h;
    const dur = card?.dur ?? data?.media?.dur;
    if (kind === 'video' && typeof dur === 'number' && dur > 0) {
        parts.push(formatDuration(dur));
    } else if (kind === 'image' && typeof w === 'number' && w > 0 && typeof h === 'number' && h > 0) {
        parts.push(`${w} × ${h}`);
    }
    return { title, detail: parts.length ? parts.join(' — ') : undefined };
}

export async function openNotifyMedia(
    opts: { toastId?: string; mediaId?: string; fullscreen?: boolean; returnFocus?: HTMLElement | null },
    deps: OpenNotifyMediaDeps = {},
): Promise<boolean> {
    const toastId = typeof opts.toastId === 'string' && ID_RX.test(opts.toastId) ? opts.toastId : '';
    const explicitMediaId = typeof opts.mediaId === 'string' && HEX32_RX.test(opts.mediaId) ? opts.mediaId : '';
    if (!toastId && !explicitMediaId) return false;

    const readCard = deps.fetchCard ?? fetchNotifyCard;
    const useTicket = deps.fetchTicket !== undefined || deps.fetchMedia === undefined;
    const readTicket = deps.fetchTicket ?? fetchNotifyMediaTicket;
    const readMedia = deps.fetchMedia ?? ((id: string) => authFetchBlob(`/notifications/media/${id}`));
    const show = deps.openLightbox ?? openAttachmentLightbox;

    let data: NotifyCardMediaResponse | null = null;
    let ticket: NotifyMediaTicketResponse | null = null;
    if (toastId && explicitMediaId && useTicket) {
        [data, ticket] = await Promise.all([readCard(toastId), readTicket(explicitMediaId)]);
    } else if (toastId) {
        data = await readCard(toastId);
    }
    if (data && data.kind !== 'image' && data.kind !== 'video' && !explicitMediaId) return false;

    const cardMediaId = typeof data?.media?.id === 'string' && HEX32_RX.test(data.media.id) ? data.media.id : '';
    const mediaId = cardMediaId || explicitMediaId;
    if (!mediaId) return false;

    if (useTicket && !ticket) {
        ticket = await readTicket(mediaId);
    }

    const remoteOrigin = data?.remote_origin ?? ticket?.remote_origin ?? null;
    const shareUrl = remoteOrigin
        ? buildReviewMediaUrl({ remoteOrigin, toastId: toastId || undefined, mediaId, fullscreen: true })
        : null;

    if (ticket && typeof ticket.url === 'string' && ticket.url.startsWith('/')) {
        const mime = String(ticket.mime || data?.media?.mime || '').toLowerCase();
        const kind: 'image' | 'video' =
            ticket.kind === 'video' || data?.kind === 'video' || mime.startsWith('video/') ? 'video' : 'image';
        const { title, detail } = formatNotifyMediaMeta(kind, data);
        const poster = typeof ticket.poster_url === 'string' && ticket.poster_url.startsWith('/') ? ticket.poster_url : undefined;
        const lightboxOpts: AttachmentLightboxOptions = { kind, detail, poster };
        if (opts.fullscreen) lightboxOpts.initialFullscreen = true;
        if (shareUrl) lightboxOpts.shareUrl = shareUrl;
        return show(ticket.url, title, opts.returnFocus ?? null, lightboxOpts);
    }

    let blob: Blob;
    try {
        blob = await readMedia(mediaId);
    } catch {
        return false;
    }

    const mime = String(data?.media?.mime || blob.type || '').toLowerCase();
    const kind: 'image' | 'video' =
        data?.kind === 'video' || mime.startsWith('video/') ? 'video' : 'image';
    const { title, detail } = formatNotifyMediaMeta(kind, data);
    const lightboxOpts: AttachmentLightboxOptions = { kind, detail };
    if (opts.fullscreen) lightboxOpts.initialFullscreen = true;
    if (shareUrl) lightboxOpts.shareUrl = shareUrl;
    return show(blob, title, opts.returnFocus ?? null, lightboxOpts);
}

export function wireNotifyMediaOpeners(
    go: (target: NavTarget) => Promise<boolean> = goTo,
    opener: (opts: { toastId?: string; mediaId?: string; fullscreen?: boolean }) => Promise<boolean> = openNotifyMedia,
): void {
    const win = hostWindow();
    if (!win || (win as { __notifyMediaOpenersWired?: boolean }).__notifyMediaOpenersWired) return;
    (win as { __notifyMediaOpenersWired?: boolean }).__notifyMediaOpenersWired = true;
    try {
        const url = new URL(win.location.href);
        const rawToast = url.searchParams.get(NOTIFY_TOAST_PARAM) || '';
        const rawMedia = url.searchParams.get(NOTIFY_MEDIA_PARAM) || '';
        const rawSession = url.searchParams.get(NOTIFY_SESSION_PARAM) || '';
        const rawFs = url.searchParams.get(NOTIFY_FULLSCREEN_PARAM) || '';
        const toastId = ID_RX.test(rawToast) ? rawToast : '';
        const mediaId = HEX32_RX.test(rawMedia) ? rawMedia : '';
        const sessionId = ID_RX.test(rawSession) ? rawSession : '';
        const fullscreen = rawFs === '1' || rawFs === 'true';
        if (!toastId && !mediaId && !sessionId) return;

        url.searchParams.delete(NOTIFY_TOAST_PARAM);
        url.searchParams.delete(NOTIFY_MEDIA_PARAM);
        url.searchParams.delete(NOTIFY_SESSION_PARAM);
        url.searchParams.delete(NOTIFY_FULLSCREEN_PARAM);
        win.history.replaceState(null, '', url.pathname + url.search + url.hash);

        const launch = (): void => {
            if (sessionId) void go({ kind: 'session', id: sessionId, tmuxName: '' });
            if (toastId || mediaId) {
                const openOpts: { toastId?: string; mediaId?: string; fullscreen?: boolean } = { toastId, mediaId };
                if (fullscreen) openOpts.fullscreen = true;
                void opener(openOpts);
            }
        };

        const auth = (win as unknown as { Auth?: { isAuthenticated?: () => boolean } }).Auth;
        if (auth && typeof auth.isAuthenticated === 'function' && !auth.isAuthenticated()) {
            win.addEventListener('authenticated', launch, { once: true });
        } else {
            launch();
        }
    } catch {
    }
}

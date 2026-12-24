// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from 'vitest';

import { findRunningSessionBySlug } from '../launchpad/deep-link';
import { mediaOf, NOTIFY_CLICK_MESSAGE } from './desktop-click';
import {
    buildReviewMediaUrl,
    formatNotifyMediaMeta,
    openNotifyMedia,
    resetNotifyCardCache,
    wireNotifyMediaOpeners,
} from './notify-media-popup';

afterEach(() => {
    resetNotifyCardCache();
    (window as unknown as { __notifyMediaOpenersWired?: boolean }).__notifyMediaOpenersWired = false;
    window.history.replaceState(null, '', '/');
});

describe('findRunningSessionBySlug prefixed tmux slugs (#3534)', () => {
    const rows = [
        { name: 'carnivore_game', label: 'Game', session_id: 'ses_1', is_active: true },
        { name: 'cloude_api', label: 'API Server', session_id: 'ses_2', is_active: true },
    ];

    test('matches raw carnivore_ and cloude_ tmux names from push paths as well as stripped slugs', () => {
        expect(findRunningSessionBySlug(rows, 'carnivore_game')?.session_id).toBe('ses_1');
        expect(findRunningSessionBySlug(rows, 'game')?.session_id).toBe('ses_1');
        expect(findRunningSessionBySlug(rows, 'cloude_game')?.session_id).toBe('ses_1');
        expect(findRunningSessionBySlug(rows, 'cloude_api')?.session_id).toBe('ses_2');
        expect(findRunningSessionBySlug(rows, 'api')?.session_id).toBe('ses_2');
        expect(findRunningSessionBySlug(rows, 'Game')?.session_id).toBe('ses_1');
    });
});

describe('notify-media-popup (#3534)', () => {
    const HEX = 'a'.repeat(32);

    test('opens image lightbox with caption and dimensions from fetched card', async () => {
        const opened: unknown[] = [];
        const ok = await openNotifyMedia(
            { toastId: 'toast_1' },
            {
                fetchCard: async () => ({
                    kind: 'image',
                    body: 'fallback',
                    card: { agent: 'Game', computer: 'nostromo', caption: 'Compare Soho shelves', w: 3930, h: 3536 },
                    media: { id: HEX, mime: 'image/png' },
                }),
                fetchMedia: async (id) => {
                    expect(id).toBe(HEX);
                    return new Blob(['png'], { type: 'image/png' });
                },
                openLightbox: (blob, name, _focus, opts) => {
                    opened.push({ blob, name, opts });
                    return true;
                },
            },
        );
        expect(ok).toBe(true);
        expect(opened).toHaveLength(1);
        expect(opened[0]).toMatchObject({
            name: 'IMAGE · Game · nostromo',
            opts: { kind: 'image', detail: 'Compare Soho shelves — 3930 × 3536' },
        });
    });

    test('opens video lightbox with duration and skips non-media toasts', async () => {
        const opened: unknown[] = [];
        const okVideo = await openNotifyMedia(
            { toastId: 'toast_v' },
            {
                fetchCard: async () => ({
                    kind: 'video',
                    card: { agent: 'Game', computer: 'nostromo', caption: 'Flythrough', dur: 24 },
                    media: { id: HEX, mime: 'video/mp4' },
                }),
                fetchMedia: async () => new Blob(['mp4'], { type: 'video/mp4' }),
                openLightbox: (_blob, name, _focus, opts) => {
                    opened.push({ name, opts });
                    return true;
                },
            },
        );
        expect(okVideo).toBe(true);
        expect(opened[0]).toEqual({ name: 'VIDEO · Game · nostromo', opts: { kind: 'video', detail: 'Flythrough — 0:24' } });

        const okFinished = await openNotifyMedia(
            { toastId: 'toast_fin' },
            {
                fetchCard: async () => ({ kind: 'finished', body: 'done' }),
                fetchMedia: async () => {
                    throw new Error('must not fetch media for non-media card');
                },
                openLightbox: () => true,
            },
        );
        expect(okFinished).toBe(false);
    });

    test('wireNotifyMediaOpeners strips query params, keeps /session/<slug>, and opens session + media', async () => {
        window.history.replaceState(null, '', `/session/carnivore_game?notify_toast=t_9&notify_media=${HEX}&notify_session=ses_1`);
        const go = vi.fn(async () => true);
        const opener = vi.fn(async () => true);
        wireNotifyMediaOpeners(go, opener);
        expect(window.location.pathname).toBe('/session/carnivore_game');
        expect(window.location.search).toBe('');
        expect(go).toHaveBeenCalledWith({ kind: 'session', id: 'ses_1', tmuxName: '' });
        expect(opener).toHaveBeenCalledWith({ toastId: 't_9', mediaId: HEX });
    });

    test('streams video immediately via signed ticket URL + poster without downloading the whole blob (#3540)', async () => {
        const opened: unknown[] = [];
        const fetchMedia = vi.fn(async () => new Blob(['mp4'], { type: 'video/mp4' }));
        const ok = await openNotifyMedia(
            { toastId: 'toast_stream', mediaId: HEX },
            {
                fetchCard: async () => ({
                    kind: 'video',
                    card: { agent: 'Game', computer: 'nostromo', caption: 'Build 14', dur: 46 },
                    media: { id: HEX, mime: 'video/mp4' },
                }),
                fetchTicket: async (id) => {
                    expect(id).toBe(HEX);
                    return {
                        url: `/api/v1/notifications/media/stream/${HEX}.media.9999999999.sig`,
                        poster_url: `/api/v1/notifications/media/stream/${HEX}.poster.9999999999.psig`,
                        kind: 'video',
                        mime: 'video/mp4',
                    };
                },
                fetchMedia,
                openLightbox: (source, name, _focus, opts) => {
                    opened.push({ source, name, opts });
                    return true;
                },
            },
        );
        expect(ok).toBe(true);
        expect(fetchMedia).not.toHaveBeenCalled();
        expect(opened).toEqual([
            {
                source: `/api/v1/notifications/media/stream/${HEX}.media.9999999999.sig`,
                name: 'VIDEO · Game · nostromo',
                opts: {
                    kind: 'video',
                    detail: 'Build 14 — 0:46',
                    poster: `/api/v1/notifications/media/stream/${HEX}.poster.9999999999.psig`,
                },
            },
        ]);
    });

    test('desktop-click mediaOf validates toast_id and 32-hex media_id', () => {
        expect(mediaOf({ type: NOTIFY_CLICK_MESSAGE, toast_id: 't_1', media_id: HEX })).toEqual({ toastId: 't_1', mediaId: HEX });
        expect(mediaOf({ type: NOTIFY_CLICK_MESSAGE, toast_id: 't_1', media_id: '../evil' })).toEqual({ toastId: 't_1', mediaId: '' });
        expect(mediaOf({ type: 'other', toast_id: 't_1' })).toBeNull();
        expect(formatNotifyMediaMeta('image', null)).toEqual({ title: 'IMAGE', detail: undefined });
    });

    test('buildReviewMediaUrl prefers Phone Link remoteOrigin on localhost and wireNotifyMediaOpeners honors notify_fullscreen', () => {
        const url = buildReviewMediaUrl({
            remoteOrigin: 'https://agents.example.com',
            toastId: 't_9',
            mediaId: HEX,
            fullscreen: true,
        });
        expect(url).toBe(`https://agents.example.com/?notify_toast=t_9&notify_media=${HEX}&notify_fullscreen=1`);

        window.history.replaceState(null, '', `/?notify_toast=t_9&notify_media=${HEX}&notify_fullscreen=1`);
        const go = vi.fn(async () => true);
        const opener = vi.fn(async () => true);
        wireNotifyMediaOpeners(go, opener);
        expect(window.location.search).toBe('');
        expect(opener).toHaveBeenCalledWith({ toastId: 't_9', mediaId: HEX, fullscreen: true });
    });
});

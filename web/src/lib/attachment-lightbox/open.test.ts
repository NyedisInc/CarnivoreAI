/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync } from 'svelte';
import { closeAttachmentLightbox, openAttachmentLightbox, ATTACHMENT_LIGHTBOX_ID } from './open';
import { setLocale } from '../i18n/index.svelte';

setLocale('en');

afterEach(() => {
  closeAttachmentLightbox();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

test('opens full size from the blob, Esc closes it and focus returns to the thumbnail', () => {
  const create = vi.fn(() => 'blob:full-1');
  const revoke = vi.fn();
  Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
  const thumb = document.createElement('button');
  document.body.appendChild(thumb);

  const blob = new Blob(['x'], { type: 'image/png' });
  expect(openAttachmentLightbox(blob, 'shot.png', thumb)).toBe(true);
  flushSync();

  const img = document.querySelector<HTMLImageElement>(`#${ATTACHMENT_LIGHTBOX_ID} img`);
  expect(img?.getAttribute('src')).toBe('blob:full-1');
  expect(img?.getAttribute('alt')).toBe('shot.png');
  expect(create).toHaveBeenCalledWith(blob);

  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  flushSync();
  expect(document.querySelector(`#${ATTACHMENT_LIGHTBOX_ID} img`)).toBeNull();
  expect(revoke).toHaveBeenCalledWith('blob:full-1');
  expect(document.activeElement).toBe(thumb);
});

test('streams a video URL directly with poster and falls back to muted play when unmuted autoplay rejects (#3540)', async () => {
  const create = vi.fn(() => 'blob:unused');
  const revoke = vi.fn();
  Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });

  let calls = 0;
  const playSpy = vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function (this: HTMLMediaElement) {
    calls += 1;
    if (calls === 1) return Promise.reject(new DOMException('NotAllowedError'));
    return Promise.resolve();
  });

  const url = '/api/v1/notifications/media/stream/abc';
  const poster = '/api/v1/notifications/media/stream/poster';
  expect(openAttachmentLightbox(url, 'VIDEO · Game · nostromo', null, { kind: 'video', poster, detail: 'Build 14 — 0:46' })).toBe(true);
  flushSync();
  await Promise.resolve();
  await Promise.resolve();

  const video = document.querySelector<HTMLVideoElement>(`#${ATTACHMENT_LIGHTBOX_ID} video`);
  expect(video?.getAttribute('src')).toBe(url);
  expect(video?.getAttribute('poster')).toBe(poster);
  expect(video?.muted).toBe(true);
  expect(playSpy).toHaveBeenCalledTimes(2);
  expect(create).not.toHaveBeenCalled();

  closeAttachmentLightbox();
  expect(revoke).not.toHaveBeenCalled();
});

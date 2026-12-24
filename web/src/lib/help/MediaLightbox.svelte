
<script lang="ts">
  import { onMount } from 'svelte';
  import { t } from '../i18n/index.svelte';
  import { Button } from '../base';
  import { beginGesture } from '../../opscenter/engine/pointer';
  import {
    clampRect, defaultRect, isPhoneViewport, loadRect, saveRect, stepRect,
    type LightboxRect, type Viewport,
  } from './lightbox-geometry';

  interface Props {
    src: string;
    alt: string;
    caption?: string;
    kind?: 'image' | 'video';
    poster?: string;
    detail?: string;
    initialFullscreen?: boolean;
    shareUrl?: string;
    onClose: () => void;
  }

  const {
    src,
    alt,
    caption,
    kind = 'image',
    poster,
    detail,
    initialFullscreen = false,
    shareUrl,
    onClose,
  }: Props = $props();

  let closeButton: HTMLElement | null = $state(null);
  let videoEl: HTMLVideoElement | null = $state(null);
  let returnFocus: Element | null = null;
  let justGestured = false;
  let linkCopied = $state(false);
  let copyTimer: ReturnType<typeof setTimeout> | null = null;

  function viewport(): Viewport {
    return { w: window.innerWidth, h: window.innerHeight };
  }

  let phone = $state(isPhoneViewport(viewport()));
  // svelte-ignore state_referenced_locally
  let fullscreen = $state(Boolean(initialFullscreen) || isPhoneViewport(viewport()));
  let rect: LightboxRect = $state(
    isPhoneViewport(viewport())
      ? defaultRect(viewport())
      : clampRect(loadRect() ?? defaultRect(viewport()), viewport()),
  );

  onMount(() => {
    returnFocus = document.activeElement;
    closeButton?.focus();
    return () => {
      if (copyTimer) clearTimeout(copyTimer);
      if (returnFocus instanceof HTMLElement) returnFocus.focus();
    };
  });

  $effect(() => {
    if (kind !== 'video' || !videoEl || !src) return;
    const el = videoEl;
    if (typeof el.play !== 'function') return;
    const attempt = el.play();
    if (attempt && typeof attempt.catch === 'function') {
      void attempt.catch(() => {
        if (!el.isConnected) return;
        el.muted = true;
        void el.play?.()?.catch(() => {});
      });
    }
  });

  function commit(next: LightboxRect): void {
    rect = next;
    saveRect(next);
  }

  function toggleFullscreen(): void {
    if (phone) {
      if (kind === 'video') enterNativeVideoFullscreen();
      return;
    }
    fullscreen = !fullscreen;
  }

  function enterNativeVideoFullscreen(): void {
    const el = videoEl as (HTMLVideoElement & { webkitEnterFullscreen?: () => void }) | null;
    if (!el) return;
    if (typeof el.webkitEnterFullscreen === 'function') {
      try {
        el.webkitEnterFullscreen();
        return;
      } catch {
      }
    }
    if (typeof el.requestFullscreen === 'function') {
      void el.requestFullscreen().catch(() => {});
    }
  }

  async function writeClipboardText(text: string): Promise<boolean> {
    const g = globalThis as {
      CopyCompat?: { copyText(value: string): Promise<{ ok: boolean }> };
      navigator?: { clipboard?: { writeText(value: string): Promise<void> } };
    };
    if (g.CopyCompat) return g.CopyCompat.copyText(text).then((r) => r.ok, () => false);
    const clip = g.navigator?.clipboard;
    if (clip && typeof clip.writeText === 'function') return clip.writeText(text).then(() => true, () => false);
    return false;
  }

  async function handleCopyLink(): Promise<void> {
    if (!shareUrl) return;
    const ok = await writeClipboardText(shareUrl);
    if (!ok) return;
    linkCopied = true;
    if (copyTimer) clearTimeout(copyTimer);
    copyTimer = setTimeout(() => {
      linkCopied = false;
      copyTimer = null;
    }, 2000);
  }

  function onKey(e: KeyboardEvent): void {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    onClose();
  }

  function onWindowKey(e: KeyboardEvent): void {
    if (fullscreen || e.altKey || e.ctrlKey || e.metaKey) return;
    const next = stepRect(rect, e.key, e.shiftKey, viewport());
    if (!next) return;
    e.preventDefault();
    e.stopPropagation();
    commit(next);
  }

  function gesture(handle: HTMLElement, e: PointerEvent, shape: (start: LightboxRect, dx: number, dy: number) => LightboxRect): void {
    const start = rect;
    justGestured = true;
    beginGesture(handle, e, {
      onMove: (dx, dy) => { rect = clampRect(shape(start, dx, dy), viewport()); },
      onEnd: () => {
        saveRect(rect);
        setTimeout(() => { justGestured = false; }, 0);
      },
    });
  }

  function onBarDown(e: PointerEvent): void {
    if (fullscreen || (e.target as HTMLElement).closest('button')) return;
    gesture(e.currentTarget as HTMLElement, e, (s, dx, dy) => ({ ...s, x: s.x + dx, y: s.y + dy }));
  }

  function onGripDown(e: PointerEvent): void {
    if (fullscreen) return;
    e.stopPropagation();
    gesture(e.currentTarget as HTMLElement, e, (s, dx, dy) => ({ ...s, w: s.w + dx, h: s.h + dy }));
  }

  function onBackdrop(e: MouseEvent): void {
    if (e.target === e.currentTarget && !justGestured) onClose();
  }

  function onResize(): void {
    const vp = viewport();
    phone = isPhoneViewport(vp);
    if (phone) {
      fullscreen = true;
    } else {
      rect = clampRect(rect, vp);
    }
  }
</script>

<svelte:window onkeydown={onKey} onresize={onResize} />


<!-- svelte-ignore a11y_click_events_have_key_events -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="sidebar-help__lightbox" onclick={onBackdrop}>
  <div
    class="sidebar-help__lightbox-body"
    class:sidebar-help__lightbox-body--full={fullscreen}
    data-fullscreen={fullscreen ? 'true' : undefined}
    role="dialog"
    aria-modal="true"
    aria-label={caption ?? alt}
    aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown Shift+ArrowLeft Shift+ArrowRight Shift+ArrowUp Shift+ArrowDown"
    tabindex="-1"
    style:left={fullscreen ? undefined : `${rect.x}px`}
    style:top={fullscreen ? undefined : `${rect.y}px`}
    style:width={fullscreen ? undefined : `${rect.w}px`}
    style:height={fullscreen ? undefined : `${rect.h}px`}
    onkeydown={onWindowKey}
  >
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="modal-titlerow sidebar-help__lightbox-bar" onpointerdown={onBarDown}>
      <p class="sidebar-help__lightbox-caption">{caption ?? ''}</p>
      <div class="sidebar-help__lightbox-actions">
        {#if shareUrl}
          <Button size="sm" data-help-lightbox-copy onclick={() => void handleCopyLink()}>
            {t(linkCopied ? 'sidebar_help.features.lightbox_copied' : 'sidebar_help.features.lightbox_copy_link')}
          </Button>
        {/if}
        {#if !phone}
          <Button size="sm" data-help-lightbox-fullscreen onclick={toggleFullscreen}>
            {t(fullscreen ? 'sidebar_help.features.lightbox_exit_fullscreen' : 'sidebar_help.features.lightbox_fullscreen')}
          </Button>
        {:else if kind === 'video'}
          <Button size="sm" data-help-lightbox-native-fs onclick={enterNativeVideoFullscreen}>
            {t('sidebar_help.features.lightbox_fullscreen')}
          </Button>
        {/if}
        <Button size="sm" bind:element={closeButton} data-help-lightbox-close onclick={onClose}>
          {t(phone ? 'sidebar_help.features.lightbox_back' : 'sidebar_help.features.lightbox_close')}
        </Button>
      </div>
    </div>
    <div class="sidebar-help__lightbox-stage">
      {#if kind === 'video'}
        <!-- svelte-ignore a11y_media_has_caption -->
        <video bind:this={videoEl} {src} {poster} aria-label={alt} class="sidebar-help__lightbox-img" controls autoplay playsinline preload="auto"></video>
      {:else}
        <img src={src} {alt} class="sidebar-help__lightbox-img" draggable="false" />
      {/if}
    </div>
    {#if detail}
      <div class="sidebar-help__lightbox-detail">{detail}</div>
    {/if}
    {#if !fullscreen}
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div
        class="sidebar-help__lightbox-grip"
        title={t('sidebar_help.features.lightbox_resize')}
        onpointerdown={onGripDown}
      ></div>
    {/if}
  </div>
</div>

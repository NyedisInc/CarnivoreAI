
<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import AnchoredPopup from '../dialog-frame/AnchoredPopup.svelte';
  import { isSheetWidth, placePanel, type FieldBox } from '../dropdown/placement';
  import { Button, IconButton } from '../base';
  import { t } from '../i18n/index.svelte';
  import type { StuckItem } from '../../opscenter/api/types';
  import { stuckApi, type StuckApi } from './stuck-api';
  import { followStuck } from './stuck-follow';
  import { COMMAND_KINDS, INITIAL_STATE, createStuckPopup, sinceText, type StuckPopupState } from './stuck-popup-model';

  interface Props {
    sessionId: string;
    box?: FieldBox | null;
    opener?: HTMLElement | null;
    api?: StuckApi;
    onClose: () => void;
  }

  const { sessionId, box = null, opener = null, api = stuckApi, onClose }: Props = $props();

  const POPUP_WIDTH = 360;

  let view = $state<StuckPopupState>(INITIAL_STATE);
  const popup = untrack(() => createStuckPopup(sessionId, api, (next) => (view = next)));
  const readOnly = popup.readOnly;
  let at = $state('');
  let frame = $state<HTMLElement | null>(null);

  function place(): void {
    if (typeof window === 'undefined') return;
    if (!box) {
      at = 'top:20vh;left:50%;transform:translateX(-50%);';
      return;
    }
    const wide = (boxWidth: number): number => Math.max(boxWidth, Math.min(POPUP_WIDTH, window.innerWidth - 16));
    at = placePanel(box, { width: window.innerWidth, height: window.innerHeight }, isSheetWidth(), wide).style;
  }

  function close(): void {
    const active = document.activeElement;
    const ours = !active || active === document.body || !!frame?.contains(active);
    onClose();
    if (ours && opener && document.contains(opener)) opener.focus();
  }

  let undoFocus: string | null = null;

  async function keepFocusInside(): Promise<void> {
    await tick();
    if (!frame) return;
    const row = [...frame.querySelectorAll('[data-stuck-marked]')].find((el) => el.getAttribute('data-stuck-marked') === undoFocus);
    const undo = row?.querySelector<HTMLElement>('[data-stuck-undo]') ?? null;
    if (undo) {
      undoFocus = null;
      undo.focus();
      return;
    }
    if (view.busy === null) undoFocus = null;
    if (!frame.contains(document.activeElement)) frame.querySelector<HTMLElement>('[data-stuck-popup-focus]')?.focus();
  }

  async function mark(item: StuckItem): Promise<void> {
    undoFocus = item.id ?? null;
    await popup.markExpected(item);
  }

  $effect(() => {
    void view;
    void keepFocusInside();
  });

  const detailLine = (item: StuckItem): string => [item.detail, sinceText(item.since, Date.now())].filter(Boolean).join(' - ');

  const hasCommand = $derived(view.items.some((item) => COMMAND_KINDS.has(item.kind)));

  onMount(() => {
    void popup.load();
    return followStuck(sessionId, () => void popup.refresh());
  });
</script>

<AnchoredPopup bind:element={frame} class="stuck-pop" data-stuck-popup="" label={t('session.stuck.popup.title')} placement="manual" style={at} onPlace={place}
  topLayer tabindex={-1} returnFocus={false} initialFocus="[data-stuck-popup-focus]" onClose={close}>
  <header class="modal-titlerow stuck-pop__head">
    <span class="stuck-pop__label">{t('session.stuck.popup.title')}</span>
    <IconButton label={t('session.stuck.popup.close')} icon="close" variant="close" data-stuck-popup-close onclick={close} />
  </header>
  <div class="stuck-pop__body" aria-live="polite">
    {#if view.error}<p class="stuck-pop__error" role="alert" data-stuck-popup-error>{view.error}</p>{/if}
    {#if view.loading}
      <p class="stuck-pop__note" data-stuck-popup-focus tabindex="-1">{t('session.stuck.popup.loading')}</p>
    {:else}
      {#if view.items.length === 0 && view.expected.length === 0}
        <p class="stuck-pop__note" data-stuck-popup-focus tabindex="-1">{t(view.measured ? 'session.stuck.popup.none' : 'session.stuck.popup.unreadable')}</p>
      {/if}
      {#each view.items as item, index (item.id ?? index)}
        <div class="stuck-pop__row" data-stuck-item={item.id}>
          <div class="stuck-pop__text">
            <span class="stuck-pop__kind">{t(`session.stuck.kind.${item.kind}`)}</span>
            <span class="stuck-pop__detail">{detailLine(item)}</span>
          </div>
          {#if !readOnly}
            <span class="stuck-pop__act"><Button variant="confirm" size="sm" data-stuck-expected data-stuck-popup-focus={index === 0 ? '' : undefined} disabled={view.busy !== null}
              onclick={() => mark(item)}>{t('session.stuck.popup.expected_button')}</Button></span>
          {/if}
        </div>
      {/each}
      {#if readOnly}<p class="stuck-pop__hint" data-stuck-popup-readonly data-stuck-popup-focus tabindex="-1">{t('session.stuck.popup.readonly')}</p>{/if}
      {#if view.items.length > 0 && !readOnly}<p class="stuck-pop__hint">{t(hasCommand ? 'session.stuck.popup.expected_hint_command' : 'session.stuck.popup.expected_hint')}</p>{/if}
      {#if view.expected.length > 0}
        <h3 class="stuck-pop__sub">{t('session.stuck.popup.expected_heading')}</h3>
        {#each view.expected as item, index (item.id ?? index)}
          <div class="stuck-pop__row" data-stuck-marked={item.id}>
            <div class="stuck-pop__text">
              <span class="stuck-pop__kind">{t(`session.stuck.kind.${item.kind}`)}</span>
              <span class="stuck-pop__detail">{detailLine(item)}</span>
            </div>
            {#if !readOnly}
              <span class="stuck-pop__act"><Button size="sm" data-stuck-undo data-stuck-popup-focus={view.items.length === 0 && index === 0 ? '' : undefined}
                disabled={view.busy !== null} onclick={() => popup.undo(item)}>{t('session.stuck.popup.undo')}</Button></span>
            {/if}
          </div>
        {/each}
      {/if}
    {/if}
  </div>
</AnchoredPopup>

<style>
  @layer components {
    :global(.stuck-pop) {
      position: fixed;
      inset: auto;
      margin: 0;
      z-index: var(--oc-z-shell-popover);
      display: flex;
      flex-direction: column;
      box-sizing: border-box;
      max-height: calc(100vh - var(--oc-space-4));
      width: min(360px, calc(100vw - var(--oc-space-4)));
      padding: 0;
      border-radius: var(--oc-radius-sm);
      overflow: auto;
      color: var(--oc-text-primary);
      font-family: var(--font-mono);
    }

    .stuck-pop__head { justify-content: space-between; gap: var(--oc-space-2); }

    .stuck-pop__label {
      color: var(--oc-orange);
      font-size: var(--oc-fs-label);
      letter-spacing: var(--oc-tracking-caps);
      text-transform: uppercase;
    }

    .stuck-pop__body { display: grid; gap: 0; padding: 0; }

    .stuck-pop__row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--oc-space-3);
      padding: var(--oc-space-2) var(--oc-space-3);
      box-shadow: inset 0 -1px 0 var(--oc-line-rule);
    }

    .stuck-pop__act { flex: none; }

    .stuck-pop__text { display: grid; gap: var(--oc-space-0-5); min-width: 0; }
    .stuck-pop__kind { font-size: var(--oc-fs-body); }
    .stuck-pop__detail {
      color: var(--oc-text-muted);
      font-size: var(--oc-fs-hint);
      overflow-wrap: anywhere;
    }

    .stuck-pop__note, .stuck-pop__hint, .stuck-pop__error {
      margin: 0;
      padding: var(--oc-space-2) var(--oc-space-3);
      font-size: var(--oc-fs-hint);
      line-height: var(--oc-lh-body);
    }
    .stuck-pop__note, .stuck-pop__hint { color: var(--oc-text-muted); }
    .stuck-pop__error { color: var(--oc-coral); }

    .stuck-pop__sub {
      margin: 0;
      padding: var(--oc-space-2) var(--oc-space-3) var(--oc-space-1);
      color: var(--oc-text-muted);
      font-size: var(--oc-fs-micro);
      font-weight: normal;
      letter-spacing: var(--oc-tracking-caps);
      text-transform: uppercase;
    }

    @media (max-width: 767px) {
      :global(.stuck-pop) { width: auto; }
    }
  }
</style>

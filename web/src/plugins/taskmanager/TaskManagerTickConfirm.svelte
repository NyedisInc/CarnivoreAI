<script lang="ts">
  /* Escape closes it */
  import { getContext, onDestroy, tick, untrack } from 'svelte';
  import { t } from '../sdk';
  import { askedTaskNow, closeTickConfirm, confirmTick, dropTickConfirmOf, tickConfirm, uncheckedCount } from './task-manager-tick-confirm.svelte';
  import { placeOf } from './tick-place';
  import { cardShown } from './card-shown';
  import { cardTaskEnded, holdAfter, NO_HOLD, type CardHold } from './tick-card-task';
  import { PEEK_CONTEXT, type PeekContext } from './peek/peek-context';
  import { rowTitle } from './huddle-density';
  import { focusStillHere } from './focus-scope';

  const place = placeOf();
  const peek = getContext<PeekContext | undefined>(PEEK_CONTEXT);
  const item = $derived(tickConfirm.open && tickConfirm.place === place ? tickConfirm.item : null);
  let card = $state<HTMLElement | null>(null);
  let opener: HTMLElement | null = null;
  let surfaceAtOpen: Element | null = null;
  onDestroy(() => dropTickConfirmOf(place));
  const stem = $derived(tickConfirm.mode === 'delete' ? 'cplug.taskmanager.delete_confirm' : tickConfirm.mode === 'checks' ? 'cplug.taskmanager.checks_confirm' : tickConfirm.mode === 'questions' ? 'cplug.taskmanager.questions_confirm' : 'cplug.taskmanager.tick_confirm');
  let confirmBtn = $state<HTMLElement | null>(null);

  let hold: CardHold = NO_HOLD;
  let heldFor: number | null = null;
  $effect(() => {
    const asked = item;
    if (asked?.id !== heldFor) { hold = NO_HOLD; heldFor = asked?.id ?? null; }
    if (!asked) return;
    const now = askedTaskNow();
    hold = holdAfter(hold, now);
    if (cardTaskEnded(now, hold, tickConfirm.mode)) closeTickConfirm();
  });

  $effect(() => {
    if (!item || !card || typeof ResizeObserver === 'undefined') return undefined;
    const watch = new ResizeObserver(() => { if (!cardShown(card)) closeTickConfirm(); });
    watch.observe(card);
    return () => watch.disconnect();
  });

  $effect(() => {
    void tickConfirm.presses;
    if (item) void tick().then(() => confirmBtn?.focus());
  });

  $effect(() => {
    if (!item) return undefined;
    const active = document.activeElement;
    opener = active instanceof HTMLElement && !untrack(() => card)?.contains(active) ? active : null;
    void tick().then(() => { surfaceAtOpen = surface(); confirmBtn?.focus(); });
    window.addEventListener('keydown', onWindowKey, true);
    return () => {
      window.removeEventListener('keydown', onWindowKey, true);
      const back = opener;
      opener = null;
      const here = surfaceAtOpen;
      surfaceAtOpen = null;
      const wasHere = !!here && here.contains(document.activeElement);
      if (back?.isConnected) void tick().then(() => { if (wasHere || focusStillHere(document.activeElement)) back.focus(); });
    };
  });

  function surface(): Element | null {
    return card?.closest('[data-task-manager-peek], [data-task-manager-body]') ?? card?.parentElement ?? null;
  }

  function onWindowKey(event: KeyboardEvent): void {
    if (!cardShown(card)) {
      closeTickConfirm();
      return;
    }
    if (!focusStillHere(document.activeElement, surface())) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopImmediatePropagation();
      closeTickConfirm();
    } else if (event.key === 'Tab' && card) {
      const keys = [...card.querySelectorAll<HTMLElement>('button:not([disabled])')];
      const at = keys.indexOf(document.activeElement as HTMLElement);
      const next = keys[at === -1 ? 0 : (at + (event.shiftKey ? -1 : 1) + keys.length) % keys.length];
      event.preventDefault();
      event.stopImmediatePropagation();
      next?.focus();
    }
  }

  async function confirm(): Promise<void> {
    if (await confirmTick(item?.id)) peek?.reread();
  }

  function onKeydown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.isComposing && !(event.target instanceof HTMLButtonElement)) {
      event.preventDefault();
      void confirm();
    }
  }
</script>

{#if item}
  <div class="htc popup-focus" bind:this={card} role="dialog" tabindex="-1" aria-label={t(`${stem}.title`)} data-task-manager-tick-confirm={item.id} data-task-manager-confirm-mode={tickConfirm.mode} onkeydown={onKeydown}>
    <div class="htc-titlerow"><span class="htc-label">{t(`${stem}.title`)}</span></div>
    <div class="htc-body">
      <p class="htc-item">{rowTitle(item)}</p>
      <p class="htc-ask" data-task-manager-checks-ask={tickConfirm.mode === 'checks' ? '' : undefined} data-task-manager-questions-ask={tickConfirm.mode === 'questions' ? '' : undefined}>{t(`${stem}.ask`, { count: tickConfirm.mode === 'questions' ? tickConfirm.questions : uncheckedCount(item) })}</p>
    </div>
    <footer class="htc-foot">
      <button type="button" class="modal-btn modal-btn-secondary" data-task-manager-tick-cancel onclick={closeTickConfirm}>{t('cplug.taskmanager.row.note_cancel')}</button>
      <button type="button" class={tickConfirm.mode === 'delete' ? 'modal-btn modal-btn-danger' : 'modal-btn modal-btn-confirm'} bind:this={confirmBtn}
              data-task-manager-tick-confirm-yes onclick={() => void confirm()}>{t(`${stem}.submit`)}</button>
    </footer>
  </div>
{/if}

<style>
  @layer components {
    .htc {
      position: fixed;
      top: 50%;
      left: 50%;
      z-index: var(--oc-z-dialog);
      display: flex;
      flex-direction: column;
      width: min(22rem, calc(100vw - var(--oc-space-5)));
      max-height: calc(100vh - var(--oc-space-5));
      margin: 0;
      padding: 0;
      border-radius: var(--oc-radius-sm);
      overflow: auto;
      transform: translate(-50%, -50%);
    }

    .htc-titlerow {
      display: flex;
      align-items: center;
      min-height: var(--oc-space-5);
      padding: 0 var(--oc-space-3);
      background: var(--oc-ground-titlerow);
      box-shadow: inset 0 -1px 0 var(--oc-line-rule);
    }

    .htc-label {
      color: var(--oc-orange);
      font-size: var(--oc-fs-micro);
      letter-spacing: 0.1em;
      text-transform: uppercase;
    }

    .htc-body {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-2);
      padding: var(--oc-space-3);
    }

    .htc-item {
      margin: 0;
      overflow-wrap: anywhere;
    }

    .htc-ask {
      margin: 0;
      color: var(--oc-text-dim);
    }

    .htc-foot {
      display: flex;
      justify-content: flex-end;
      gap: var(--oc-space-2);
      padding: var(--oc-space-2) var(--oc-space-3);
      box-shadow: inset 0 1px 0 var(--oc-line-rule);
    }
  }
</style>

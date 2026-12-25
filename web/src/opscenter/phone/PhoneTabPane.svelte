<script lang="ts">
  /* the live client */
  import { untrack } from 'svelte';
  import { phoneTabSource } from '../layouts/phone.svelte';
  import { PRIMARY_SLOT } from '../engine/model';
  import { shownRows } from '../api/confirmed-rows.svelte';
  import { rowFor, sessionIdOf } from '../cells/terminal-viewer/meta';
  import { startLiveTerminal } from '../cells/terminal-live/client';
  import { bindTerminalTheme } from '../cells/terminal-live/theme';
  import { followTab, rejoinTab } from '../cells/terminal-group/tab-vote';
  import { inputFocus } from '../lib/input-focus.svelte';
  import { registerTerminalActions } from '../cells/terminal-live/actions';
  import { overlayClient } from './overlay-client.svelte';
  import { useBoundSession } from './bound-session.svelte';
  import { activeFace, faceChosen, setPhoneFace } from './session-face.svelte';
  import { withdrawPagePane, type PaneWithdrawal } from '../lib/face-vote';
  import { keysState, setKeyBarFace } from './face-keys';
  import { watchKeyboardOverlap } from './keyboard-overlap';
  import { inertTerminal } from './face-input';
  import { routeFaceKeys, routeFaceText } from './face-keys-send';
  import { TERMINAL_FACE } from '../../lib/session-faces/registry.svelte';

  const active = $derived(phoneTabSource.active());
  const sessionId = $derived(active === PRIMARY_SLOT ? '' : sessionIdOf(active, shownRows()));
  const listed = $derived(!!sessionId && rowFor(shownRows(), sessionId) !== null);
  const bound = useBoundSession();
  const shownId = $derived(active === PRIMARY_SLOT ? bound.id : sessionId);
  const shownRow = $derived(rowFor(shownRows(), shownId));
  const face = $derived(shownId ? activeFace(shownRow) : null);

  let host = $state<HTMLElement | null>(null);
  let faceHost = $state<HTMLElement | null>(null);

  const covering = $derived(face !== null || (active === PRIMARY_SLOT && shownRow === null && faceChosen()));
  const pageClient = (): unknown => (globalThis as { TerminalController?: unknown }).TerminalController;
  let withdrawal: PaneWithdrawal | null = null;
  let leaving = false;
  $effect(() => () => { leaving = true; });
  $effect(() => {
    if (!covering) return;
    const cover = untrack(() => withdrawPagePane(pageClient(), shownId));
    withdrawal = cover;
    return () => {
      withdrawal = null;
      if (leaving) cover.abandon();
      else cover.restore();
    };
  });
  $effect(() => {
    const id = shownId;
    if (covering && id) untrack(() => withdrawal?.follow(id));
  });
  $effect(() => {
    if (!covering && active === PRIMARY_SLOT) untrack(() => rejoinTab(pageClient()));
  });
  $effect(() => {
    if (!face || active !== PRIMARY_SLOT) return;
    const page = pageClient();
    const focus = (globalThis as { TerminalViewerFocus?: { setReading(c: unknown, on: boolean): void } }).TerminalViewerFocus;
    focus?.setReading(page, true);
    return () => focus?.setReading(page, false);
  });
  // a session switch
  $effect(() => (face ? inertTerminal() : undefined));
  const keys = $derived(keysState(shownRow, active === PRIMARY_SLOT));
  $effect(() => (face ? setKeyBarFace(keys) : undefined));
  $effect(() => (face && shownId ? routeFaceKeys(face, shownId) : undefined));
  $effect(() => (face && shownId ? routeFaceText(face, shownId) : undefined));
  $effect(() => {
    const box = faceHost?.offsetParent ?? faceHost?.parentElement;
    const bar = keys === 'on' ? (globalThis as { TerminalKeyBar?: { element(): HTMLElement | null } }).TerminalKeyBar?.element() ?? null : null;
    return faceHost && box instanceof HTMLElement ? watchKeyboardOverlap(faceHost, box, '--phone-face-kb', bar) : undefined;
  });

  $effect(() => {
    if (!host || !listed || face) return;
    const tab = active;
    const el = host;
    const id = sessionId;
    return untrack(() => {
      const row = rowFor(shownRows(), id);
      const page = (globalThis as { TerminalController?: unknown }).TerminalController;
      followTab(page, PRIMARY_SLOT, { active: false });
      const live = startLiveTerminal(el, tab, row);
      const release = live ? bindTerminalTheme(live.client, el, { pinnedTheme: row?.pinned_theme ?? null }) : () => {};
      const stopActions = live
        ? registerTerminalActions(tab, live.client as Parameters<typeof registerTerminalActions>[1], el, false, el.parentElement)
        : () => {};
      if (live) {
        overlayClient.slot = tab;
        overlayClient.client = live.client;
        inputFocus.claim(tab);
      }
      return () =>
        untrack(() => {
          stopActions();
          if (overlayClient.slot === tab) { overlayClient.slot = null; overlayClient.client = null; }
          release();
          live?.dispose();
          inputFocus.release(tab);
          rejoinTab(page);
        });
    });
  });
</script>

{#if face && shownId}
  <div
    class="tw:absolute tw:inset-x-0 tw:top-0 tw:bottom-[var(--phone-face-kb,0px)] tw:z-[5] tw:flex tw:min-h-0 tw:flex-col tw:bg-[var(--oc-ground-page)]"
    data-phone-face-pane={face.id}
    bind:this={faceHost}
  >
    <face.component sessionId={shownId} {keys} onTerminal={() => setPhoneFace(TERMINAL_FACE)} />
  </div>
{:else if sessionId}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div
    class="tw:absolute tw:inset-0 tw:z-[5] tw:flex tw:flex-col tw:min-h-0 tw:p-[15px] tw:bg-[var(--oc-ground-page)]"
    data-phone-tab-pane={active}
    data-theme-scope
    onpointerdown={() => inputFocus.claim(active)}
    bind:this={host}
  ></div>
{/if}

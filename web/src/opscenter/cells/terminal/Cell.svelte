<script lang="ts" module>
  import { defineWidget } from '../../widgets/shell/define-widget.svelte';

  export const TERMINAL_WIDGET = defineWidget({ id: 'core.terminal', scope: 'global', actions: [], state: {} });
</script>

<script lang="ts">
  import type { CellProps } from '../../lib/cell';
  import { statusHue, statusLabel, type SessionInfo, type StatusHue } from '../../api';
  import { shownRows } from '../../api/confirmed-rows.svelte';
  import { hostOffline, usageLimitLabel } from '../../../lib/led';
  import { atLeast } from '../../lib/states';
  import { primarySessionId } from '../../api/host';
  import { PRIMARY_BIND_EVENT } from '../../engine/primary-bind';
  import { rowFor } from '../terminal-viewer/meta';
  import TerminalHead from '../terminal-live/TerminalHead.svelte';
  import TerminalFoot from '../terminal-live/TerminalFoot.svelte';
  import { adoptPane } from './adopt';
  import { registerTerminalActions } from '../terminal-live/actions';
  import type { ControllerLike } from '../../../lib/terminal-search/search-host';
  import { bindTerminalTheme } from '../terminal-live/theme';
  import { followTab, rejoinTab } from '../terminal-group/tab-vote';
  import { useFrameHeader, useTabPane } from '../../shell/frame-header.svelte';
  import { layoutZoom } from '../../engine/layout-zoom.svelte';
  import { isPrimaryInstance } from './meta';
  import ViewerCell from '../terminal-viewer/Cell.svelte';
  import LiveCell from '../terminal-live/Cell.svelte';
  import SkillsDrawer from '../../../lib/session-skills/SkillsDrawer.svelte';
  import { drivesItsOwnSession } from '../terminal-live/meta';
  import { inputFocus } from '../../lib/input-focus.svelte';
  import { t } from '../../../lib/i18n/index.svelte';
  import State from '../../../lib/base/State.svelte';
  import { layoutMode } from '../../layouts/mode.svelte';
  import { usePaneFaceCover } from '../terminal-live/pane-face-cover.svelte';
  import { activePaneFace, arriveAtPane, PAGE_ARRIVAL_EVENT } from '../../../lib/session-faces/pane-face.svelte';
  import { arrivalReplaced, endArrivalHold, landArrivalHold } from '../../../lib/session-faces/arrival-hold';
  import { keyboardMayLand, watchOwnerElsewhere } from '../../../lib/session-faces/focus-claim';
  import PaneFaceLayer from '../terminal-live/PaneFaceLayer.svelte';

  import WidgetShell from '../../widgets/shell/WidgetShell.svelte';
  import { useWidget } from '../../widgets/shell/define-widget.svelte';

  let { width, height, meta, instance, page = 'home' }: CellProps = $props();

  const widget = useWidget(TERMINAL_WIDGET, () => ({ width, height, meta, instance }));

  // the page terminal
  $effect(() => {
    const slot = instance;
    return () => inputFocus.forget(slot);
  });

  let boundSession = $state(primarySessionId());

  $effect(() => {
    boundSession = primarySessionId();
    const onBind = (event: Event): void => {
      const id = (event as CustomEvent<{ sessionId?: string }>).detail?.sessionId;
      if (id) boundSession = id;
    };
    globalThis.addEventListener(PRIMARY_BIND_EVENT, onBind);
    return () => globalThis.removeEventListener(PRIMARY_BIND_EVENT, onBind);
  });
  const shownSession = $derived(
    layoutMode.holding && layoutMode.anchorSessionId ? layoutMode.anchorSessionId : boundSession,
  );
  const boundRow = $derived(rowFor(shownRows(), shownSession));
  const boundHue = $derived<StatusHue>(
    boundRow
      ? statusHue(boundRow.activity_status, boundRow.startup_gate, boundRow.unread, hostOffline(boundRow), usageLimitLabel(boundRow), boundRow.activity_hint)
      : 'grey',
  );
  const boundWord = $derived(
    boundRow ? statusLabel(boundRow.activity_status, boundRow.startup_gate, boundRow.unread, hostOffline(boundRow), boundRow.activity_hint, usageLimitLabel(boundRow)) : '',
  );
  const boundName = $derived((boundRow?.label ?? '').trim() || shownSession);

  const widthState = $derived(widget.widthState);
  const showsStatusWord = $derived(atLeast(meta.widthStates, widthState, 'wide'));

  let paneHost = $state<HTMLElement | null>(null);

  let hasPane = $state(false);

  const primary = $derived(isPrimaryInstance(instance));

  const heightState = $derived(widget.heightState);

  const strip = $derived(heightState === 'strip');

  $effect(() => {
    const host = paneHost;
    if (!host || !primary) return;
    const release = adoptPane(host);
    if (!release) return;
    hasPane = true;
    const named = nameTheSlot(instance);
    const controller = (globalThis as { TerminalController?: ControllerLike }).TerminalController;
    const container = host.querySelector<HTMLElement>('#terminal-container');
    const stopActions = controller && container
      ? registerTerminalActions(instance, controller, container, true) : () => {};
    return () => {
      hasPane = false;
      stopActions();
      if (named) nameTheSlot(null);
      inputFocus.release(instance);
      release();
    };
  });

  const tabPane = useTabPane();
  const frameHeader = useFrameHeader();
  const groupSlot = $derived(frameHeader?.gridSlot ?? null);
  const pageClient = (): unknown => (hasPane ? (globalThis as { TerminalController?: unknown }).TerminalController : null);
  const cover = usePaneFaceCover({
    row: () => boundRow, sessionId: () => shownSession, slot: () => instance, client: pageClient, body: () => paneHost,
    drawn: () => hasPane && !strip, tabActive: () => (tabPane ? tabPane.active : true),
    zoomCovered: () => layoutZoom.isCovered(groupSlot) || layoutMode.holding,
  });
  // the new session
  let arrival = $state<string[] | null>(null);
  const namedRow = (names: string[]): SessionInfo | null =>
    shownRows()?.find((row) => names.includes(row.session?.id) || names.includes(row.tmux_session ?? '')) ?? null;
  const focusPaneTerminal = (): void => paneHost?.querySelector<HTMLElement>('.xterm-helper-textarea')?.focus();
  const paneHasKeyboard = (): boolean => paneHost?.querySelector('.xterm-helper-textarea') === document.activeElement;
  const arrivalFace = (): Element => paneHost?.parentElement ?? document.createElement('div');
  $effect(() => {
    if (!hasPane) return;
    let stop: (() => void) | undefined;
    const forget = (): void => { arrival = null; stop?.(); stop = undefined; };
    const cancel = (): void => { forget(); endArrivalHold(); };
    const announced = (event: Event): void => {
      const detail = (event as CustomEvent<{ names?: unknown[]; answered?: boolean }>).detail ?? {};
      detail.answered = true;
      const names = (detail.names ?? []).filter((name): name is string => typeof name === 'string' && name !== '');
      if (arrivalReplaced(names)) return;
      forget();
      const row = namedRow(names);
      if (row !== null && activePaneFace(row) === null && !cover.covers) {
        if (!keyboardMayLand(arrivalFace())) { endArrivalHold(); return; }
        focusPaneTerminal();
        if (paneHasKeyboard()) { landArrivalHold(names, pageClient()); return; }
      }
      arrival = names;
      if (paneHost?.parentElement) stop = watchOwnerElsewhere(paneHost.parentElement, cancel, false);
    };
    globalThis.addEventListener(PAGE_ARRIVAL_EVENT, announced);
    return () => {
      globalThis.removeEventListener(PAGE_ARRIVAL_EVENT, announced);
      forget();
    };
  });
  $effect(() => {
    if (arrival === null) return;
    const names = new Set([boundSession, boundRow?.session.id, boundRow?.tmux_session]);
    if (arrival.length > 0 && !arrival.some((name) => names.has(name))) return;
    const shown = arrival;
    if (cover.covers) {
      if (!cover.visible) return;
      arrival = null;
      arriveAtPane(boundRow);
      landArrivalHold(shown, pageClient(), true);
    } else {
      arrival = null;
      if (!keyboardMayLand(arrivalFace())) { endArrivalHold(); return; }
      focusPaneTerminal();
      if (paneHasKeyboard()) landArrivalHold(shown, pageClient());
    }
  });
  $effect(() => {
    if (!hasPane) return;
    followTab(
      (globalThis as { TerminalController?: unknown }).TerminalController,
      instance,
      tabPane,
      layoutZoom.isCovered(groupSlot) || layoutMode.holding || cover.covers,
    );
  });
  $effect(() => {
    if (!hasPane) return;
    const controller = (globalThis as { TerminalController?: unknown }).TerminalController;
    return () => rejoinTab(controller);
  });

  const themePin = $derived(boundRow?.pinned_theme ?? null);

  $effect(() => {
    if (!hasPane || !paneHost) return;
    const client = (globalThis as { TerminalController?: unknown }).TerminalController;
    return bindTerminalTheme(client, paneHost, {
      pinnedTheme: themePin,
    });
  });

  function nameTheSlot(slot: string | null): boolean {
    const controller = (globalThis as { TerminalController?: unknown }).TerminalController as
      | { setInputOwner?: (slot: string | null) => void }
      | undefined;
    if (typeof controller?.setInputOwner !== 'function') return false;
    controller.setInputOwner(slot);
    return true;
  }

  function takeFocus(): void {
    if (!hasPane) return;
    inputFocus.claim(instance);
    const client = (globalThis as { TerminalController?: unknown }).TerminalController;
    if (client) {
      (globalThis as { TerminalViewerFocus?: { claim?(c: unknown): void } }).TerminalViewerFocus?.claim?.(client);
    }
  }

  $effect(() => {
    if (!primary || !hasPane || inputFocus.owner !== instance) return;
    const client = (globalThis as { TerminalController?: unknown }).TerminalController;
    if (client) {
      (globalThis as { TerminalViewerFocus?: { claim?(c: unknown): void } }).TerminalViewerFocus?.claim?.(client);
    }
  });

  function dropFocus(event: FocusEvent): void {
    const next = event.relatedTarget;
    const host = event.currentTarget;
    if (next instanceof Node && host instanceof Node && host.contains(next)) return;
    inputFocus.release(instance);
  }
</script>

<WidgetShell {widget} bare>
{#if primary}
  <div class="oc-tl" data-foot-area>
    
    <TerminalHead
      sessionId={shownSession}
      slot={instance}
      controller={hasPane ? (globalThis as { TerminalController?: unknown }).TerminalController : null}
      hue={boundHue}
      name={boundName}
      statusWord={boundWord}
      {showsStatusWord}
      {width}
      measured={boundRow !== null}
      agentFamily={boundRow?.agent_family ?? null}
      statusSource={boundRow?.status_source ?? null}
    />
    
    
    <div class="oc-tl-stage">
      <div
        class="cc-pane"
        bind:this={paneHost}
        hidden={strip}
        data-terminal-role="primary"
        data-input-owner={inputFocus.owner === instance ? 'true' : null}
        onfocuscapture={takeFocus}
        onfocusincapture={takeFocus}
        onpointerdowncapture={takeFocus}
        onfocusoutcapture={dropFocus}
      ></div>
      {#if strip}
        <State inline title={t('opscenter.cell.terminal.too_short')} />
      {/if}
      {#if !strip}<PaneFaceLayer {cover} sessionId={shownSession} />{/if}
      <SkillsDrawer sessionId={shownSession} slot={instance} {width} />
    </div>
    {#if shownSession}
      <TerminalFoot sessionId={shownSession} {width} />
    {/if}
  </div>
{:else if drivesItsOwnSession(page)}
  <LiveCell {width} {height} {meta} {instance} {page} />
{:else}
  <ViewerCell {width} {height} {meta} {instance} {page} />
{/if}
</WidgetShell>

<style>
  @layer components {
    .oc-tl {
      display: flex;
      flex-direction: column;
      min-height: 0;
      height: 100%;
      gap: 0;
    }

    .cc-pane {
      isolation: isolate;
      position: relative;
      display: flex;
      flex-direction: column;
      flex: 1;
      min-width: 0;
      min-height: 0;
    }

    .cc-pane[hidden] {
      display: none;
    }

  }
</style>

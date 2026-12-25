<script lang="ts">
  import type { Snippet } from 'svelte';
  import { auth } from '../../api/auth.svelte';
  import IconButton from '../../../lib/base/IconButton.svelte';
  import Icon from '../../ui/Icon.svelte';
  import { icons } from '../../ui/icons';
  import type { ValidSlotEntry } from '../../../lib/cplug-ui/slots';
  import { resolveActiveSlots, runSlotDescriptorAction } from '../../../lib/plugins/slot-actions';
  import { pluginsStore } from '../../../lib/plugins/store.svelte';
  import { sessions, asleep, sleepSession } from '../../api';
  import { shownRows } from '../../api/confirmed-rows.svelte';
  import { primarySessionId, openSettings } from '../../api/host';
  import { rowFor } from '../terminal-viewer/meta';
  import { armQuietLeave, releaseThisTab } from '../../../lib/drawer/row-menu-sleep';
  import { terminalAction, toolShowing } from './actions';
  import { splitToolbar, planFolds, menuItems, itemApplies, KEY_BAR_KEYS, STRIP_ITEMS, TOOLBAR_ITEMS, type ToolbarItem, type ToolbarSplit } from './toolbar';
  import { autoSleepActivity, isKeptAwake, setKeepAwake, SLEEPABLE_FAMILIES } from '../../../lib/auto-sleep/auto-sleep-store.svelte';
  import { sleepHoldParts, sleepVerdictLine } from '../../../lib/auto-sleep/sleep-hold';
  import { openSessionBookmarks } from '../../../lib/bookmarks/row-actions';
  import { inputFocus } from '../../lib/input-focus.svelte';
  import { shiftKey, watchShift } from '../../lib/shift-held.svelte';
  import { layoutZoom } from '../../engine/layout-zoom.svelte';
  import { t } from '../../../lib/i18n/index.svelte';
  import TerminalBackgroundButton from '../../../lib/terminal-background/TerminalBackgroundButton.svelte';
  import SizeMasterCrown from './SizeMasterCrown.svelte';
  import { setPendingTheme } from './pending-theme.svelte';
  import { closeRowMenu, openRowMenu, openTerminalFallbackMenu, refreshRowMenu, uuidOfTmuxName } from './row-menu';
  import { sizeMasterRefused, sizeMasterRole, toggleSizeMaster } from '../../api/size-master.svelte';
  import { useFrameHeader } from '../../shell/frame-header.svelte';
  import { declareWidgetActions } from '../../widgets/menu/declared-actions.svelte';
  import { tabMenuActions, widgetMenuActions, type TerminalMenuInput } from './terminal-menu-actions';
  import type { MenuHeaderAction, MenuNode } from '../../../lib/drawer-tabs/add-component-menu';
  import { canOpenInTerminal, openInTerminal } from '../../../lib/desktop-menu/open-in-terminal';
  import { canPopOutSession, popOutSession } from '../../../lib/desktop-menu/pop-out-session';
  import { activePaneFace, choosePaneFace, offeredPaneFace } from '../../../lib/session-faces/pane-face.svelte';
  import { TERMINAL_FACE } from '../../../lib/session-faces/registry.svelte';
  let { slot, sessionId, width = 0, utilities, groupSlot = null, sessionName = null, getPalette, inHeader = false, appRows = false, agentFamily = null }: {
    slot: string; sessionId: string; width?: number; utilities?: Snippet; groupSlot?: string | null;
    inHeader?: boolean;
    appRows?: boolean;
    agentFamily?: string | null;
    sessionName?: string | null;
    getPalette?: () => Record<string, string> | undefined;
  } = $props();
  let expanded = $state(false);
  let menuAnchor = $state<HTMLButtonElement | null>(null);
  const row = $derived(rowFor(shownRows(), sessionId));
  const effectiveFamily = $derived(agentFamily ?? row?.agent_family ?? null);

  let step = $state('');
  const ladder = $derived(splitToolbar(width, step));
  $effect(() => { step = ladder.state; });

  let tools = $state<HTMLDivElement | null>(null);
  let fit = $state<{ room: number; kebab: number } | null>(null);
  let widths = $state<Record<string, number>>({});

  function isActive(item: ToolbarItem): boolean {
    if (item.id === 'utilities') return isKeptAwake(sessionName) === true;
    if (item.id === 'size-master') return sizeMasterRole(sessionId) === 'master';
    return pressed(item);
  }

  const applies = (item: ToolbarItem): boolean => itemApplies(item.id, agentFamily) && !(appRows && KEY_BAR_KEYS.has(item.id)) && (item.id !== 'face' || faceOffered);

  const faceOffered = $derived(!appRows && offeredPaneFace(row) !== null && row?.session_row_id != null);
  const faceOn = $derived(activePaneFace(row) !== null);

  function toggleFace(): void {
    const face = offeredPaneFace(row);
    if (!face || row?.session_row_id == null) return;
    void choosePaneFace(row.session_row_id, faceOn ? TERMINAL_FACE : face.id);
  }

  function ignoreRepeat(event: KeyboardEvent): void {
    if (event.repeat && (event.key === 'Enter' || event.key === ' ')) event.preventDefault();
  }

  function onVisibleTerminal(act: () => void): void {
    const rowId = row?.session_row_id;
    if (!faceOn || rowId == null) { act(); return; }
    void choosePaneFace(rowId, TERMINAL_FACE).then(act);
  }

  const split = $derived.by((): ToolbarSplit => {
    if (!fit) return { ...ladder, bar: ladder.bar.filter(applies), overflow: ladder.overflow.filter(applies) };
    const folded = new Set(planFolds(fit.room, fit.kebab,
      STRIP_ITEMS.filter(applies).map((item) => ({ id: item.id, width: widths[item.id] ?? 28, active: isActive(item) }))));
    return {
      state: ladder.state,
      bar: STRIP_ITEMS.filter((item) => applies(item) && !folded.has(item.id)),
      overflow: menuItems(folded).filter(applies),
    };
  });

  $effect(() => {
    if (auth.state === 'signed-out') return;
    return pluginsStore.acquire({ includeSlots: true });
  });

  const pluginToolbarEntries = $derived.by(() => {
    void pluginsStore.rows;
    void pluginsStore.slots;
    return resolveActiveSlots('terminal.toolbar').filter(
      (entry): entry is Extract<ValidSlotEntry, { kind: 'descriptor' }> => entry.kind === 'descriptor' && entry.action !== null,
    );
  });

  const pluginStripItems = $derived(
    width >= 420
      ? pluginToolbarEntries.filter((entry) => entry.entry.item.position !== 'menu')
      : [],
  );

  const pluginMenuItems = $derived(
    width >= 420
      ? pluginToolbarEntries.filter((entry) => entry.entry.item.position === 'menu')
      : pluginToolbarEntries,
  );

  const kebabHolds = $derived(TOOLBAR_ITEMS.some(applies) || !!row?.tmux_session || appRows || pluginMenuItems.length > 0);

  function logout(): void {
    void (globalThis as { App?: { logout?: () => Promise<void> } }).App?.logout?.();
  }

  function settings(): void {
    openSettings();
  }

  function naturalTab(tab: HTMLElement): number {
    const name = tab.querySelector<HTMLElement>('.oc-tab-name');
    const full = tab.offsetWidth + (name ? name.scrollWidth - name.clientWidth : 0);
    return Math.min(240, Math.max(96, full));
  }

  function itemWidths(bar: HTMLElement): Record<string, number> {
    const next: Record<string, number> = { ...widths };
    for (const el of bar.querySelectorAll<HTMLElement>(':scope > [data-tool]')) {
      const id = el.dataset.tool === 'leave-fullscreen' ? 'search' : el.dataset.tool;
      if (!id || id === 'overflow') continue;
      const extra = el.dataset.tool === 'leave-fullscreen' ? (next[id] ?? 0) : 0;
      next[id] = el.offsetWidth + 2 + extra;
    }
    for (const item of TOOLBAR_ITEMS) if (!bar.querySelector(`:scope > [data-tool="${item.id}"]`)) next[item.id] ??= 28;
    return next;
  }

  function keep(next: Record<string, number>, room: number, kebab: number): void {
    if (Object.keys(next).some((k) => next[k] !== widths[k])) widths = next;
    if (!fit || fit.room !== room || fit.kebab !== kebab) fit = { room, kebab };
  }

  function measureHead(): void {
    const head = tools?.closest<HTMLElement>('[data-widget-head]');
    const spacer = head?.querySelector<HTMLElement>(':scope > .oc-frame-spacer');
    if (!tools || !head || !spacer || !head.clientWidth) return;
    keep(itemWidths(tools), tools.offsetWidth + spacer.offsetWidth, menuAnchor ? menuAnchor.offsetWidth + 2 : 0);
  }

  function measure(): void {
    if (inHeader) { measureHead(); return; }
    const strip = tools?.closest<HTMLElement>('.oc-frame-strip');
    const row = strip?.querySelector<HTMLElement>('.oc-tabrow');
    if (!tools || !strip || !row || !strip.clientWidth) return;
    const next = itemWidths(tools);
    const tabs = [...row.querySelectorAll<HTMLElement>('.oc-tabwrap')];
    const plus = row.querySelector<HTMLElement>('.oc-tab-new');
    const natural = tabs.reduce((sum, tab) => sum + naturalTab(tab), 0) + Math.max(0, tabs.length - 1)
      + (plus ? plus.offsetWidth + 6 : 0);
    const room = tools.offsetWidth + (row.offsetWidth - natural);
    keep(next, room, menuAnchor ? menuAnchor.offsetWidth + 2 : 0);
  }

  $effect(() => {
    const strip = tools?.closest<HTMLElement>(inHeader ? '[data-widget-head]' : '.oc-frame-strip');
    if (!strip || typeof ResizeObserver === 'undefined') return;
    let queued = false;
    const again = (): void => {
      if (queued) return;
      queued = true;
      queueMicrotask(() => { queued = false; measure(); });
    };
    const resize = new ResizeObserver(again);
    resize.observe(strip);
    const mutate = new MutationObserver(again);
    const tabs = strip.querySelector(inHeader ? '.oc-frame-name' : '.oc-tabs');
    if (tabs) mutate.observe(tabs, { childList: true, subtree: true, characterData: true });
    again();
    return () => { resize.disconnect(); mutate.disconnect(); };
  });

  let background: TerminalBackgroundButton | undefined = $state();

  let themeOpen = $state(false);

  function pressed(item: ToolbarItem): boolean {
    if (item.id === 'theme') return themeOpen;
    if (item.id === 'face') return faceOn;
    return item.action ? toolShowing(slot, item.action) : false;
  }

  let downShowing: boolean | undefined;

  function sleepUuid(): string | null {
    return uuidOfTmuxName(row?.tmux_session);
  }

  function ready(item: ToolbarItem): boolean {
    if (item.id === 'theme') return !!row?.tmux_session;
    if (item.id === 'sleep') return !!sleepUuid();
    if (item.id === 'face') return faceOffered;
    return !!sessionId;
  }

  function labelFor(item: ToolbarItem, armed: boolean): string {
    if (armed) return t('opscenter.tabs.zoom_hint');
    return item.label ? t(item.label) : '';
  }

  function run(item: ToolbarItem, anchor: HTMLElement): void {
    const showing = downShowing;
    downShowing = undefined;
    inputFocus.select(slot);
    if (item.id === 'theme') { chooseTheme(anchor); return; }
    if (item.id === 'background') { background?.toggleAt(anchor); return; }
    if (item.id === 'sleep') { void sleepThis(); return; }
    if (item.id === 'face') { toggleFace(); return; }
    if (item.action) runTool(item.action, anchor, showing);
  }

  $effect(() => watchShift());

  function zoomArmed(item: ToolbarItem): boolean {
    return item.id === 'search' && shiftKey.held && groupSlot !== null && layoutZoom.canZoom;
  }

  function runOrZoom(item: ToolbarItem, anchor: HTMLElement, event: MouseEvent): void {
    if (item.id === 'search' && groupSlot !== null && (event.shiftKey || shiftKey.held) && layoutZoom.canZoom) {
      layoutZoom.toggle(groupSlot);
      return;
    }
    run(item, anchor);
  }

  function keepAwakeLabel(kept: boolean | null): string {
    if (kept === null) return t('auto_sleep.keep_awake.unknown');
    if (kept === true) return t('auto_sleep.keep_awake.on', { name: sessionName ?? '' });
    const verdict = sessionName ? sleepVerdictLine(row, Date.now()) : null;
    if (verdict) return t('auto_sleep.keep_awake.off_verdict', { line: verdict });
    const held = sessionName ? sleepHoldParts(row, Date.now()) : null;
    if (held) return t('auto_sleep.keep_awake.off_held', { reason: held });
    return t('auto_sleep.keep_awake.off', { name: sessionName ?? '' });
  }

  function buildHeaderActions(): MenuHeaderAction[] {
    const out: MenuHeaderAction[] = [];
    for (const item of TOOLBAR_ITEMS.filter(applies)) {
      if (item.id === 'background') {
        out.push({
          id: 'background',
          icon: 'image',
          label: t('terminal.background.open'),
          run: () => { if (menuAnchor) { inputFocus.select(slot); background?.toggleAt(menuAnchor); } },
        });
        continue;
      }
      if (item.id === 'utilities') {
        if (effectiveFamily === 'claude') {
          const hasRowId = typeof row?.session_row_id === 'number';
          out.push({
            id: 'bookmarks',
            icon: 'bookmark',
            label: hasRowId ? t('bookmarks.open') : t('bookmarks.not_loaded'),
            disabled: !hasRowId || !sessionName,
            run: () => { if (sessionName) { inputFocus.select(slot); void openSessionBookmarks(sessionName); } },
          });
        }
        if (!appRows && effectiveFamily && SLEEPABLE_FAMILIES.includes(effectiveFamily)) {
          const kept = isKeptAwake(sessionName);
          const known = kept !== null;
          const on = kept === true;
          out.push({
            id: 'keep-awake',
            icon: 'coffee',
            label: keepAwakeLabel(kept),
            pressed: known ? on : undefined,
            disabled: !known || autoSleepActivity.busy !== null,
            tone: on ? 'violet' : undefined,
            keepOpen: true,
            run: () => {
              if (!sessionName) return;
              inputFocus.select(slot);
              void setKeepAwake(sessionName, !on).then(() => refreshRowMenu());
            },
          });
        }
        continue;
      }
      if (item.id === 'size-master') {
        const role = sizeMasterRole(sessionId);
        const refused = role !== 'master' && sizeMasterRefused(sessionId);
        out.push({
          id: 'size-master',
          icon: 'crown',
          label: t(refused ? 'terminal.size_master.covered' : `terminal.size_master.${role}`),
          pressed: role === 'master',
          disabled: !sessionId || refused,
          tone: role === 'master' ? 'gold' : role === 'watcher' ? 'gold-dim' : undefined,
          keepOpen: true,
          run: () => { inputFocus.select(slot); void toggleSizeMaster(sessionId); },
        });
        continue;
      }
      const armed = zoomArmed(item);
      out.push({
        id: item.id,
        icon: armed ? 'expand' : (item.icon ?? ''),
        label: labelFor(item, armed),
        pressed: item.id === 'sleep' ? undefined : pressed(item),
        disabled: !ready(item),
        tone: armed ? 'cyan' : undefined,
        onPointerDown: () => { downShowing = pressed(item); },
        run: (event) => { if (menuAnchor) runOrZoom(item, menuAnchor, event); },
      });
      if (item.id === 'search' && groupSlot !== null && layoutZoom.isZoomed(groupSlot)) {
        out.push({
          id: 'leave-fullscreen',
          icon: 'shrink',
          label: t('opscenter.tabs.leave_fullscreen'),
          run: () => layoutZoom.restore(),
        });
      }
    }
    return out;
  }

  function buildExtraNodes(hasSessionRows: boolean): MenuNode[] {
    const nodes: MenuNode[] = [];
    pluginMenuItems.forEach((pItem, idx) => {
      nodes.push({
        id: `cplug:${pItem.entry.plugin_id}:${pItem.id}`,
        label: pItem.label,
        icon: pItem.icon && pItem.icon in icons ? pItem.icon : 'cube',
        keyless: true,
        sep: idx === 0 && hasSessionRows,
        ...(pItem.disabled ? { blocked: pItem.tooltip ?? t('opscenter.tabs.not_ready') } : {}),
        ...(pItem.tooltip && !pItem.disabled ? { title: pItem.tooltip } : {}),
        run: () => { closeRowMenu(); runPluginToolbarItem(pItem); },
      });
    });
    if (appRows) {
      nodes.push(
        {
          id: 'app-settings',
          label: t('header.menu.settings'),
          icon: 'settings',
          sep: hasSessionRows || nodes.length > 0,
          run: () => { closeRowMenu(); settings(); },
        },
        {
          id: 'app-logout',
          label: t('header.menu.logout'),
          icon: 'log-out',
          run: () => { closeRowMenu(); logout(); },
        },
      );
    }
    return nodes;
  }

  function showOptions(): void {
    if (!menuAnchor) return;
    if (expanded) {
      closeRowMenu();
      return;
    }
    const onClose = (): void => { expanded = false; };
    const hasRow = !!row?.tmux_session;
    const extraNodes = buildExtraNodes(hasRow);
    const opened = hasRow
      ? openRowMenu(row!, sleepUuid(), menuAnchor, {
          alignEnd: true,
          headerActions: buildHeaderActions,
          extraNodes,
          onClose,
        })
      : openTerminalFallbackMenu(t('terminal.options.label'), menuAnchor, {
          alignEnd: true,
          headerActions: buildHeaderActions,
          extraNodes,
          onClose,
        });
    if (opened) expanded = true;
  }

  function chooseTheme(anchor: HTMLElement | null = menuAnchor): void {
    const picker = (globalThis as { SessionThemeMenu?: {
      open(anchor: HTMLElement, context: Record<string, unknown>): void;
      close?(): void;
    } }).SessionThemeMenu;
    if (themeOpen) {
      picker?.close?.();
      themeOpen = false;
      return;
    }
    if (!anchor || !row?.tmux_session || !picker) return;
    picker.open(anchor, { sessionName: row.tmux_session, hostKey: row.host_key,
      pinnedTheme: row.pinned_theme,
      agentType: row.agent_type, onSelected: () => { void sessions.refresh(true); },
      onPending: (id: string | null) => setPendingTheme(row!.tmux_session!, id),
      onClose: () => { themeOpen = false; } });
    themeOpen = true;
  }
  function runTool(action: TerminalActionId, anchor: HTMLElement, showing?: boolean): void {
    if (action === 'search') onVisibleTerminal(() => terminalAction(slot, action, anchor, showing));
    else terminalAction(slot, action, anchor, showing);
  }
  function runPluginToolbarItem(
    entry: Extract<ValidSlotEntry, { kind: 'descriptor' }>,
  ): void {
    inputFocus.select(slot);
    if (!entry.action || entry.disabled) return;
    const sessionRef = uuidOfTmuxName(row?.tmux_session) || sessionId || row?.tmux_session || null;
    void runSlotDescriptorAction(entry.entry.plugin_id, entry.action, {
      sessionRef,
      confirm: entry.confirm,
      title: entry.label,
      tone: entry.tone,
    }).catch((err: unknown) => {
      console.error('[TerminalActions] plugin toolbar action failed:', entry.entry.plugin_id, entry.id, err);
    });
  }
  type TerminalActionId = Parameters<typeof terminalAction>[1];

  /* too rather than */
  const PRIMARY_SESSION_GONE_EVENT = 'cloude:primary-session-gone';

  async function sleepThis(): Promise<void> {
    const uuid = sleepUuid();
    if (!uuid) return;
    const leaving = { name: row?.tmux_session ?? '' };
    const leave = armQuietLeave(leaving);
    try {
      const res = await sleepSession(uuid);
      if (res?.status !== 'asleep') { leave.disarm(); return; }
      const released = releaseThisTab(leaving, leave.next);
      await Promise.all([sessions.refresh(true), asleep.refresh()]);
      if (!released && sessionId === primarySessionId()) {
        globalThis.dispatchEvent(new CustomEvent(PRIMARY_SESSION_GONE_EVENT, { detail: { sessionId } }));
      }
    } catch (err) {
      leave.disarm();
      console.error('[TerminalActions] sleep failed:', err);
    }
  }

  const frameHeader = useFrameHeader();
  $effect(() => {
    if (!frameHeader) return;
    const anchor = (): HTMLElement | null => menuAnchor;
    const zoomable = groupSlot !== null && layoutZoom.canZoom;
    const input: TerminalMenuInput = {
      runItem: (id) => {
        const item = TOOLBAR_ITEMS.find((one) => one.id === id);
        const at = anchor();
        if (item && at) run(item, at);
      },
      ready: (id) => {
        const item = TOOLBAR_ITEMS.find((one) => one.id === id);
        return item ? ready(item) : false;
      },
      zoom: zoomable ? { label: t(layoutZoom.isZoomed(groupSlot!) ? 'opscenter.tabs.leave_fullscreen' : 'opscenter.tabs.zoom'), run: () => (layoutZoom.isZoomed(groupSlot!) ? layoutZoom.restore() : layoutZoom.toggle(groupSlot!)) } : null,
      sizeMaster: sessionId ? {
        on: sizeMasterRole(sessionId) === 'master', run: () => void toggleSizeMaster(sessionId),
        blocked: sizeMasterRole(sessionId) !== 'master' && sizeMasterRefused(sessionId) ? t('terminal.size_master.covered') : undefined,
      } : null,
      face: faceOffered ? { on: faceOn, run: toggleFace } : null,
      sleepLabel: labelFor(TOOLBAR_ITEMS.find((one) => one.id === 'sleep')!, false),
      notReady: t('opscenter.tabs.not_ready'),
      applies: (id) => itemApplies(id, agentFamily),
      popOut: canPopOutSession(row?.session_row_id) ? { label: t('terminal.menu.pop_out'), run: () => void popOutSession(row!.session_row_id!, slot) } : null,
    };
    if (!inHeader) return declareWidgetActions(frameHeader.hostId, 'terminal', tabMenuActions(input));
    return declareWidgetActions(frameHeader.hostId, 'terminal', widgetMenuActions({
      ...input,
      openInTerminal: canOpenInTerminal(sessionId, row?.host_key, row?.tmux_session) ? () => void openInTerminal(sessionId) : null,
      words: { openInTerminal: t('desktop.menu.open_in_terminal') },
    }));
  });

</script>
<TerminalBackgroundButton bind:this={background} {sessionName} {getPalette} headless />
<div class="cell-tools" bind:this={tools} role="group" aria-label={t('terminal.tools.label')} data-toolbar-state={split.state}>
  {#each split.bar as item (item.id)}
    {#if item.id === 'utilities'}
      {#if utilities}<span class="bar-utilities" data-tool="utilities">{@render utilities()}</span>{/if}
    {:else if item.id === 'background'}
      
      <span class="bar-utilities" data-tool="background"><TerminalBackgroundButton {sessionName} {getPalette} /></span>
    {:else if item.id === 'size-master'}
      <SizeMasterCrown {sessionId} />
    {:else}
      {@const armed = zoomArmed(item)}
      <button type="button" data-tool={item.id} class:tool-zoom-armed={armed}
        title={labelFor(item, armed)}
        aria-label={labelFor(item, armed)}
        aria-pressed={pressed(item)} disabled={!ready(item)}
        onpointerdown={() => { downShowing = pressed(item); }} onkeydown={ignoreRepeat}
        onclick={(event) => runOrZoom(item, event.currentTarget, event)}
        >{#if armed}<Icon name="expand" size={15} />{:else}<Icon name={item.icon ?? ''} size={15} />{/if}</button>
      {#if item.id === 'search' && groupSlot !== null && layoutZoom.isZoomed(groupSlot)}
        <button type="button" data-tool="leave-fullscreen"
          title={t('opscenter.tabs.leave_fullscreen')} aria-label={t('opscenter.tabs.leave_fullscreen')}
          onclick={() => layoutZoom.restore()}>
          <Icon name="shrink" size={15} />
        </button>
      {/if}
    {/if}
  {/each}
  {#each pluginStripItems as pItem (`${pItem.entry.plugin_id}:${pItem.id}`)}
    <IconButton
      icon={pItem.icon && pItem.icon in icons ? pItem.icon : 'cube'}
      iconSize={15}
      variant="quiet"
      label={pItem.label}
      tooltip={pItem.tooltip ?? pItem.label}
      disabled={pItem.disabled}
      data-cplug-tool={`${pItem.entry.plugin_id}:${pItem.id}`}
      onmousedown={(e: MouseEvent) => e.preventDefault()}
      onclick={() => runPluginToolbarItem(pItem)}
    />
  {/each}
  
  {#if kebabHolds}
  <button type="button" bind:this={menuAnchor} aria-label={t('terminal.options.label')}
    aria-haspopup="menu" aria-expanded={expanded} data-tool="overflow" data-motion-grab onclick={showOptions}><svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="12" cy="19" r="1.5"/></svg></button>
  {/if}
</div>
<style>
  @layer components {
    .cell-tools { display:flex; align-items:center; gap:2px; }

    .cell-tools button, .cell-tools :global(.tbg-open) { display:flex; align-items:center; justify-content:center; width:26px; height:var(--cell-tool-h, 26px); margin:0; padding:0; border:1px solid transparent; border-radius:var(--oc-radius-tight); background:transparent; color:var(--oc-text-dim); cursor:pointer; }

    .bar-utilities { display:flex; align-items:center; align-self:stretch; gap:2px; }

    .bar-utilities :global([data-bookmarks-open]) { height:var(--cell-tool-h, var(--oc-ibtn-size, 20px)); }

    :global(.oc-frame-strip) .cell-tools { align-self:stretch; box-sizing:border-box; border-top:0; border-bottom:calc(var(--oc-border) + 5px) solid transparent; --cell-tool-h:100%; }

    button:hover, button:focus-visible, .cell-tools :global(.tbg-open:hover), .cell-tools :global(.tbg-open:focus-visible) { border-color:var(--oc-orange); background:var(--oc-ground-hover); transform:none; }

    .cell-tools :global(.tbg-open:focus-visible) { box-shadow:none; }

    button:disabled { opacity:.4; cursor:default; }

    .cell-tools button[aria-pressed='true'], .cell-tools :global(.tbg-open[aria-expanded='true']) { color:var(--oc-orange); }

    .cell-tools button.tool-zoom-armed,
    .cell-tools button.tool-zoom-armed:hover { color:var(--oc-cyan); }

    @media (pointer: coarse) {
      .cell-tools button, .cell-tools :global(.tbg-open) { width:44px; height:44px; }
    }
  }
</style>

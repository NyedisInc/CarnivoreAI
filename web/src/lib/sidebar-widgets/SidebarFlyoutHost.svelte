<script lang="ts">
  /* Escape closes it */
  import type { Component } from 'svelte';
  import IconButton from '../base/IconButton.svelte';
  import CornerMenu from '../../opscenter/shell/CornerMenu.svelte';
  import CascadeMenu from '../drawer-tabs/CascadeMenu.svelte';
  import type { MenuNode } from '../drawer-tabs/add-component-menu';
  import type { MenuSlot } from '../../opscenter/shell/widget-head';
  import { declaredActionsFor } from '../../opscenter/widgets/menu/declared-actions.svelte';
  import { declaredGroups } from '../widget-menu/declared-nodes';
  import { railNodesFor } from './rail-menu.svelte';
  import { t } from '../i18n/index.svelte';
  import './flyout-title.css';
  import { motionReduced } from '../motion/motion';
  import { tabRegistry } from '../dynamic-tabs/registry';
  import { popoutTab } from '../dynamic-tabs/popout-tabs';
  import { openTabPopout } from '../dynamic-tabs/tab-popout';
  import {
    activeFlyout,
    closeFlyout,
    closeFlyoutIfGone,
    flyoutWidget,
    handleFlyoutEscape,
    handleOutsidePress,
  } from './flyout.svelte';
  import ZonePane from '../zone-shell/ZonePane.svelte';
  import { leftRailZone, setDrawnFlyout } from '../zone-shell/left-rail-zone.svelte';
  import type { TabRef } from '../zone-shell/zone-types';
  import { RAIL_CONTAINER_ID } from './rail-dom';
  import { listenExpandedMenuHotkeys } from '../drawer-tabs/menu-hotkeys';
  import { phoneFlag } from '../drawer/phone-flag.svelte';
  import { hideMainView, showMainView } from './main-view';
  import { registerMainAreaLayer } from './main-area-layers';
  import { MENU_FLYOUT } from './widget-ids';
  import { isMountedPart, isTabBodyPart, type SidebarWidget } from './types';

  const OPEN_MS = 180;
  const CLOSE_MS = 140;

  const active = $derived(activeFlyout());
  let shown = $state<string | null>(null);
  let host = $state<HTMLElement | null>(null);

  $effect(() => {
    if (active !== null) {
      shown = active;
      return;
    }
    if (motionReduced()) {
      shown = null;
      return;
    }
    const timer = setTimeout(() => (shown = null), CLOSE_MS + 20);
    return () => clearTimeout(timer);
  });

  $effect(() => {
    if (active === null) return;
    const onPress = (event: Event): void => {
      handleOutsidePress(event, [host?.parentElement ?? null, document.getElementById(RAIL_CONTAINER_ID)]);
    };
    document.addEventListener('pointerdown', onPress, true);
    return () => document.removeEventListener('pointerdown', onPress, true);
  });

  $effect(() => (active === MENU_FLYOUT ? listenExpandedMenuHotkeys() : undefined));

  const widget = $derived<SidebarWidget | null>(flyoutWidget(shown));
  $effect(() => {
    const region = host?.closest<HTMLElement>('.sbr-region');
    if (!region) return;
    if (shown !== MENU_FLYOUT) {
      region.style.removeProperty('--sbr-lift');
      region.style.removeProperty('--sbr-drop');
      delete region.dataset.sbrMenu;
      return;
    }
    const below = ['session-sidebar-area-bar', 'session-sidebar-ledger']
      .map((id) => document.getElementById(id))
      .filter((el): el is HTMLElement => el !== null);
    const measure = (): void => {
      region.style.setProperty('--sbr-lift', `${document.getElementById('session-sidebar-stats')?.offsetHeight ?? 0}px`);
      const bottom = Math.max(...below.filter((el) => el.offsetParent !== null).map((el) => el.getBoundingClientRect().bottom), 0);
      region.style.setProperty('--sbr-drop', `${Math.max(0, bottom - region.getBoundingClientRect().bottom)}px`);
    };
    region.dataset.sbrMenu = '';
    measure();
    const watch = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    for (const el of below) watch?.observe(el);
    return () => {
      watch?.disconnect();
      region.style.removeProperty('--sbr-lift');
      region.style.removeProperty('--sbr-drop');
      delete region.dataset.sbrMenu;
    };
  });
  $effect(() => {
    const part = active === null ? undefined : flyoutWidget(active)?.parts.body;
    const def = part && isTabBodyPart(part) ? tabRegistry.get(part.tab) : undefined;
    const view = def?.mainView;
    if (!view || (def?.mainViewOnPhone === false && phoneFlag.value)) return;
    showMainView(view, def?.id);
    const opened = active;
    const offLayer = registerMainAreaLayer({ origin: 'sidebar', open: () => activeFlyout() === opened, close });
    return () => {
      offLayer();
      hideMainView();
    };
  });
  const titleRow = $derived(widget?.id !== MENU_FLYOUT);

  const body = $derived.by<{ component: Component<{ tabId?: string }> | null; actions: Component<{ popout?: boolean; tabId?: string }> | null; tabId?: string }>(() => {
    const part = widget?.parts.body;
    if (!part) return { component: null, actions: null };
    if (isMountedPart(part)) return { component: part.component as Component<{ tabId?: string }>, actions: null };
    if (!isTabBodyPart(part)) return { component: null, actions: null };
    const def = tabRegistry.get(part.tab);
    if (!def || !('component' in def.body)) return { component: null, actions: null };
    return { component: def.body.component as Component<{ tabId?: string }>, actions: (def.body.titleActions ?? null) as Component<{ popout?: boolean; tabId?: string }> | null, tabId: def.id };
  });

  const flyoutPopout = $derived(body.tabId ? popoutTab(body.tabId) : null);

  $effect(() => {
    closeFlyoutIfGone();
  });

  const zone = leftRailZone();
  $effect(() => {
    setDrawnFlyout(shown);
    return () => setDrawnFlyout(null);
  });
  const drawnTab = $derived<TabRef | null>(shown === null ? null : { key: shown, kind: 'panel' });

  function menuNodes(onClose: () => void = () => {}): MenuNode[] {
    if (!widget || !drawnTab) return [];
    return railNodesFor(widget.id, onClose, declaredGroups(declaredActionsFor(zone.headerIdOf(drawnTab))));
  }

  function onKeydown(event: KeyboardEvent): void {
    handleFlyoutEscape(event, host?.parentElement ?? null);
  }

  function close(): void {
    const was = active;
    closeFlyout();
    if (was) document.querySelector<HTMLElement>(`[data-rail-widget="${was}"]`)?.focus();
  }
</script>

{#snippet cornerMenu(slot: MenuSlot)}
  <CascadeMenu root={menuNodes(slot.close)} anchor={slot.anchor} label={t('opscenter.frame.options', { title: t(widget!.titleKey) })} onClose={slot.close} />
{/snippet}

{#snippet pane()}
  {#if body.component}<body.component tabId={body.tabId} />{/if}
{/snippet}

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section
  class="sbr-flyout"
  class:sbr-flyout--open={active !== null}
  data-flyout={widget?.id}
  style:--sbr-tint={widget?.tint ? `var(${widget.tint})` : undefined}
  style:--sbr-open-ms={`${OPEN_MS}ms`}
  style:--sbr-close-ms={`${CLOSE_MS}ms`}
  aria-label={widget ? t(widget.titleKey) : undefined}
  inert={active === null}
  bind:this={host}
  onkeydown={onKeydown}
>
  {#if widget}
    {#if titleRow}
    <header class="sbr-flyout__title" data-btn-density="frame">
      <span class="sbr-flyout__icon">
        <CornerMenu meta={{ id: widget.id, icon: widget.icon }} title={t(widget.titleKey)} editing={false} place="row" menu={menuNodes().length > 0 ? cornerMenu : null} />
      </span>
      <h2 class="sbr-flyout__name">{t(widget.titleKey)}</h2>
      {#if flyoutPopout}
        <IconButton label={t('opscenter.nav.pop_out', { name: t(widget.titleKey) })} variant="quiet" icon="external" iconSize={14}
          data-flyout-popout={flyoutPopout.id}
          onclick={() => { void openTabPopout(flyoutPopout.id, window, flyoutPopout.popoutParams?.(), flyoutPopout.popoutMulti === true); }} />
      {/if}
      <IconButton label={t('sidebar.flyout.close', { name: t(widget.titleKey) })} variant="close" icon="close" iconSize={14}
        data-flyout-close onclick={close} />
    </header>
    {/if}
    {#if body.actions}
      <div class="sbr-flyout__actions" data-btn-density="frame"><body.actions tabId={body.tabId} /></div>
    {/if}
    <div class="sbr-flyout__body">
      {#if body.component && drawnTab}{#key drawnTab.key}<ZonePane {zone} tab={drawnTab} body={pane} />{/key}{/if}
    </div>
  {/if}
</section>

<style>
  @layer components {
    .sbr-flyout {
      position: absolute;
      inset: 0 auto 0 0;
      width: var(--sidebar-flyout-w, 100%);
      display: flex;
      flex-direction: column;
      min-height: 0;
      background: var(--oc-ground-chrome);
      transform: translateX(-100%);
      visibility: hidden;
      pointer-events: none;
      transition: transform var(--sbr-close-ms) ease-in, visibility 0s linear var(--sbr-close-ms);
    }

    .sbr-flyout--open {
      transform: none;
      visibility: visible;
      pointer-events: auto;
      transition: transform var(--sbr-open-ms) ease-out, visibility 0s;
    }

    @media (prefers-reduced-motion: reduce) {
      .sbr-flyout,
      .sbr-flyout--open {
        transition: none;
      }
    }

    :global([data-motion='off']) .sbr-flyout {
      transition: none;
    }

    .sbr-flyout__actions:empty {
      display: none;
    }

    .sbr-flyout__actions {
      display: flex;
      align-items: center;
      justify-content: flex-end;
      flex-wrap: wrap;
      gap: var(--oc-space-1);
      flex: 0 0 auto;
      min-width: 0;
      padding: var(--oc-space-1) var(--oc-space-2);
      box-shadow: inset 0 -1px 0 var(--oc-line-rule);
    }

    .sbr-flyout__body {
      flex: 1 1 auto;
      min-height: 0;
      min-width: 0;
      display: flex;
      flex-direction: column;
      overflow-y: auto;
      overflow-x: hidden;
    }
  }
</style>

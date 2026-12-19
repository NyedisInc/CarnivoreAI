<script lang="ts" module>
import type { AgentMarkFacts } from '../../lib/sessions/agent-marks';

export interface TabItem {
  id: string;
  name: string;
  family: string | null;
  tint?: string | null;
  bar?: string | null;
  face?: AgentMarkFacts;
  workflow?: boolean;
  glyph?: string;
  badge?: { global?: boolean } | null;
  agent?: Record<string, unknown> | null;
  nameStyle?: string;
}

export interface TabStripWords {
  list: string;
  close: (name: string) => string;
  confirm: (name: string) => string;
  add: string;
}

export const LONG_PRESS_MS = 500;
</script>

<script lang="ts">
  import Icon from '../ui/Icon.svelte';
  import AgentTabMarks from '../../lib/sidebar-shell/AgentTabMarks.svelte';
  import SessionFace from '../../lib/sessions/SessionFace.svelte';
  import { NOT_MEASURED, sessionMark } from '../../lib/sessions/agent-marks';
  import { INNER_LABELS } from '../../lib/led';
  import { t } from '../../lib/i18n/index.svelte';
  import { confirmOk, onMiddleClick, suppressMiddleAutoscroll } from '../../lib/confirm-ok/confirm-ok';
  import { glyphSvg } from '../../../../client/js/icons/glyphs.js';
  import { shiftKey, watchShift } from '../lib/shift-held.svelte';
  import { revealTabHorizontally } from './tab-strip-scroll';
  import ZoneBadge from '../../lib/zone-shell/ZoneBadge.svelte';
  import { nextKey } from '../../lib/zone-shell/key-nav';
  import TabKey, { keyFace } from '../../lib/zone-shell/TabKey.svelte';
  import { tick } from 'svelte';
  import { applyComet, cometKind } from '../../lib/comet/comet';
  import { comet, startComet } from '../../lib/comet/comet-pref.svelte';
  import { mountStrip, stripOf } from '../engine/tabs-motion/strip-motion';

  let {
    items,
    active,
    holdsInput = true,
    onSelect,
    onNew,
    newOpen = false,
    onClose,
    onKill,
    group,
    dragging = null,
    dropIndex = null,
    onDragStart,
    touch = false,
    onIconClick,
    onTabMenu,
    menuOpen = false,
    menuLabel = t('opscenter.tabs.options'),
    icons = true,
    follow = true,
    words = null,
  }: {
    items: TabItem[];
    active: string;
    holdsInput?: boolean;
    onSelect: (id: string) => void;
    onClose?: (id: string) => void;
    onKill?: (id: string) => void;
    onNew?: (button: HTMLElement) => void;
    newOpen?: boolean;
    group?: string;
    dragging?: string | null;
    dropIndex?: number | null;
    onDragStart?: (button: HTMLElement, event: PointerEvent, id: string) => void;
    touch?: boolean;
    onIconClick?: (button: HTMLElement) => void;
    onTabMenu?: (id: string, anchor: HTMLElement, point: { x: number; y: number } | null) => boolean;
    menuOpen?: boolean;
    menuLabel?: string;
    icons?: boolean;
    follow?: boolean;
    words?: TabStripWords | null;
  } = $props();

  const said = $derived<TabStripWords>(words ?? {
    list: t('opscenter.tabs.list'),
    close: (name) => t('opscenter.tabs.close', { name }),
    confirm: (name) => t('opscenter.tabs.close_confirm.message', { name }),
    add: t('opscenter.tabs.new'),
  });

  const counted = $derived(items.filter((item) => item.id !== dragging));

  function markAt(id: string): 'before' | 'after' | null {
    if (dropIndex === null) return null;
    if (counted[dropIndex]?.id === id) return 'before';
    return dropIndex === counted.length && counted[counted.length - 1]?.id === id ? 'after' : null;
  }

  function trackMotion(track: HTMLElement): (() => void) | undefined {
    if (!group) return undefined;
    const strip = mountStrip(track, group, { touch });
    return () => strip.destroy();
  }

  startComet();
  let buttons = $state<Record<string, HTMLElement | null>>({});

  $effect(() => watchShift());

  let armed = $state<string | null>(null);
  let pressTimer: ReturnType<typeof setTimeout> | null = null;
  let swallowClick = false;

  function cancelPress(): void {
    if (pressTimer !== null) clearTimeout(pressTimer);
    pressTimer = null;
  }

  function onPressStart(event: PointerEvent, id: string): void {
    if (event.pointerType === 'mouse') return;
    cancelPress();
    pressTimer = setTimeout(() => {
      pressTimer = null;
      armed = id;
      swallowClick = true;
    }, LONG_PRESS_MS);
  }

  function onEnd(event: MouseEvent, id: string): void {
    event.stopPropagation();
    cancelPress();
    if (swallowClick) {
      swallowClick = false;
      return;
    }
    const kill = shiftKey.held || event.shiftKey || armed === id;
    armed = null;
    if (kill) onKill?.(id);
    else onClose?.(id);
  }

  async function confirmClose(id: string, name: string): Promise<void> {
    const ok = await confirmOk({
      title: t('opscenter.tabs.close_confirm.title'),
      message: said.confirm(name),
    });
    if (ok) onClose?.(id);
  }

  $effect(() => {
    if (armed === null) return;
    const disarm = (event: PointerEvent): void => {
      if (!(event.target as Element | null)?.closest?.('.oc-tab-x')) armed = null;
    };
    globalThis.addEventListener('pointerdown', disarm, true);
    return () => globalThis.removeEventListener('pointerdown', disarm, true);
  });

  let scroller = $state<HTMLElement | null>(null);
  let fadeStart = $state(false);
  let fadeEnd = $state(false);

  function measureFade(): void {
    const el = scroller;
    if (!el) return;
    fadeStart = el.scrollLeft > 1;
    fadeEnd = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
  }

  $effect(() => {
    const el = scroller;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measureFade);
    observer.observe(el);
    return () => observer.disconnect();
  });

  $effect(() => {
    void items.length;
    const strip = scroller;
    if (!strip) return;
    const selected = buttons[active];
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled || !strip.isConnected) return;
      if (selected && strip.contains(selected)) revealTabHorizontally(strip, selected);
      measureFade();
    });
    return () => { cancelled = true; };
  });

  function safeBar(bar: string | null | undefined): string | null {
    return bar && /^(#[0-9a-f]{3,8}|oklch\([\d. ]+\)|var\(--[\w-]+\))$/i.test(bar) ? bar : null;
  }

  function safeTint(tint: string | null | undefined): string | null {
    return tint && /^#[0-9a-f]{3,8}$/i.test(tint) ? tint : null;
  }

  function markFor(family: string | null, wrapperIcon: string | null = null): string | null {
    if (family === 'custom' && wrapperIcon) return sessionMark(family, wrapperIcon, 14).svg || null;
    const icon = (globalThis as {
      AgentFamilyIcon?: { svg(f: string | null, size: number): string; normalize(f: string | null): string };
    }).AgentFamilyIcon;
    if (!icon) return null;
    const known = icon.normalize(family);
    return known === 'unknown' || known === 'shell' ? null : icon.svg(family, 14);
  }

  function iconFor(family: string | null): string {
    const icon = (globalThis as { AgentFamilyIcon?: { normalize(f: string | null): string } }).AgentFamilyIcon;
    const known = icon ? icon.normalize(family) : family;
    return known === 'shell' ? 'terminal' : 'bot';
  }

  function onTabContextMenu(event: MouseEvent, id: string): void {
    if (event.defaultPrevented || !onTabMenu) return;
    const anchor = buttons[id];
    if (!anchor) return;
    if (onTabMenu(id, anchor, { x: event.clientX, y: event.clientY })) event.preventDefault();
  }

  function onKey(event: KeyboardEvent, index: number): void {
    if (event.key === 'Delete' && (onClose || onKill)) {
      event.preventDefault();
      const id = items[index]?.id;
      if (!id) return;
      if (event.shiftKey) onKill?.(id);
      else onClose?.(id);
      return;
    }
    if (event.altKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight') && group) {
      const tab = items[index]?.id;
      const track = scroller?.querySelector<HTMLElement>('[data-tab-track]');
      if (tab && track && stripOf(track)?.nudge(tab, event.key === 'ArrowLeft' ? 'left' : 'right')) {
        event.preventDefault();
        void tick().then(() => buttons[tab]?.focus());
      }
      return;
    }
    if ((event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) && event.key.startsWith('Arrow')) return;
    const id = nextKey(event.key, items.map((item) => item.id), items[index]?.id ?? null, 'x', true);
    if (id === null) return;
    event.preventDefault();
    if (follow) onSelect(id);
    buttons[id]?.focus();
  }
</script>

<div class="oc-tabrow" class:oc-tabrow-touch={touch} data-tab-group={group}>
<div
  class="oc-tabs"
  class:oc-tabs-fade-start={fadeStart}
  class:oc-tabs-fade-end={fadeEnd}
  role="tablist"
  aria-label={said.list}
  bind:this={scroller}
  onscroll={measureFade}
>
<div class="oc-tabs-track" data-tab-track={group ? '' : undefined} {@attach trackMotion}>
  {#each items as item, index (item.id)}
    {@const selected = item.id === active}
    {@const mark = item.glyph ? null : markFor(item.family, item.face?.icon ?? null)}
    {@const cellIcon = item.glyph ?? iconFor(item.family)}
    {@const tint = safeTint(item.tint)}
    {@const skull = onKill !== undefined && (shiftKey.held || armed === item.id)}
    {@const drop = markAt(item.id)}
    <div
      class={[
        'oc-tabwrap',
        item.id === dragging && 'tw:opacity-40',
        drop === 'before' && 'tw:shadow-[inset_2px_0_0_var(--oc-orange)]',
        drop === 'after' && 'tw:shadow-[inset_-2px_0_0_var(--oc-orange)]',
      ]}
      data-drop-mark={drop}
      class:oc-tabwrap-active={selected}
      class:oc-tabwrap-tinted={tint !== null && !selected}
      style:--oc-tab-tint={tint}
      style:--oc-tab-bar={selected && holdsInput ? safeBar(item.bar) : null}
      class:oc-tabwrap-idle={selected && !holdsInput}
      role="presentation"
      {@attach (el) => applyComet(el, !selected && comet.on ? cometKind(item.face) : null, comet.lap)}
      onmousedown={onClose ? suppressMiddleAutoscroll : undefined}
      onauxclick={onClose ? (event) => onMiddleClick(event, () => void confirmClose(item.id, item.name)) : undefined}
      oncontextmenu={(event) => onTabContextMenu(event, item.id)}
    >
      {#if icons}
      <button
        type="button"
        class="oc-tab-icon oc-tab-icon--action"
        data-btn="row"
        data-size="bare"
        data-overflow="visible"
        data-corner=""
        tabindex="-1"
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        aria-label={menuLabel}
        title={menuLabel}
        onclick={(event) => onIconClick?.(event.currentTarget as HTMLElement)}
        oncontextmenu={(event) => {
          event.preventDefault();
          if (!menuOpen) onIconClick?.(event.currentTarget as HTMLElement);
        }}
      >
        
        {#if mark}<span class="oc-tab-mark" aria-hidden="true">{@html mark}</span>{:else if item.badge}<span class="oc-tab-badgehost"><Icon name={cellIcon} size={14} /><ZoneBadge global={item.badge.global} /></span>{:else}<Icon name={cellIcon} size={14} />{/if}
      </button>
      {/if}
      <TabKey
        id={item.id}
        shape="tab"
        variant="strip"
        face={keyFace({ label: item.name })}
        labelStyle={item.nameStyle}
        iconPx={14}
        quiet
        state="selected"
        active={selected}
        tabbable={selected}
        attrs={items.length === 1 && group && !touch ? { 'data-tab': item.id, 'data-motion-grab': '' } : { 'data-tab': item.id }}
        bind:element={buttons[item.id]}
        onpress={onSelect}
        close={onClose
          ? {
              label: skull ? t('opscenter.tabs.kill', { name: item.name }) : said.close(item.name),
              run: (event) => onEnd(event, item.id),
              armed: skull,
              attrs: { 'data-tab-close': item.id, 'data-tab-action': skull ? 'kill' : 'close' },
              onpress: (event) => onPressStart(event, item.id),
              onrelease: cancelPress,
            }
          : undefined}
        ondragstart={(event, id) => onDragStart?.(event.currentTarget as HTMLElement, event, id)}
        onkey={(event) => onKey(event, index)}
        onmenu={onTabMenu ? (id, anchor, event) => onTabMenu(id, anchor, event instanceof MouseEvent ? { x: event.clientX, y: event.clientY } : null) : undefined}
      >
        {#snippet lead()}<SessionFace facts={item.face ?? { ...NOT_MEASURED, family: item.family }} />{#if item.agent}<AgentTabMarks info={item.agent} part="lead" />{/if}{/snippet}
        {#snippet tail()}{#if item.workflow}<span class="oc-tab-icon oc-tab-workflow" role="img" aria-label={t('sidebar.row.workflow_icon.title')} title={t('sidebar.row.workflow_icon.title')}>{@html glyphSvg('workflow', 13)}</span>{/if}{#if item.agent}<AgentTabMarks info={item.agent} part="tail" />{/if}{/snippet}
      </TabKey>
    </div>
  {/each}
</div>
</div>
{#if onNew}
  <TabKey
    id="new"
    variant="strip"
    face={keyFace({ ariaLabel: said.add, icon: 'plus' })}
    iconPx={14}
    quiet
    state={null}
    active={false}
    tabbable={null}
    classes="oc-tab-new"
    attrs={{ 'aria-haspopup': 'menu', 'aria-expanded': newOpen }}
    onpress={(_id, event) => onNew(event.currentTarget as HTMLElement)}
  />
{/if}
</div>

<style>
  @layer components {
    .oc-tabrow {
      --oc-tab-ground: var(--oc-ground-tab-inactive);
      display: flex;
      align-items: stretch;
      gap: var(--oc-space-1-5);
      min-width: 0;
      flex: 1 1 auto;
    }

    .oc-tabs {
      display: flex;
      align-items: stretch;
      min-width: 0;
      flex: 0 1 auto;
      overflow-x: auto;
      overflow-y: hidden;
      scrollbar-width: none;
    }

    .oc-tabs-track {
      display: flex;
      align-items: stretch;
      gap: var(--oc-gap-hair);
      min-width: 0;
      flex: 0 1 auto;
    }

    .oc-tabs-track:global(.oc-tabs-live) {
      display: block;
      position: relative;
      flex: none;
      width: var(--oc-tabs-w);
      height: var(--oc-tabs-h);
    }

    .oc-tabs::-webkit-scrollbar {
      display: none;
    }

    .oc-tabs-fade-start {
      mask-image: linear-gradient(to right, transparent, currentColor 24px);
    }

    .oc-tabs-fade-end {
      mask-image: linear-gradient(to left, transparent, currentColor 24px);
    }

    .oc-tabs-fade-start.oc-tabs-fade-end {
      mask-image: linear-gradient(to right, transparent, currentColor 24px, currentColor calc(100% - 24px), transparent);
    }

    .oc-tabwrap {
      display: flex;
      align-items: stretch;
      flex: 0 1 auto;
      min-width: 176px;
      max-width: 240px;
      background: var(--oc-tab-ground);
      border-top: 2px solid transparent;
      border-bottom: 1px solid var(--oc-line-rule);
    }

    .oc-tabwrap:hover {
      background: var(--oc-ground-tab-inactive-hover);
    }

    .oc-tabwrap-tinted {
      background: color-mix(in srgb, var(--oc-tab-tint) 5%, var(--oc-tab-ground));
    }

    .oc-tabwrap-tinted:hover {
      background: color-mix(in srgb, var(--oc-tab-tint) 8%, var(--oc-tab-ground));
    }

    .oc-tabwrap-active,
    .oc-tabwrap-active:hover {
      position: relative;
      background: var(--oc-ground-titlerow);
      border-top-color: var(--oc-tab-bar, var(--oc-text-dim));
      border-bottom-color: transparent;
    }

    .oc-tabwrap-active::before {
      content: '';
      position: absolute;
      inset: 0 0 auto 0;
      height: 1px;
      pointer-events: none;
      background: color-mix(in srgb, var(--oc-text-primary) 35%, transparent);
    }

    .oc-tabwrap-idle,
    .oc-tabwrap-idle:hover {
      border-top-color: var(--oc-line-panel);
    }

    .oc-tabwrap-idle::before {
      display: none;
    }


    .oc-tabrow-touch .oc-tabwrap {
      touch-action: pan-x;
    }

    .oc-tabrow-touch .oc-tab-icon--action {
      width: 44px;
      padding: 0;
    }

    .oc-tab-icon {
      display: inline-flex;
      align-items: center;
      flex: 0 0 auto;
    }

    .oc-tab-badgehost {
      position: relative;
      display: inline-flex;
      align-items: center;
    }

    .oc-tab-icon--action {
      justify-content: center;
      padding: 0 var(--oc-pad-snug) 0 var(--oc-tab-end-pad);
      background: none;
      border: 0;
      color: var(--oc-text-dim);
      cursor: pointer;
    }

    .oc-tabwrap:hover .oc-tab-icon--action {
      color: var(--oc-text-primary);
    }

    .oc-tabwrap-active .oc-tab-icon--action,
    .oc-tabwrap-active:hover .oc-tab-icon--action {
      color: var(--oc-text-primary);
    }

    .oc-tab-workflow {
      color: var(--oc-cyan);
      line-height: 0;
      animation: amb-join-busy-pulses 1ms;
      opacity: var(--amb-pulse-op);
    }

    @media (prefers-reduced-motion: reduce) {
      .oc-tab-workflow { animation: none; opacity: 1; }
    }
  }
</style>

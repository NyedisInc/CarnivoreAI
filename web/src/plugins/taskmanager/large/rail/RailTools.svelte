<script lang="ts">
  import { t } from '../../../sdk';
  import { buttonAttrs, Field, IconButton, Select } from '../../../sdk/ui';
  import { CHIP_KEYS, RAIL_VIEWS, SLIPPED_LABEL_KEYS, VIEW_KEYS, VIEW_LABEL_KEY, type ChipCounts } from './rail-model';
  import { rail, saveRailView, toggleStatus } from './rail-state.svelte';
  import RailMenu from './RailMenu.svelte';
  import type { RailChoice } from './rail-rows.svelte';

  let { counts, projects, groups, sessions }: { counts: ChipCounts; projects: RailChoice[]; groups: RailChoice[]; sessions: RailChoice[] } = $props();

  $effect(() => saveRailView(rail.view));
  const viewOptions = $derived(RAIL_VIEWS.map((view) => ({ value: view, label: t(VIEW_KEYS[view]) })));
  const slippedTip = $derived(Object.values(SLIPPED_LABEL_KEYS).map((key) => t(key)).join(', '));
  let menuKey = $state<HTMLElement | null>(null);
  let menuOpen = $state(false);
</script>

<div class="lt" data-task-manager-large-tools>
  <div class="lt-top">
    <Field variant="search" block label={t('cplug.taskmanager.large.rail.search')} bind:value={rail.query} clearLabel={t('cplug.taskmanager.large.rail.search_clear')}
           placeholder={t('cplug.taskmanager.large.rail.search')} data-task-manager-large-search />
    <Select size="sm" bind:value={rail.view} options={viewOptions} aria-label={t(VIEW_LABEL_KEY)} data-task-manager-large-view />
    <IconButton bind:element={menuKey} icon="menu" label={t('cplug.taskmanager.large.rail.menu')} active={menuOpen} aria-expanded={menuOpen} aria-haspopup="dialog"
                data-task-manager-large-menu-key onclick={() => (menuOpen = !menuOpen)} />
  </div>

  <div class="lt-chips">
    <button type="button" class="oc-chip" {...buttonAttrs('secondary', 'bare')} aria-pressed={rail.needsYou} data-task-manager-large-chip="needs_you" onclick={() => (rail.needsYou = !rail.needsYou)}>
      {t(CHIP_KEYS.needsYou)} <b class="lt-n">{counts.needsYou}</b>
    </button>
    <button type="button" class="oc-chip" {...buttonAttrs('secondary', 'bare')} aria-pressed={rail.unread} data-task-manager-large-chip="unread" onclick={() => (rail.unread = !rail.unread)}>
      {t(CHIP_KEYS.unread)} <b class="lt-n">{counts.unread}</b>
    </button>
    <button type="button" class="oc-chip lt-slip" {...buttonAttrs('secondary', 'bare')} aria-pressed={rail.slipped} title={slippedTip} data-task-manager-large-chip="slipped" onclick={() => (rail.slipped = !rail.slipped)}>
      {t(CHIP_KEYS.slipped)} <b class="lt-n">{counts.slipped}</b>
    </button>
    <button type="button" class="oc-chip" {...buttonAttrs('secondary', 'bare')} aria-pressed={rail.statuses.includes('scheduled')} data-task-manager-large-chip="scheduled" onclick={() => toggleStatus('scheduled')}>
      {t(CHIP_KEYS.scheduled)} <b class="lt-n">{counts.scheduled}</b>
    </button>
  </div>
</div>
{#if menuOpen}<RailMenu anchor={menuKey} {projects} {groups} {sessions} onClose={() => (menuOpen = false)} />{/if}

<style>
  @layer components {
    .lt { display: flex; flex-direction: column; gap: var(--oc-space-1-5); padding: var(--oc-space-2) var(--oc-space-3); box-shadow: inset 0 -1px 0 var(--oc-line-rule); }
    .lt-top { display: flex; gap: var(--oc-space-1); align-items: center; }
    .lt-top > :global(:first-child) { flex: 1 1 0; min-width: 0; }
    .lt-chips { display: flex; flex-wrap: nowrap; gap: var(--oc-space-1); overflow: hidden; }
    .lt-n { font-weight: normal; color: var(--oc-text-secondary); }

    .lt-slip .lt-n { color: var(--oc-coral); }
    .lt-slip[aria-pressed='true'] { border-color: var(--oc-coral); background: transparent; color: var(--oc-coral); }
  }
</style>

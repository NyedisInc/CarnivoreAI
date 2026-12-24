<script lang="ts">
  /* the Task Manager */
  import { onMount } from 'svelte';
  import { peekTaskManagerItem, phoneView, t } from '../../sdk';
  import { largeView, selectTask } from './large-view-state.svelte';
  import RailRowItem from './rail/RailRowItem.svelte';
  import RailTools from './rail/RailTools.svelte';
  import RailFold from './rail/RailFold.svelte';
  import { buildTree, chipCounts, firstLeaf, visibleEntries, visibleRows, type RailRow, type SlippedCode } from './rail/rail-model';
  import { groupChoices, holdRailRows, liveRailRows, projectChoices, railNames, sessionChoices } from './rail/rail-rows.svelte';
  import { createSlippedFeed, rail, railFilters, toggleFold } from './rail/rail-state.svelte';

  type Row = RailRow & { slipped?: SlippedCode[] };

  const slipped = createSlippedFeed();
  onMount(() => {
    const release = holdRailRows();
    void slipped.load();
    return () => {
      release();
      slipped.dispose();
    };
  });

  const live = $derived<Row[]>(liveRailRows());
  const rows = $derived(visibleRows<Row>(live, slipped.rows, railFilters(), rail.sort));
  const counts = $derived(chipCounts(live, slipped.rows, railFilters()));

  const tree = $derived(buildTree<Row>(rows, rail.view, railNames()));
  const folded = $derived(new Set(rail.folded));
  const entries = $derived(visibleEntries(tree, folded));

  $effect(() => {
    const first = firstLeaf(tree)?.row;
    if (largeView.id === 0 && first && !phoneView()) selectTask(first.list, first.id);
  });

  function pick(row: RailRow): void {
    if (phoneView()) void peekTaskManagerItem(row.list, row.id);
    else selectTask(row.list, row.id);
  }
</script>

<div class="lr" data-task-manager-large-rail>
  <RailTools {counts} projects={projectChoices()} groups={groupChoices(rail.project)} sessions={sessionChoices(live)} />
  {#if rows.length === 0}
    <p class="lr-empty" data-task-manager-large-rail-empty>{t(live.length === 0 ? 'cplug.taskmanager.large.rail_empty' : 'cplug.taskmanager.large.rail.none_match')}</p>
  {:else}
    <div class="lr-list" aria-label={t('cplug.taskmanager.large.title')}>
      {#each entries as entry (entry.key)}
        {#if entry.kind === 'fold'}
          <RailFold fold={entry} open={!folded.has(entry.key)} ontoggle={toggleFold} />
        {:else}
          <RailRowItem row={entry.row} current={entry.row.id === largeView.id} onpick={pick} depth={entry.depth} session={rail.view === 'compact' ? entry.session : ''} />
        {/if}
      {/each}
    </div>
  {/if}
</div>

<style>
  @layer components {
    .lr { display: flex; flex-direction: column; min-height: 0; overflow-y: auto; font-size: var(--oc-fs-body); }
    .lr-list { display: flex; flex-direction: column; }
    .lr-empty { margin: 0; padding: var(--oc-space-4); color: var(--oc-text-muted); font-family: var(--font-mono); font-size: var(--oc-fs-label); }
  }
</style>

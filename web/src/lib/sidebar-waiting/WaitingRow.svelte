<script lang="ts">
  import { t } from '../i18n/index.svelte';
  import { Button } from '../base';
  import Icon from '../../opscenter/ui/Icon.svelte';
  import { attentionRows, startAttentionSources } from '../attention-kinds/read.svelte';
  import { openAttention } from '../attention-kinds/open';
  import { leftRailZone } from '../zone-shell/left-rail-zone.svelte';
  import { QUESTIONS_FLYOUT } from '../sidebar-widgets/widget-ids';
  import { sidebarWaitingRow, startWaitingRow } from './waiting-row.svelte';
  import { startWaitingGroups, sidebarWaitingGroups } from './waiting-groups.svelte';
  import { rowsInGroups } from './waiting-groups';
  import { waitingBars, type WaitingBar } from './waiting-bars';

  startWaitingRow();
  startWaitingGroups();
  $effect(() => startAttentionSources());

  let unfolded = $state(false);
  const rows = $derived(rowsInGroups(attentionRows(), sidebarWaitingGroups.groups));
  const all = $derived(waitingBars(rows, Infinity));
  const capped = $derived(waitingBars(rows));
  const shown = $derived(unfolded ? all : capped);
  const folded = $derived(capped.more);

  function openList(): void {
    leftRailZone().spec.select(QUESTIONS_FLYOUT);
  }

  async function openBar(bar: WaitingBar): Promise<void> {
    if (bar.row.target.source === 'approval') return openList();
    const out = await openAttention(bar.row.target);
    if (out.failedKey || out.failedText) openList();
  }
</script>

{#if sidebarWaitingRow.on && shown.bars.length > 0}
  <div class="sbw" data-waiting-row>
    {#each shown.bars as bar (bar.key)}
      <Button variant="bar" size="bare" data-waiting-bar data-kind={bar.kind} title={t('sidebar.waiting.bar_open', { title: bar.title })} onclick={() => openBar(bar)}>
        <span class="sbw__glyph"><Icon name={bar.icon} size={12} /></span>
        <span class="sbw__title">{bar.title}</span>
        <span class="sbw__glyph"><Icon name="arrow" size={12} /></span>
      </Button>
    {/each}
    {#if folded > 0}
      <Button variant="bar" size="bare" data-waiting-bar data-kind="more" data-waiting-more aria-expanded={unfolded} onclick={() => (unfolded = !unfolded)}>
        <span class="sbw__glyph"><Icon name={unfolded ? 'chevron-up' : 'chevron-down'} size={12} /></span>
        <span class="sbw__title">{unfolded ? t('sidebar.waiting.fewer') : t('sidebar.waiting.more', { count: folded })}</span>
      </Button>
    {/if}
  </div>
{/if}

<style>
  @layer components {
    .sbw { display: block; }
    .sbw__glyph { flex: none; display: inline-flex; width: 12px; height: 12px; }
    .sbw__title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  }
</style>

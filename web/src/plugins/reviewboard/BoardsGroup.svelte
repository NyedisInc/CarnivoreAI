<script lang="ts">
  import { t } from '../sdk';
  import { Button, FoldChevron } from '../sdk/ui';
  import BoardsRow from './BoardsRow.svelte';
  import type { BoardGroup } from './board-groups';
  import type { BoardListRow } from './board-model';

  let { group, label, color, opened, folded, closedFolded, ontoggle, onclosedtoggle, onopen }: {
    group: BoardGroup; label: string; color: string; opened: ReadonlySet<string>; folded: boolean; closedFolded: boolean;
    ontoggle: () => void; onclosedtoggle: () => void; onopen: (board: BoardListRow) => void;
  } = $props();

  const count = $derived(group.open.length + group.closed.length);
</script>

<section class="rb-bl-group" data-board-group={group.key} style:--rb-project={color}>
  <div class="rb-bl-head"><Button variant="row" aria-expanded={!folded} data-board-group-toggle={group.key} onclick={ontoggle}>
    <FoldChevron /><span class="rb-bl-mark" aria-hidden="true"></span><span class="rb-bl-name">{label}</span><span class="rb-bl-count">{count}</span>
  </Button></div>
  {#if !folded}
    {#each group.open as board (board.slug)}
      <BoardsRow {board} isOpen={opened.has(board.slug)} {onopen} />
    {/each}
    {#if group.closed.length > 0}
      <div class="rb-bl-head rb-bl-head--closed"><Button variant="row" aria-expanded={!closedFolded} data-board-closed-toggle={group.key} onclick={onclosedtoggle}>
        <FoldChevron /><span class="rb-bl-name">{t('cplug.reviewboard.list.closed', { count: group.closed.length })}</span>
      </Button></div>
      {#if !closedFolded}
        {#each group.closed as board (board.slug)}
          <BoardsRow {board} isOpen={opened.has(board.slug)} {onopen} />
        {/each}
      {/if}
    {/if}
  {/if}
</section>

<style>
  @layer components {
    .rb-bl-head {
      padding-inline: var(--oc-space-2);
      box-shadow: inset 0 -1px 0 var(--oc-line-rule);
    }

    .rb-bl-head--closed {
      padding-inline-start: calc(var(--oc-space-4) + var(--oc-space-2));
      color: var(--oc-text-muted);
      box-shadow: inset 0 -1px 0 var(--oc-line-faint);
    }

    .rb-bl-mark {
      flex: none;
      width: 8px;
      height: 8px;
      border-radius: var(--oc-radius-xs);
      background: var(--rb-project);
    }

    .rb-bl-name {
      flex: 1 1 auto;
      min-width: 0;
      overflow: hidden;
      font-size: var(--oc-fs-label);
      letter-spacing: var(--oc-tracking-label);
      text-overflow: ellipsis;
      text-transform: uppercase;
      white-space: nowrap;
    }

    .rb-bl-count {
      flex: none;
      color: var(--oc-text-dim);
      font-size: var(--oc-fs-micro);
      font-variant-numeric: tabular-nums;
    }
  }
</style>

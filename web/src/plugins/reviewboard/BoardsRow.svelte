<script lang="ts">
  import { t } from '../sdk';
  import { Button, Tag } from '../sdk/ui';
  import type { BoardListRow } from './board-model';

  let { board, isOpen, onopen }: { board: BoardListRow; isOpen: boolean; onopen: (board: BoardListRow) => void } = $props();

  /* could not be read */
  const UNREADABLE = 'unreadable';
  const state = $derived(board.state ?? UNREADABLE);
  const word = $derived(t(`cplug.reviewboard.state.${state}`));
  const title = $derived(board.title ?? board.slug);
</script>

<div class="rb-bl-row" data-board-list-row={board.slug} data-state={state}>
  <span class="rb-bl-led" data-state={state} title={word} aria-hidden="true"></span>
  <Button variant="row" data-board-list-open={board.slug} aria-label={t('cplug.reviewboard.closed.open_label', { title })} onclick={() => onopen(board)}>
    <span class="rb-bl-title">{title}</span>
    <span class="rb-bl-meta"><span class="rb-bl-word" data-state={state}>{word}</span>{#if isOpen}<Tag data-board-open-tag>{t('cplug.reviewboard.list.open_tag')}</Tag>{/if}</span>
  </Button>
</div>

<style>
  @layer components {
    .rb-bl-row {
      display: flex;
      align-items: center;
      gap: var(--oc-space-2);
      padding-inline: var(--oc-space-3) var(--oc-space-2);
      box-shadow: inset 0 -1px 0 var(--oc-line-faint);
    }

    .rb-bl-row :global([data-board-list-open]) {
      flex: 1 1 auto;
      min-width: 0;
      flex-direction: column;
      align-items: flex-start;
      gap: 0;
    }

    .rb-bl-title {
      max-width: 100%;
      overflow: hidden;
      color: var(--oc-text-primary);
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .rb-bl-meta {
      display: flex;
      align-items: center;
      gap: var(--oc-space-2);
    }

    .rb-bl-word {
      color: var(--oc-text-muted);
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-label);
      text-transform: uppercase;
    }

    .rb-bl-led {
      display: inline-block;
      flex: none;
      width: 8px;
      height: 8px;
      border-radius: var(--oc-radius-circle);
      background: var(--oc-line-frame);
    }

    .rb-bl-led[data-state='your_turn'] { background: var(--oc-yellow); }
    .rb-bl-led[data-state='with_claude'] { background: var(--oc-green); }
    .rb-bl-led[data-state='live'] { background: var(--oc-cyan); }
    .rb-bl-led[data-state='unreadable'] { background: var(--oc-text-muted); }
    .rb-bl-led[data-state='undelivered'] { background: var(--oc-coral); }
    .rb-bl-led[data-state='closed'] { width: 7px; height: 7px; border-radius: var(--oc-radius-xs); }
    .rb-bl-word[data-state='undelivered'] { color: var(--oc-coral); }
  }
</style>

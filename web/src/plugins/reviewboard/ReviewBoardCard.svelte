<script lang="ts">
  import { projectNameOfKey, t } from '../sdk';
  import { Button, Icon } from '../sdk/ui';
  import type { BoardListRow } from './board-model';
  import type { ReviewMode } from './review-items-model';

  let {
    board,
    mode,
    isOpen,
    onOpenBoard,
  }: {
    board: BoardListRow;
    mode: ReviewMode;
    isOpen: boolean;
    onOpenBoard: (board: BoardListRow) => void;
  } = $props();

  const boardState = $derived(board.state ?? 'unreadable');
  const title = $derived(board.title ?? board.slug);
  const project = $derived(board.project ? (projectNameOfKey(board.project) ?? board.project) : '');
</script>

<article class="rb-entry" data-review-board={board.slug} data-state={boardState}>
  <div class="rb-entry-content">
    <div class="rb-entry-top">
      <span class="rb-board-status">
        <span class="rb-board-dot" data-state={boardState} aria-hidden="true"></span>
        <span>{t(`cplug.reviewboard.state.${boardState}`)}</span>
      </span>
      {#if mode === 'all' && project}
        <span class="rb-entry-time" data-review-row-project>{project}</span>
      {/if}
    </div>

    <p class="rb-entry-msg">{title}</p>

    <div class="rb-entry-actions">
      <Button
        variant={isOpen ? 'secondary' : 'confirm'}
        size="sm"
        onclick={() => onOpenBoard(board)}
        data-review-board-open={board.slug}
      >
        <Icon name="eye" size={12} />
        {t(isOpen ? 'cplug.reviewboard.list.open_tag' : 'cplug.reviewboard.widget.open_board')}
      </Button>
    </div>
  </div>
</article>

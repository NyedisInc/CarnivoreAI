<script lang="ts">
  import { projectNameOfKey, t } from '../sdk';
  import { Button, FoldChevron, Icon, IconButton, Tag, type TagTone } from '../sdk/ui';
  import { fetchBoard } from './board-api';
  import type { BoardListRow, BoardPrompt } from './board-model';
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

  let expanded = $state(false);
  let loading = $state(false);
  let loaded = $state(false);
  let prompts = $state<BoardPrompt[]>([]);
  let summaryText = $state<string>('');

  const boardState = $derived(board.state ?? 'unreadable');
  const title = $derived(board.title ?? board.slug);
  const project = $derived(board.project ? (projectNameOfKey(board.project) ?? board.project) : '');
  const stateTone = $derived<TagTone>(
    boardState === 'your_turn' ? 'warn' : boardState === 'live' ? 'ok' : boardState === 'undelivered' ? 'danger' : 'info',
  );

  async function toggleExpand(): Promise<void> {
    expanded = !expanded;
    if (expanded && !loaded && !loading) {
      loading = true;
      try {
        const full = await fetchBoard(board.slug);
        const rev = full.sidecar?.revisions?.[full.sidecar.revisions.length - 1];
        prompts = rev?.prompts ?? [];
        const lines: string[] = [];
        if (rev?.summary) lines.push(rev.summary);
        for (const p of prompts) {
          const label = p.label || p.id;
          const choices = p.options?.length ? ` (${p.options.join(' / ')})` : '';
          lines.push(`• ${label}${choices}`);
        }
        summaryText = lines.join('\n');
        loaded = true;
      } catch {
        summaryText = '';
        loaded = true;
      } finally {
        loading = false;
      }
    }
  }
</script>

<article class="rb-entry" data-review-board={board.slug} data-state={boardState} data-expanded={expanded || undefined}>
  <div class="rb-entry-head">
    <div class="rb-entry-head-main">
      <Button
        variant="row"
        aria-expanded={expanded}
        aria-label={t(expanded ? 'cplug.reviewboard.widget.collapse_item' : 'cplug.reviewboard.widget.expand_item', { title })}
        onclick={() => void toggleExpand()}
        data-review-board-toggle={board.slug}
      >
        <span class="rb-entry-head-inner">
          <FoldChevron />
          <span class="rb-entry-summary">{title}</span>
        </span>
      </Button>
    </div>
    <div class="rb-entry-head-actions">
      <IconButton
        label={t('cplug.reviewboard.closed.open_label', { title })}
        onclick={() => onOpenBoard(board)}
        data-review-board-open={board.slug}
      >
        <Icon name="eye" size={14} />
      </IconButton>
    </div>
  </div>

  <div class="rb-entry-meta">
    <Tag tone={stateTone}>{t('cplug.reviewboard.widget.kind_board')}</Tag>
    <span class="rb-entry-meta-text">{t(`cplug.reviewboard.state.${boardState}`)}</span>
    {#if mode === 'all' && project}
      <span class="rb-entry-meta-text" data-review-row-project>{project}</span>
    {/if}
    {#if isOpen}
      <Tag>{t('cplug.reviewboard.list.open_tag')}</Tag>
    {/if}
  </div>

  {#if expanded}
    <div class="rb-entry-body" data-review-board-body={board.slug}>
      <div class="rb-entry-textbox" role="region" aria-label={title}>
        {#if loading}
          {t('cplug.reviewboard.widget.board_loading')}
        {:else if summaryText}
          {summaryText}
        {:else}
          {t('cplug.reviewboard.widget.board_no_prompts')}
        {/if}
      </div>
      <div class="rb-entry-actions">
        <Button variant="confirm" size="sm" onclick={() => onOpenBoard(board)}>
          <Icon name="eye" size={12} />
          {t('cplug.reviewboard.widget.open_board')}
        </Button>
      </div>
    </div>
  {/if}
</article>

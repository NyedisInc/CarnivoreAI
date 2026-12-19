<script lang="ts">
  import { openModal, openPages, t } from '../sdk';
  import { Button, FoldChevron, Icon, Segmented, Tag, type SegmentedOption } from '../sdk/ui';
  import type { BoardListRow } from './board-model';
  import { openBoardSlugs } from './board-groups';
  import {
    filterBoardsForMode,
    filterDropsForMode,
    type ReviewAgentContext,
    type ReviewDrop,
    type ReviewMode,
  } from './review-items-model';
  import {
    ensureDropPreview,
    openReviewBoard,
    reviewItemsState,
  } from './review-items-store.svelte';
  import ReviewBoardCard from './ReviewBoardCard.svelte';
  import ReviewDropCard from './ReviewDropCard.svelte';
  import ReviewItemModal from './ReviewItemModal.svelte';
  import './review-widget.css';

  let {
    mode,
    agent,
    onModeChange,
    onItemOpened,
  }: {
    mode: ReviewMode;
    agent: ReviewAgentContext | null;
    onModeChange: (next: ReviewMode) => void;
    onItemOpened?: () => void;
  } = $props();

  let doneFolded = $state(true);

  const modeOptions = $derived<SegmentedOption[]>([
    { value: 'agent', label: t('cplug.reviewboard.widget.mode_agent'), attrs: { 'data-review-mode': 'agent' } },
    { value: 'all', label: t('cplug.reviewboard.widget.mode_all'), attrs: { 'data-review-mode': 'all' } },
  ]);

  const boardsSplit = $derived(filterBoardsForMode(reviewItemsState.boards, mode, agent));
  const dropsSplit = $derived(filterDropsForMode(reviewItemsState.drops, mode, agent));
  const openedSlugs = $derived(openBoardSlugs((openPages.data ?? []).map((p) => p.key)));

  const activeCount = $derived(boardsSplit.active.length + dropsSplit.pending.length);
  const doneCount = $derived(boardsSplit.closed.length + dropsSplit.reviewed.length);

  $effect(() => {
    for (const drop of dropsSplit.pending) {
      if (!reviewItemsState.previews[drop.id]) void ensureDropPreview(drop.id);
    }
  });

  function iconForDrop(id: string): string {
    const kind = reviewItemsState.previews[id]?.kind;
    if (kind === 'image') return 'image';
    if (kind === 'video') return 'cap-video';
    if (kind === 'link') return 'link';
    if (kind === 'file') return 'files';
    return 'eye';
  }

  function handleOpenBoard(board: BoardListRow): void {
    openReviewBoard(board);
    onItemOpened?.();
  }

  async function handleOpenDrop(drop: ReviewDrop): Promise<void> {
    onItemOpened?.();
    await openModal(ReviewItemModal, { drop });
  }
</script>

<div class="rb-w" data-review-list data-review-mode-active={mode}>
  <div class="rb-w-toolbar">
    <div class="rb-w-mode">
      <Segmented
        label={t('cplug.reviewboard.widget.mode_label')}
        options={modeOptions}
        value={mode}
        fill
        quiet
        onchange={(v) => onModeChange(v === 'all' ? 'all' : 'agent')}
        data-review-mode-toggle
      />
    </div>
    {#if mode === 'agent' && agent?.label}
      <div class="rb-w-scope" title={agent.label}>
        <span class="rb-w-scope-dot" aria-hidden="true"></span>
        <span class="rb-w-agent" data-review-active-agent>{agent.label}</span>
      </div>
    {/if}
  </div>

  <div class="rb-w-scroll">
    {#if !reviewItemsState.loaded}
      <p class="rb-w-empty" role="status">{t('cplug.reviewboard.widget.loading')}</p>
    {:else if activeCount === 0 && doneCount === 0}
      <p class="rb-w-empty" data-review-empty>
        {t(mode === 'agent' ? 'cplug.reviewboard.widget.empty_agent' : 'cplug.reviewboard.widget.empty_all')}
      </p>
    {:else}
      {#if activeCount === 0}
        <p class="rb-w-empty" data-review-empty-active>
          {t(mode === 'agent' ? 'cplug.reviewboard.widget.empty_agent' : 'cplug.reviewboard.widget.empty_all')}
        </p>
      {/if}

      {#if dropsSplit.pending.length > 0}
        <div class="rb-w-section" data-review-section="drops">
          <span>{t('cplug.reviewboard.widget.section_drops')}</span>
          <span>{dropsSplit.pending.length}</span>
        </div>
        <div class="rb-w-entries">
          {#each dropsSplit.pending as drop (drop.id)}
            <ReviewDropCard
              {drop}
              preview={reviewItemsState.previews[drop.id] ?? null}
              {mode}
              onOpenModal={(item) => void handleOpenDrop(item)}
            />
          {/each}
        </div>
      {/if}

      {#if boardsSplit.active.length > 0}
        <div class="rb-w-section" data-review-section="boards">
          <span>{t('cplug.reviewboard.widget.section_boards')}</span>
          <span>{boardsSplit.active.length}</span>
        </div>
        <div class="rb-w-entries">
          {#each boardsSplit.active as board (board.slug)}
            <ReviewBoardCard
              {board}
              {mode}
              isOpen={openedSlugs.has(board.slug)}
              onOpenBoard={handleOpenBoard}
            />
          {/each}
        </div>
      {/if}

      {#if doneCount > 0}
        <div class="rb-w-fold">
          <Button variant="row" aria-expanded={!doneFolded} onclick={() => (doneFolded = !doneFolded)} data-review-done-toggle>
            <FoldChevron />
            <span class="rb-w-fold-label">{t('cplug.reviewboard.widget.section_done', { count: doneCount })}</span>
          </Button>
        </div>
        {#if !doneFolded}
          {#each dropsSplit.reviewed as drop (drop.id)}
            {@const label = drop.body || drop.title || t('cplug.reviewboard.modal.title')}
            <div class="rb-w-row rb-w-row--done" data-review-drop-done={drop.id}>
              <div class="rb-w-row-main">
                <Button variant="row" aria-label={t('cplug.reviewboard.widget.open_drop', { title: label })} onclick={() => void handleOpenDrop(drop)}>
                  <span class="rb-w-row-inner">
                    <span class="rb-w-thumb" aria-hidden="true">
                      <Icon name={iconForDrop(drop.id)} size={16} />
                    </span>
                    <span class="rb-w-row-copy">
                      <span class="rb-w-row-title">{label}</span>
                      <span class="rb-w-row-meta">
                        <Tag tone="neutral">{t('cplug.reviewboard.widget.state_reviewed')}</Tag>
                        {#if mode === 'all' && drop.agentLabel}<span>{drop.agentLabel}</span>{/if}
                      </span>
                    </span>
                  </span>
                </Button>
              </div>
            </div>
          {/each}
          {#each boardsSplit.closed as board (board.slug)}
            {@const title = board.title ?? board.slug}
            <div class="rb-w-row rb-w-row--done" data-review-board-closed={board.slug}>
              <div class="rb-w-row-main">
                <Button variant="row" aria-label={t('cplug.reviewboard.closed.open_label', { title })} onclick={() => handleOpenBoard(board)}>
                  <span class="rb-w-row-inner">
                    <span class="rb-w-thumb" aria-hidden="true">
                      <Icon name="eye" size={16} />
                    </span>
                    <span class="rb-w-row-copy">
                      <span class="rb-w-row-title">{title}</span>
                      <span class="rb-w-row-meta">
                        <Tag tone="neutral">{t('cplug.reviewboard.state.closed')}</Tag>
                      </span>
                    </span>
                  </span>
                </Button>
              </div>
            </div>
          {/each}
        {/if}
      {/if}

      {#if reviewItemsState.failed}
        <p class="rb-w-empty" role="status" data-review-failed>{t('cplug.reviewboard.list.failed')}</p>
      {/if}
    {/if}
  </div>
</div>

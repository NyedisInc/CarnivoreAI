<script lang="ts">
  import { openModal, sessionName, sessionRow, t, type TerminalFootStripProps } from '../sdk';
  import { Button, Icon, IconButton } from '../sdk/ui';
  import ReviewItemModal from './ReviewItemModal.svelte';
  import ReviewListView from './ReviewListView.svelte';
  import {
    filterBoardsForMode,
    filterDropsForMode,
    type ReviewAgentContext,
    type ReviewDrop,
    type ReviewMode,
  } from './review-items-model';
  import {
    acquireReviewItems,
    ensureDropPreview,
    openReviewBoard,
    readStoredReviewMode,
    refreshReviewDrops,
    reviewItemsState,
    writeStoredReviewMode,
  } from './review-items-store.svelte';
  import './review-widget.css';

  let { sessionId, onVisibilityChange }: TerminalFootStripProps = $props();

  let expanded = $state(false);
  let mode = $state<ReviewMode>(readStoredReviewMode());

  const row = $derived(sessionId ? sessionRow(sessionId) : undefined);
  const projectKey = $derived(typeof row?.project_id === 'number' ? String(row.project_id) : null);
  const agent = $derived<ReviewAgentContext | null>(
    sessionId
      ? {
          sessionId,
          projectKey,
          label: sessionName(sessionId) || sessionId,
        }
      : null,
  );

  const agentBoards = $derived(filterBoardsForMode(reviewItemsState.boards, 'agent', agent).active);
  const agentDrops = $derived(filterDropsForMode(reviewItemsState.drops, 'agent', agent).pending);
  const pendingCount = $derived(agentBoards.length + agentDrops.length);
  const visible = $derived(Boolean(sessionId) && pendingCount > 0);

  const previewDrops = $derived(agentDrops.slice(0, 3));
  const previewBoards = $derived(agentBoards.slice(0, Math.max(0, 3 - previewDrops.length)));
  const firstDrop = $derived(agentDrops[0] ?? null);
  const firstBoard = $derived(agentBoards[0] ?? null);
  const leadTitle = $derived(
    firstDrop
      ? (firstDrop.body || firstDrop.title || t('cplug.reviewboard.modal.title'))
      : firstBoard
        ? (firstBoard.title ?? firstBoard.slug)
        : '',
  );

  $effect(() => acquireReviewItems(sessionId || undefined));

  $effect(() => {
    const id = sessionId;
    if (id) void refreshReviewDrops(id);
  });

  $effect(() => {
    for (const drop of previewDrops) {
      if (!reviewItemsState.previews[drop.id]) void ensureDropPreview(drop.id);
    }
  });

  $effect(() => {
    if (!visible && expanded) expanded = false;
    onVisibilityChange?.(visible);
  });

  $effect(() => {
    void sessionId;
    expanded = false;
  });

  function iconForDrop(id: string): string {
    const kind = reviewItemsState.previews[id]?.kind;
    if (kind === 'image') return 'image';
    if (kind === 'video') return 'cap-video';
    if (kind === 'link') return 'link';
    if (kind === 'file') return 'files';
    return 'eye';
  }

  function setMode(next: ReviewMode): void {
    mode = next;
    writeStoredReviewMode(next);
  }

  async function openDrop(drop: ReviewDrop): Promise<void> {
    expanded = false;
    await openModal(ReviewItemModal, { drop });
  }

  function onPrimaryPress(): void {
    if (pendingCount === 1 && !expanded) {
      if (firstDrop) {
        void openDrop(firstDrop);
        return;
      }
      if (firstBoard) {
        openReviewBoard(firstBoard);
        return;
      }
    }
    expanded = !expanded;
  }

  function onKeydown(evt: KeyboardEvent): void {
    if (evt.key === 'Escape' && expanded) {
      evt.stopPropagation();
      expanded = false;
    }
  }
</script>

{#if visible}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="rb-bar-wrap" data-review-tray-bar data-session-id={sessionId} data-expanded={expanded ? '1' : '0'} onkeydown={onKeydown}>
    {#if expanded}
      <div class="rb-bar-sheet" role="region" aria-label={t('cplug.reviewboard.traybar.sheet_label')} data-review-tray-sheet>
        <div class="rb-bar-sheet-head">
          <span class="rb-bar-sheet-title">{t('cplug.reviewboard.widget.title')}</span>
          <IconButton label={t('cplug.reviewboard.traybar.collapse')} onclick={() => (expanded = false)} data-review-tray-collapse>
            <Icon name="close" size={14} />
          </IconButton>
        </div>
        <ReviewListView {mode} {agent} onModeChange={setMode} onItemOpened={() => (expanded = false)} />
      </div>
    {/if}

    <div class="rb-bar">
      <span class="rb-bar-lead" aria-hidden="true">
        <Icon name="eye" size={15} />
      </span>

      <div class="rb-bar-thumbs">
        {#each previewDrops as drop (drop.id)}
          {@const preview = reviewItemsState.previews[drop.id]}
          {@const label = drop.body || drop.title || t('cplug.reviewboard.modal.title')}
          <Button
            variant="quiet"
            size="bare"
            aria-label={t('cplug.reviewboard.widget.open_drop', { title: label })}
            title={label}
            onclick={() => void openDrop(drop)}
            data-review-tray-thumb={drop.id}
          >
            <span class="rb-w-thumb rb-w-thumb--sm">
              {#if preview?.thumbUrl}
                <img class="rb-w-thumb-img" src={preview.thumbUrl} alt="" />
              {:else}
                <Icon name={iconForDrop(drop.id)} size={13} />
              {/if}
            </span>
          </Button>
        {/each}
        {#each previewBoards as board (board.slug)}
          {@const title = board.title ?? board.slug}
          <Button
            variant="quiet"
            size="bare"
            aria-label={t('cplug.reviewboard.closed.open_label', { title })}
            title={title}
            onclick={() => openReviewBoard(board)}
            data-review-tray-board={board.slug}
          >
            <span class="rb-w-thumb rb-w-thumb--sm">
              <Icon name="eye" size={13} />
            </span>
          </Button>
        {/each}
      </div>

      <div class="rb-bar-main">
        <Button
          variant="row"
          aria-expanded={expanded}
          onclick={onPrimaryPress}
          data-review-tray-primary
        >
          <span class="rb-bar-text">
            <span class="rb-bar-count" data-review-tray-count>
              {t('cplug.reviewboard.traybar.count', { count: pendingCount })}
            </span>
            {#if leadTitle}
              <span class="rb-bar-title">{leadTitle}</span>
            {/if}
          </span>
        </Button>
      </div>

      <IconButton
        label={t(expanded ? 'cplug.reviewboard.traybar.collapse' : 'cplug.reviewboard.traybar.expand')}
        aria-expanded={expanded}
        onclick={() => (expanded = !expanded)}
        data-review-tray-toggle
      >
        <Icon name="chevron" size={14} />
      </IconButton>
    </div>
  </div>
{/if}

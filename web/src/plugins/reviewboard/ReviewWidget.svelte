<script lang="ts">
  import { untrack } from 'svelte';
  import {
    activeTerminalSessionId,
    sessionName,
    sessionRow,
    type CellProps,
  } from '../sdk';
  import ReviewListView from './ReviewListView.svelte';
  import type { ReviewAgentContext, ReviewMode } from './review-items-model';
  import {
    acquireReviewItems,
    readStoredReviewMode,
    refreshReviewDrops,
    writeStoredReviewMode,
  } from './review-items-store.svelte';

  let props: Partial<CellProps> = $props();

  const initialOption = untrack(() => props.options?.['reviewMode']);
  let mode = $state<ReviewMode>(
    initialOption === 'all' || initialOption === 'agent' ? initialOption : readStoredReviewMode(),
  );

  $effect(() => {
    const opt = props.options?.['reviewMode'];
    if (opt === 'all' || opt === 'agent') mode = opt;
  });

  const sessionId = $derived((props.scope?.sessionId ?? activeTerminalSessionId() ?? '').trim());
  const row = $derived(sessionId ? sessionRow(sessionId) : undefined);
  const projectId = $derived(
    typeof props.scope?.projectId === 'number'
      ? props.scope.projectId
      : typeof row?.project_id === 'number'
        ? row.project_id
        : null,
  );
  const agent = $derived<ReviewAgentContext | null>(
    sessionId
      ? {
          sessionId,
          projectKey: projectId !== null ? String(projectId) : null,
          label: sessionName(sessionId) || sessionId,
        }
      : null,
  );

  $effect(() => acquireReviewItems(sessionId || undefined));

  $effect(() => {
    const id = sessionId;
    if (id) void refreshReviewDrops(id);
  });

  function setMode(next: ReviewMode): void {
    mode = next;
    writeStoredReviewMode(next);
    props.onOption?.('reviewMode', next);
  }
</script>

<div class="rb-w-host" data-review-widget data-session-id={sessionId || undefined}>
  <ReviewListView {mode} {agent} onModeChange={setMode} />
</div>

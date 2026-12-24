<script lang="ts">
  /* the Task Manager */
  import { getContext, tick } from 'svelte';
  import { Button, Checkbox, IconButton } from '../../sdk/ui';
  import { openTaskLargeView, t } from '../../sdk';
  import { mdPlain } from '../task-manager-markdown';
  import { tickItem } from '../task-manager-tick-confirm.svelte';
  import { placeOf } from '../tick-place';
  import { reopenTask, retractionNotice, undoTask } from '../task-manager-design/closed-actions';
  import { PEEK_CONTEXT, type PeekContext } from './peek-context';
  import { closeActivePeek } from './peek-active';
  import type { PeekItem } from './peek-feed.svelte';

  let { item, closed, showLarge = true }: { item: PeekItem; closed: boolean; showLarge?: boolean } = $props();

  const place = placeOf();
  const peek = getContext<PeekContext | undefined>(PEEK_CONTEXT);
  const title = $derived(mdPlain(item.title || item.text));
  let pending = $state(false);
  let inFlight = false;
  let line = $state('');
  const canUndo = $derived(closed && item.closure?.outcome === 'completed' && item.closure.can_undo === true);

  $effect(() => { void item.state; pending = false; });

  async function close(): Promise<void> {
    if (inFlight) return;
    inFlight = true;
    pending = true;
    try {
      await tick();
      if (await tickItem(item, true, place)) peek?.reread();
      else pending = false;
    } finally { inFlight = false; }
  }

  async function reopen(): Promise<void> {
    if (inFlight) return;
    inFlight = true;
    pending = true;
    try {
      await tick();
      if (await reopenTask(item)) peek?.reread();
      else pending = false;
    } finally { inFlight = false; }
  }

  async function undo(): Promise<void> {
    if (inFlight) return;
    inFlight = true;
    line = '';
    try {
      const out = await undoTask(item);
      if ('refused' in out) { line = out.refused; return; }
      line = retractionNotice(out.delivery);
      peek?.reread();
    } finally { inFlight = false; }
  }

  function openLarge(): void {
    closeActivePeek();
    void openTaskLargeView(item.list, item.id);
  }
</script>

<span class="pk" data-task-manager-peek-keys>
  <span class="pk-check">
    {#if closed}
      <Checkbox aria-label={t('opscenter.cell.task_manager_closed.reopen_named', { title })} checked={!pending} onchange={() => void reopen()} data-task-manager-peek-reopen={item.id} />
    {:else}
      <Checkbox aria-label={t('opscenter.cell.task_manager_tasks.close_named', { title })} checked={pending} onchange={() => void close()} data-task-manager-peek-tick={item.id} />
    {/if}
  </span>
  <span class="pk-end">
    {#if canUndo}<Button size="sm" aria-label={t('opscenter.cell.task_manager_closed.undo_named', { title })} data-task-manager-peek-undo={item.id} onclick={() => void undo()}>{t('opscenter.cell.task_manager_closed.undo')}</Button>{/if}
    {#if showLarge}<IconButton variant="quiet" icon="expand" iconSize={14} label={t('cplug.taskmanager.large.open')} tooltip={t('cplug.taskmanager.large.open_tip')} data-task-manager-peek-large={item.id} onclick={openLarge} />{/if}
  </span>
  {#if line}<p class="pk-line" role="status" data-task-manager-peek-undo-line>{line}</p>{/if}
</span>

<style>
  @layer components {
    .pk { display: contents; }
    .pk-check { grid-column: 1; grid-row: 1; display: flex; align-items: center; }
    .pk-end { display: flex; grid-column: 3; grid-row: 1; gap: var(--oc-space-2); align-items: center; }

    .pk-line {
      grid-column: 1 / -1;
      grid-row: 2;
      margin: 0;
      color: var(--oc-text-muted);
      font-family: var(--font-mono);
      font-size: var(--oc-fs-label);
    }
  }
</style>

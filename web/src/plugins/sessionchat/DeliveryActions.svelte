<script lang="ts">
  /* there is nothing */
  import { Button } from '../sdk/ui';
  import { t } from '../sdk';
  import { actionLabelKey, deliveryMark, isAsking, reasonWords, rowActions } from './delivery';
  import { waitingSince } from './format';
  import type { RowAction } from './api';
  import type { ChatRow } from './types';

  let { row, error = '', onAction }: { row: ChatRow; error?: string; onAction: (action: RowAction) => void } = $props();

  const mark = $derived(deliveryMark(row));
  const sinceSeconds = $derived(Number(row.created_at));
  const reason = $derived(isAsking(row) ? t('cplug.sessionchat.wait.asking', { time: Number.isFinite(sinceSeconds) ? waitingSince(sinceSeconds) : '' })
    : mark.showsReason ? reasonWords(row.reason, t) : null);
  const actions = $derived(rowActions(row));
</script>

{#if reason || actions.length > 0}
  <div class="sc-acts" data-tone={mark.tone} data-sc-acts>
    {#if reason}<span class="sc-acts-reason">{reason}</span>{/if}
    {#each actions as action (action)}
      <Button size="sm" variant={action === 'send-it' || action === 'send-now' ? 'confirm' : 'secondary'} onclick={() => onAction(action)}>{t(actionLabelKey(action))}</Button>
    {/each}
  </div>
{/if}
{#if error}<div class="sc-mark-error" role="alert" data-sc-row-error>{error}</div>{/if}

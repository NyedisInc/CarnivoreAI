<script lang="ts">
  import { Icon, IconButton } from '../sdk/ui';
  import { t } from '../sdk';
  import { deliveryMark } from './delivery';
  import type { ChatRow } from './types';

  let { row, onAnswer }: { row: ChatRow; onAnswer?: () => void } = $props();

  const mark = $derived(deliveryMark(row));
  const words = $derived(t(mark.labelKey));
</script>

<span class="sc-mark" data-sc-mark={row.state} data-tone={mark.tone} title={words}>
  <span class="sc-mark-glyph" aria-hidden="true">
    {#if mark.glyph === 'clock'}<Icon name="clock" size={12} />
    {:else if mark.glyph === 'warn'}<Icon name="alert-triangle" size={12} />
    {:else}<span class="sc-ticks"><Icon name="check" size={12} />{#if mark.glyph === 'ticks'}<Icon name="check" size={12} />{/if}</span>{/if}
  </span>
  <span class={mark.tone === 'ok' ? 'oc-visually-hidden' : 'sc-mark-words'}>{words}</span>
</span>
{#if row.state === 'answered' && onAnswer}
  <span class="sc-keys sc-keys--one" data-btn-density="frame">
    <IconButton variant="quiet" icon="to-bottom" iconSize={14} label={t('cplug.sessionchat.action.go_to_answer')} tooltip={t('cplug.sessionchat.action.go_to_answer_tip')} onclick={onAnswer} />
  </span>
{/if}

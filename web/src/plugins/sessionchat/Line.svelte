<script lang="ts">
  import { t } from '../sdk';
  import { Icon } from '../sdk/ui';
  import { agentEndWordKey } from './agent-end-word';
  import type { ChatItem } from './types';

  type LineItem = Exclude<ChatItem, { kind: 'message' | 'tools' }>;
  let { item }: { item: LineItem } = $props();

  const taskWords = $derived.by((): string => {
    if (item.kind === 'agent') {
      const named = item.agentType !== '';
      if (item.phase === 'start') return named ? t('cplug.sessionchat.agent.start', { type: item.agentType }) : t('cplug.sessionchat.agent.start_unnamed');
      const wordKey = agentEndWordKey(item.status);
      if (wordKey === null) return named ? t('cplug.sessionchat.agent.ended', { type: item.agentType }) : t('cplug.sessionchat.agent.ended_unnamed');
      const status = t(wordKey);
      return named ? t('cplug.sessionchat.agent.end', { type: item.agentType, status }) : t('cplug.sessionchat.agent.end_unnamed', { status });
    }
    if (item.kind === 'background') {
      if (item.phase === 'start') return t('cplug.sessionchat.background.start', { kind: item.bgKind });
      return item.status ? t('cplug.sessionchat.background.end', { kind: item.bgKind, status: item.status }) : t('cplug.sessionchat.background.ended', { kind: item.bgKind });
    }
    return '';
  });
  const dividerWords = $derived(
    item.kind !== 'divider' ? ''
      : item.what === 'compaction' && item.detail ? t('cplug.sessionchat.divider.compaction_detail', { detail: item.detail })
      : t(`cplug.sessionchat.divider.${item.what}`),
  );
</script>

{#if item.kind === 'divider'}
  <div class="sc-dv" role="separator" data-sc-line="divider" data-what={item.what}>{dividerWords}</div>
{:else if item.kind === 'notice'}
  <div class="sc-ln" data-sc-line="notice" data-fam="bad"><span class="sc-ln-ic"><Icon name="alert-triangle" size={14} /></span><span class="sc-ln-text">{t(`cplug.sessionchat.notice.${item.what}`)}</span></div>
{:else}
  <div class="sc-ln" data-sc-line={item.kind} data-phase={item.phase} data-fam="hand"><span class="sc-ln-ic"><Icon name={item.kind === 'agent' ? 'bot' : 'plug'} size={14} /></span><span class="sc-ln-text">{taskWords}</span></div>
{/if}

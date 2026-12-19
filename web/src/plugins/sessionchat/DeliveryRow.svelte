<script lang="ts">
  /* the Task Manager */
  import { Icon, IconButton } from '../sdk/ui';
  import { cplugRow, openTaskManagerItem, t } from '../sdk';
  import type { Delivery, DeliveryKind } from './deliveries';
  import { clock } from './format';
  import { itemTitles } from './item-titles.svelte';

  let { delivery, time, read, near = true }: { delivery: Delivery; time: number | null; read: 'ready' | 'loading' | 'failed' | 'withheld'; near?: boolean } = $props();

  const ICONS: Readonly<Record<DeliveryKind, string>> = {
    task_manager: 'list', peer: 'arrow-in', channel: 'arrow-in', swarm: 'users', messaging: 'arrow-in', task: 'bot', system: 'status-info', other: 'status-info',
    summary: 'status-info', reminder: 'status-info', skill: 'status-info', command: 'terminal', output: 'terminal', interrupt: 'alert-triangle', hidden: 'status-info',
  };

  function sentenceOf(d: Delivery, title: string | null): string {
    if (d.what === null) return '';
    const key = d.what === 'replied' ? (title ? 'replied_on' : 'replied') : d.what === 'scheduled' ? (title ? 'scheduled_on' : 'scheduled')
      : d.what === 'changed' && d.itemId !== null ? (title ? 'changed_on' : 'changed_item') : d.what;
    return t(`cplug.sessionchat.delivery.what_${key}`, { title: title ?? '' });
  }

  const uid = $props.id();
  let open = $state(false);
  let refused = $state('');
  const title = $derived(
    delivery.kind === 'peer' ? (delivery.from ? t('cplug.sessionchat.delivery.from', { name: delivery.from }) : t('cplug.sessionchat.delivery.peer'))
      : delivery.kind === 'channel' && delivery.from ? delivery.from
      : delivery.kind === 'command' && delivery.from ? delivery.from
      : delivery.kind === 'skill' && delivery.from ? t('cplug.sessionchat.delivery.skill_named', { name: delivery.from })
      : t(`cplug.sessionchat.delivery.${delivery.kind}`),
  );
  const taskManagerOn = $derived(cplugRow('taskmanager')?.enabled === true);
  const wantsRead = $derived(taskManagerOn && delivery.kind === 'task_manager' && delivery.itemId !== null && delivery.named === null);
  $effect(() => {
    if (near && wantsRead && delivery.itemId !== null) itemTitles.want(delivery.itemId);
  });
  const sentence = $derived(sentenceOf(delivery, delivery.named ?? (wantsRead ? itemTitles.title(delivery.itemId) : null)));
  const firstLine = $derived(delivery.body.split('\n')[0] ?? '');
  const expandable = $derived(delivery.body !== '');
  const canOpen = $derived(delivery.itemId !== null && delivery.listKey !== null);

  /* the Task Manager */
  async function openItem(): Promise<void> {
    refused = (await openTaskManagerItem(delivery.listKey!, delivery.itemId!)) ?? '';
  }
</script>

<div class="sc-dlv" data-sc-line="delivery" data-kind={delivery.kind}>
  <div class="sc-dlv-row">
    <span class="sc-dlv-ic" title={title}><Icon name={ICONS[delivery.kind]} size={14} /></span>
    <span class="sc-dlv-title" data-sc-dlv-title>{title}</span>
    <span class="sc-dlv-text" data-sc-dlv-what={sentence ? '' : undefined} data-sc-dlv-body={sentence ? undefined : ''}>{#if sentence}{sentence}{:else}{firstLine}{/if}</span>
    {#if time !== null}<time class="sc-dlv-time">{clock(time)}</time>{/if}
    <span class="sc-keys" data-btn-density="frame">
      {#if canOpen}<IconButton variant="quiet" icon="external" iconSize={14} label={t('cplug.sessionchat.delivery.open')} tooltip={t('cplug.sessionchat.delivery.open_tip')} onclick={() => void openItem()} />{:else}<i></i>{/if}
      {#if expandable}<IconButton variant="quiet" icon={open ? 'chevron-up' : 'chevron-down'} iconSize={14} label={open ? t('cplug.sessionchat.delivery.less') : t('cplug.sessionchat.delivery.more')}
        aria-expanded={open} aria-controls="{uid}-more" onclick={() => { open = !open; }} />{:else}<i></i>{/if}
    </span>
  </div>
  {#if refused}<div class="sc-dlv-note">{refused}</div>{/if}
  {#if open}<div class="sc-dlv-more" id="{uid}-more" data-sc-dlv-more>{delivery.body}</div>
  {:else if read !== 'ready' && delivery.what === null && delivery.kind !== 'hidden'}
    <div class="sc-dlv-note">{t(`cplug.sessionchat.body.${read}`)}</div>
  {/if}
</div>

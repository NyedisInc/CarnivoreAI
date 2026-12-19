<script lang="ts">
  /* could not be read */
  import { onMount } from 'svelte';
  import { ChatBubble, Markdown } from '../sdk/ui';
  import { Button } from '../sdk/ui';
  import { t, visibilityObserver } from '../sdk';
  import DeliveryActions from './DeliveryActions.svelte';
  import DeliveryMark from './DeliveryMark.svelte';
  import DeliveryRow from './DeliveryRow.svelte';
  import { OVERSIZE, pastedPeer, readDelivery, unrecordedDelivery, wrapperDelivery } from './deliveries';
  import { clock } from './format';
  import type { ChatItem } from './types';
  import type { ChatView } from './chat-view';

  type MessageItem = Extract<ChatItem, { kind: 'message' }>;
  let { item, store, onAnswer }: { item: MessageItem; store: ChatView; onAnswer?: (rowId: string) => void } = $props();

  const owner = $derived(item.side === 'owner');
  const entry = $derived(item.eventId !== null && item.row === null ? store.bodies.get(item.eventId) : undefined);
  const text = $derived(item.row ? item.row.body : entry?.status === 'ready' ? entry.text : '');
  const label = $derived(item.origin ? t(`cplug.sessionchat.origin.${item.origin}`) : null);
  const NEAR_PX = 600;
  let node = $state<HTMLDivElement | undefined>();
  let near = $state(visibilityObserver() === undefined);

  onMount(() => {
    const Seen = visibilityObserver();
    if (!node || !Seen) return;
    const seen = new Seen((hits) => { near = hits.some((hit) => hit.isIntersecting); }, { root: node.closest('[data-sc-log]'), rootMargin: `${NEAR_PX}px 0px` });
    seen.observe(node);
    return () => seen.disconnect();
  });
  $effect(() => {
    if (near && store.shown && item.eventId !== null && item.row === null) store.wantBody(item.eventId);
  });

  const delivery = $derived(
    item.side === 'owner' && item.row === null && entry?.peer ? pastedPeer(entry.peer, text)
      : item.side === 'delivery' && item.origin === OVERSIZE ? { ...readDelivery(OVERSIZE, ''), body: t('cplug.sessionchat.delivery.oversize') }
      : item.side === 'delivery' ? readDelivery(item.origin ?? 'other', text)
      : item.side === 'owner' && item.untyped ? wrapperDelivery(text)
      : item.side === 'owner' && item.unrecorded ? unrecordedDelivery(text) : null,
  );
  const readState = $derived(entry?.withheld ? 'withheld' : entry?.status === 'ready' ? 'ready' : entry?.status === 'failed' ? 'failed' : 'loading');

  const tone = $derived(owner ? 'var(--oc-orange)' : 'var(--oc-cyan)');
</script>

<div class="sc-msg" data-side={delivery ? 'delivery' : item.side} data-sc-key={item.key} hidden={delivery?.kind === 'hidden'} bind:this={node}>
  {#if delivery}
    <DeliveryRow {delivery} time={item.time} read={readState} near={near && store.shown} />
  {:else}
  <ChatBubble kind={item.side} layout="thread" header={false} {tone} {owner} cls={owner ? 'sc-me' : 'sc-cl'}>
    {#snippet body()}
      <div class="hb-body sc-text" data-hb-body>
        
        <span class="oc-visually-hidden">{t(owner ? 'cplug.sessionchat.who.owner' : 'cplug.sessionchat.who.claude')}: </span>{#if text}{#if owner}{text}{:else}<Markdown {text} />{/if}{#if entry?.cut}<span class="sc-cut">{t('cplug.sessionchat.body.cut')}</span>{/if}{:else if entry?.withheld}<span class="sc-quiet">{t('cplug.sessionchat.body.withheld')}</span>{:else if entry?.status === 'ready'}<span class="sc-quiet">{t('cplug.sessionchat.body.empty')}</span>{:else if entry?.status === 'failed'}<span class="sc-quiet">{t('cplug.sessionchat.body.failed')}</span>{:else}<span class="sc-quiet">{t('cplug.sessionchat.body.loading')}</span>{/if}<span class="sc-meta">
          {#if label}<span class="sc-orig">{label}</span>{/if}
          {#if item.row}<DeliveryMark row={item.row} onAnswer={onAnswer ? () => onAnswer(item.row!.id) : undefined} />{/if}
          {#if item.time !== null}<time datetime={new Date(item.time * 1000).toISOString()}>{clock(item.time)}</time>{/if}
        </span>
      </div>
    {/snippet}
  </ChatBubble>
  {/if}
  {#if item.row}
    <DeliveryActions row={item.row} error={store.rowErrors[item.row.id] ?? ''} onAction={(action) => void store.act(item.row!.id, action)} />
  {:else if entry?.status === 'failed'}
    <div class="sc-acts"><Button size="sm" onclick={() => store.bodies.retryFailed()}>{t('cplug.sessionchat.body.retry')}</Button></div>
  {/if}
</div>

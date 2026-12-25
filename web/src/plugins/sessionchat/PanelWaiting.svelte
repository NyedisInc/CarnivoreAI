
<script lang="ts">
  import { onDestroy } from 'svelte';
  import { Button } from '../sdk/ui';
  import { cplugRow, t } from '../sdk';
  import DeliveryActions from './DeliveryActions.svelte';
  import { pageFeed, isRowsTopic } from './feed';
  import { droppedTexts, releaseDropped, WaitingRows } from './panel-waiting.svelte';
  import { copyToClipboard } from '../sdk/copy-text';
  import type { RowAction } from './api';
  import './delivery-line.css';
  import './chat.css';
  import './panel-waiting.css';

  let { sessionUuid }: { sessionUuid: string } = $props();

  const on = $derived(cplugRow('sessionchat')?.enabled === true);
  // svelte-ignore state_referenced_locally
  const store = new WaitingRows(sessionUuid);
  onDestroy(() => store.dispose());
  const dropped = $derived(droppedTexts(sessionUuid));
  let copyState = $state<Record<string, 'copied' | 'failed'>>({});

  $effect(() => {
    if (!on) return;
    void store.load();
    const feed = pageFeed();
    const stopTopics = feed.onTopics((topics) => {
      if (topics.some((topic) => isRowsTopic(topic, sessionUuid))) void store.load();
    });
    const stopFallback = feed.fallback(() => void store.load());
    return () => {
      stopTopics();
      stopFallback();
    };
  });

  function act(id: string, action: RowAction): void {
    if (action === 'send-now' || action === 'drop') void store.act(id, action);
  }

  async function copy(id: string, text: string): Promise<void> {
    copyState = { ...copyState, [id]: (await copyToClipboard(text)) ? 'copied' : 'failed' };
  }
</script>

{#if on && (store.rows.length > 0 || dropped.length > 0 || store.loadFailed)}
  <section class="sp-pn-sec sc-pn-wait" id="sp-pn-waiting" data-sc-panel-waiting>
    <h3 class="pl-label">{t('cplug.sessionchat.panel.waiting')}</h3>
    {#if store.rows.length > 0}
      <p class="sp-pn-note">{t('cplug.sessionchat.panel.waiting_note')}</p>
    {/if}
    {#if store.loadFailed}
      <p class="sp-pn-note" role="alert" data-sc-wait-read-failed>{t('cplug.sessionchat.panel.read_failed')}</p>
      <div class="sc-pn-dropped-keys">
        <Button size="sm" variant="secondary" onclick={() => void store.load()}>{t('cplug.sessionchat.panel.retry')}</Button>
      </div>
    {/if}
    {#each store.rows as row (row.id)}
      <div class="sc-pn-msg" data-sc-wait-row={row.id}>
        <pre class="sc-pn-text" data-sc-wait-text>{row.body}</pre>
        <DeliveryActions {row} error={store.errors[row.id] ?? ''} onAction={(action) => act(row.id, action)} />
      </div>
    {/each}
    {#each dropped as kept (kept.id)}
      <div class="sc-pn-dropped" data-sc-dropped={kept.id}>
        <span>{t('cplug.sessionchat.panel.dropped')}</span>
        <pre class="sc-pn-text" data-sc-dropped-text>{kept.text}</pre>
        <div class="sc-pn-dropped-keys">
          <Button size="sm" variant="secondary" onclick={() => void copy(kept.id, kept.text)}>{t('cplug.sessionchat.panel.copy')}</Button>
          <Button size="sm" variant="secondary" onclick={() => releaseDropped(sessionUuid, kept.id)}>{t('cplug.sessionchat.panel.done')}</Button>
          {#if copyState[kept.id] === 'copied'}<span role="status">{t('cplug.sessionchat.panel.copied')}</span>{/if}
          {#if copyState[kept.id] === 'failed'}<span role="alert">{t('cplug.sessionchat.panel.copy_failed')}</span>{/if}
        </div>
      </div>
    {/each}
  </section>
{/if}

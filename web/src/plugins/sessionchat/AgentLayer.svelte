<script lang="ts">
  import { onDestroy, onMount, untrack } from 'svelte';
  import { t } from '../sdk';
  import { Button, Icon, IconButton, State } from '../sdk/ui';
  import { AgentChatStore } from './agent-store.svelte';
  import { type AgentNav, type AgentRef, agentSeconds, provideAgentNav } from './agent-ref.svelte';
  import Conversation from './Conversation.svelte';
  import { stepTime } from './format';
  import { provideOpened } from './open-context';
  import { OpenState } from './open-state';
  import { chatDeps } from './registry.svelte';
  import type { ChatLevel } from './types';

  let { ref, nav, level, jump = 0, top, visible = true }: { ref: AgentRef; nav: AgentNav; level: ChatLevel; jump?: number; top: boolean; visible?: boolean } = $props();

  const mine: AgentRef = untrack(() => ref);
  const store = new AgentChatStore(mine.parent.session, chatDeps(), mine);
  const viewer = store.addViewer();
  store.start();
  provideOpened(new OpenState());
  provideAgentNav(nav);
  onDestroy(() => {
    viewer.release();
    store.dispose();
  });

  let backKey = $state<HTMLElement | null>(null);
  onMount(() => backKey?.focus());
  $effect(() => {
    if (store.phase === 'blocked') untrack(() => nav.clear());
  });

  let atLatest = $state(true);
  let jumpNow = $state(0);
  $effect(() => viewer.setVisible(visible));

  const progress = $derived(mine.parent.stepProgress(mine.stepId));
  const status = $derived(store.status);
  const time = $derived(status === 'running' ? '' : stepTime(agentSeconds(progress, mine.parent.events, mine.agentId, { events: store.events, complete: !store.hasOlder })));
  const empty = $derived(store.phase === 'ready' && store.events.length === 0);
</script>

<section class="sc-agent" data-sc-agent data-sc-agent-id={mine.agentId} data-covered={top ? undefined : ''} inert={!top} aria-label={t('cplug.sessionchat.agent.view')}>
  <header class="sc-agent-bar" data-sc-agent-bar>
    <IconButton variant="quiet" icon="arrow-left" iconSize={14} label={t('cplug.sessionchat.agent.back')} tooltip={t('cplug.sessionchat.agent.back_tip')} data-sc-agent-back bind:element={backKey} onclick={() => nav.back()} />
    <span class="sc-agent-ic"><Icon name="bot" size={14} /></span>
    <span class="sc-agent-title" data-sc-agent-title>{mine.title || t('cplug.sessionchat.agent.untitled')}</span>
    {#if !atLatest}<Button size="sm" onclick={() => { if (store.capped) void store.load(); jumpNow += 1; }}>{t('cplug.sessionchat.latest')}</Button>{/if}
    <span class="sc-agent-status" data-sc-agent-status={status} data-status={status}>
      {#if status === 'running'}<Icon name="status-working" size={12} />{:else if status === 'failed'}<Icon name="alert-triangle" size={12} />{:else if status === 'stopped'}<Icon name="pause" size={12} />{/if}
      {t(`cplug.sessionchat.agent.status_${status}`)}
    </span>
    {#if time}<span class="sc-agent-time">{time}</span>{/if}
  </header>
  {#if store.phase === 'loading'}
    <State kind="loading" inline title={t('cplug.sessionchat.state.loading')} />
  {:else if store.phase === 'error' || store.phase === 'blocked'}
    <State kind="error" title={t('cplug.sessionchat.state.failed')} hint={store.error} actionLabel={t('cplug.sessionchat.state.retry')} onAction={() => void store.load()} />
  {:else}
    {#if empty}<State inline title={t('cplug.sessionchat.state.empty')} />{/if}
    <Conversation {store} {level} jump={jump + jumpNow} bind:atLatest waits={false} noteCovers />
    {#if store.capped}
      <div class="sc-hint" role="status" data-sc-detached>
        <span>{t('cplug.sessionchat.state.not_latest')}</span>
        <Button size="sm" onclick={() => void store.load()}>{t('cplug.sessionchat.state.go_latest')}</Button>
      </div>
    {/if}
  {/if}
  <div class="sc-agent-note" data-sc-agent-note>{t('cplug.sessionchat.agent.no_message')}</div>
</section>

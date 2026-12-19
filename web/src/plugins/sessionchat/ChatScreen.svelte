<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { Button, State } from '../sdk/ui';
  import { t } from '../sdk';
  import Composer from './Composer.svelte';
  import Conversation from './Conversation.svelte';
  import type { ChatLevel } from './types';
  import { AgentNav, provideAgentNav } from './agent-ref.svelte';
  import AgentLayer from './AgentLayer.svelte';
  import { OpenState } from './open-state';
  import { provideOpened } from './open-context';
  import './delivery-line.css';
  import './chat.css';
  import './ask.css';
  import './work.css';
  import './agent.css';
  import type { ChatStore } from './store.svelte';

  let { store, level, jump = 0, atLatest = $bindable(true), asking = $bindable(false), onTerminal, noteCovers = false, computer = '', sessionName = null, opened = new OpenState(), agents = new AgentNav() }: {
    store: ChatStore; level: ChatLevel; jump?: number; atLatest?: boolean; asking?: boolean; onTerminal?: () => void; noteCovers?: boolean;
    computer?: string; sessionName?: string | null; opened?: OpenState; agents?: AgentNav;
  } = $props();

  provideOpened(untrack(() => opened));
  provideAgentNav(untrack(() => agents));
  $effect(() => {
    const session = store.session;
    untrack(() => agents.follow(session));
  });
  $effect(() => {
    if (store.phase === 'blocked') untrack(() => agents.clear());
  });
  let layersEl = $state<HTMLElement | null>(null);
  let lastDepth = untrack(() => agents.depth);
  $effect(() => {
    const depth = agents.depth;
    untrack(() => {
      const closed = depth < lastDepth;
      lastDepth = depth;
      if (closed) void tick().then(() => restoreFocus());
    });
  });
  let mainAtLatest = $state(true);
  $effect(() => { atLatest = agents.depth > 0 ? true : mainAtLatest; });

  $effect(() => {
    const conv = store.listingConversation;
    untrack(() => store.noteListingConversation(conv));
  });

  $effect(() => {
    const uuid = store.listingUuid;
    untrack(() => store.noteListingUuid(uuid));
  });

  let jumped = jump;
  $effect(() => {
    if (jump === jumped) return;
    jumped = jump;
    untrack(() => { if (store.capped) void store.load(); });
  });

  function restoreFocus(): void {
    const back = agents.takeReturn();
    if (back === null) return;
    const line = [...(layersEl?.querySelectorAll<HTMLElement>('[data-sc-step-id]') ?? [])].find((one) => one.dataset['scStepId'] === back.stepId);
    (back.opener?.isConnected ? back.opener : line?.querySelector<HTMLElement>('[data-sc-toggle]'))?.focus({ preventScroll: true });
  }

  const empty = $derived(store.phase === 'ready' && store.events.length === 0 && store.rows.length === 0);
  const blockWords = $derived.by((): string => {
    if (store.block === 'off') return t('cplug.sessionchat.state.off');
    if (store.block === 'codex') return t('cplug.sessionchat.state.codex');
    if (store.block === 'remote') return computer ? t('cplug.sessionchat.state.remote', { computer }) : t('cplug.sessionchat.state.remote_unnamed');
    return t('cplug.sessionchat.state.unavailable');
  });
</script>

<div class="sc" data-session-chat data-sc-session={sessionName ?? undefined} data-sc-phase={store.phase} data-sc-block={store.block ?? undefined}>
  {#if store.phase === 'loading'}
    <State kind="loading" inline title={t('cplug.sessionchat.state.loading')} />
  {:else if store.phase === 'error'}
    <State kind="error" title={t('cplug.sessionchat.state.failed')} hint={store.error} actionLabel={t('cplug.sessionchat.state.retry')} onAction={() => void store.load()} />
  {:else if store.phase === 'blocked'}
    <State kind={store.block === 'off' ? 'warn' : 'empty'} title={blockWords} />
    {#if store.block === 'codex'}<Composer {store} readOnly="codex" {sessionName} />{/if}
  {:else}
    <div class="sc-layers" bind:this={layersEl}>
      <div class="sc-layer" data-sc-layer="main" data-covered={agents.depth > 0 ? '' : undefined} inert={agents.depth > 0}>
        {#if empty}<State inline title={t('cplug.sessionchat.state.empty')} />{/if}
        <Conversation {store} {level} {jump} bind:atLatest={mainAtLatest} bind:asking {onTerminal} {noteCovers} />
        {#if store.error}
          <div class="sc-hint sc-hint--bad" role="alert" data-sc-refresh-error>
            <span>{t('cplug.sessionchat.state.refresh_failed', { reason: store.error })}</span>
            <Button size="sm" onclick={() => void store.load()}>{t('cplug.sessionchat.state.retry')}</Button>
          </div>
        {/if}
        {#if store.capped}
          <div class="sc-hint" role="status" data-sc-detached>
            <span>{t('cplug.sessionchat.state.not_latest')}</span>
            <Button size="sm" onclick={() => void store.load()}>{t('cplug.sessionchat.state.go_latest')}</Button>
          </div>
        {/if}
        <Composer {store} {sessionName} asking={asking || store.live === 'waiting'} />
      </div>
      {#each agents.stack as ref, at (ref.key)}
        <AgentLayer {ref} nav={agents} {level} {jump} top={at === agents.depth - 1} visible={store.shown} />
      {/each}
    </div>
  {/if}
</div>

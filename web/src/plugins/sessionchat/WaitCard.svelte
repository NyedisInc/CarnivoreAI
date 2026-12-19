<script lang="ts">
  /* a changed ask starts clean could not be read */
  import { Icon, IconButton, ApprovalCard, AskForm } from '../sdk/ui';
  import { createdMs, t } from '../sdk';
  import type { ApprovalItem } from '../sdk';
  import { clock } from './format';
  import { ASK_ACTIVATION_DELAY_MS, cardKey, reviewLines, withoutSquashed, type WaitKind } from './wait-card';

  let { item = null, kind = 'words', onTerminal }: { item?: ApprovalItem | null; kind?: WaitKind; onTerminal?: () => void } = $props();

  let frame = $state<HTMLElement | undefined>();
  const raised = $derived(item ? createdMs(item) : null);
  const review = $derived(item ? reviewLines(item) : []);
  const jump = (): void => onTerminal?.();

  let inside = false;
  const entered = (): void => { inside = true; };
  const left = (event: FocusEvent): void => {
    if ((event.target as Node).isConnected) inside = false;
  };

  $effect(() => {
    const root = frame;
    const log = root?.closest<HTMLElement>('[data-sc-log]') ?? null;
    return () => {
      if (!root || !inside) return;
      const active = document.activeElement;
      if (active && active !== document.body && !root.contains(active)) return;
      log?.focus({ preventScroll: true });
    };
  });

  let shownKey: string | null = null;
  let shownAt = 0;
  let started = false;
  $effect(() => {
    const key = item ? cardKey(item) : null;
    if (key === shownKey) return;
    shownAt = shownKey !== null && key !== null ? Date.now() : 0;
    started = false;
    shownKey = key;
  });
  const began = (): void => { started = true; };
  const guard = (event: Event): void => {
    if (started && Date.now() - shownAt >= ASK_ACTIVATION_DELAY_MS) return;
    if (shownAt === 0) return;
    event.stopPropagation();
    event.preventDefault();
  };
</script>

{#if item && kind !== 'words'}
  <div class="sc-ask" bind:this={frame} onfocusin={entered} onfocusout={left} data-sc-ask={kind} data-sc-ask-id={item.id}>
    <div class="sc-ask-head">
      <Icon name="status-question" size={14} />
      <span class="sc-ask-cap" role="status">{t('cplug.sessionchat.ask.waiting')}</span>
      {#if onTerminal}<IconButton label={t('cplug.sessionchat.ask.terminal')} icon="terminal" iconSize={14} data-sc-ask-terminal onclick={onTerminal} />{/if}
      {#if raised !== null}<time class="sc-ask-time" datetime={new Date(raised).toISOString()}>{clock(raised / 1000)}</time>{/if}
    </div>
    
    <div class="sc-ask-body" aria-live="off" onpointerdowncapture={began} onkeydowncapture={began} onclickcapture={guard}>
      {#key cardKey(item)}
        {#if kind === 'ask'}<AskForm {item} onJump={jump} showJump={false} bare />
        {:else}
          {#if review.length}
            <ul class="sc-review" data-sc-review>{#each review as line, i (i)}<li>{line}</li>{/each}</ul>
          {/if}
          <ApprovalCard item={withoutSquashed(item, review)} onJump={jump} showJump={false} detailsOpen bare />
        {/if}
      {/key}
    </div>
  </div>
{:else}
  <div class="sc-wait" data-sc-wait role="status">
    <span>{t('cplug.sessionchat.state.waiting')}</span>
    {#if onTerminal}<IconButton label={t('cplug.sessionchat.ask.terminal')} icon="terminal" iconSize={14} data-sc-ask-terminal onclick={onTerminal} />{/if}
  </div>
{/if}

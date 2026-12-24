<script lang="ts">
  import { t } from '../sdk';
  import { buttonAttrs } from '../sdk/ui';
  import { waitLine, waitedOnBy } from './task-manager-wait';
  import { isOnScreen, jumpToParent } from './task-manager-fork.svelte';
  import type { HuddleItem } from './huddle-model';

  let { item, watchedOnly = false }: { item: HuddleItem; watchedOnly?: boolean } = $props();

  const words = $derived({ t, due: { today: t('cplug.taskmanager.schedule.today'), tomorrow: t('cplug.taskmanager.schedule.tomorrow') } });
  const line = $derived(waitLine(item, new Date(), words));
  const watched = $derived(waitedOnBy(item.waited_on_by, words));
</script>

{#if line.on && !watchedOnly}
  <p class="tkm-wait" data-task-manager-wait={item.id} title={t(line.hold ? 'cplug.taskmanager.wait.forks_tip' : 'cplug.taskmanager.wait.tip')}>
    <span class="tkm-wait-on">{line.on}</span>
    {#if line.next}
      {#if line.target !== null && isOnScreen(line.target)}
        {@const target = line.target}
        <button type="button" class="tkm-wait-link" {...buttonAttrs('quiet', 'bare')} data-task-manager-wait-next-open={item.id} onclick={() => jumpToParent(target)}>{line.next}</button>
      {:else}
        <span class="tkm-wait-note" data-task-manager-wait-next={item.id}>{line.next}</span>
      {/if}
    {/if}
    {#if line.check}<span class="tkm-wait-note" data-task-manager-wait-check={item.id}>{line.check}</span>{/if}
    {#if line.extended}<span class="tkm-wait-note" data-task-manager-wait-extended={item.id}>{line.extended}</span>{/if}
    {#if line.asked}<span class="tkm-wait-note" data-task-manager-wait-asked={item.id}>{t('cplug.taskmanager.wait.asked')}</span>{/if}
  </p>
{/if}

{#each watched as entry (entry.id)}
  <p class="tkm-wait" data-task-manager-watched={item.id}>
    {#if isOnScreen(entry.id)}
      <button type="button" class="tkm-wait-link" {...buttonAttrs('quiet', 'bare')} data-task-manager-watched-open={entry.id} onclick={() => jumpToParent(entry.id)}>{entry.label}</button>
    {:else}
      <span class="tkm-wait-on">{entry.label}</span>
    {/if}
  </p>
{/each}

<style>
  @layer components {
    .tkm-wait {
      display: flex;
      flex-wrap: wrap;
      gap: var(--oc-space-1) var(--oc-space-3);
      align-self: flex-start;
      min-width: 0;
      max-width: 100%;
      margin: 0;
      padding: 0 var(--oc-space-2);
      border: 1px solid var(--oc-control-line);
      border-radius: var(--oc-radius-sm);
      color: var(--oc-text-secondary);
      font-family: var(--font-mono);
      font-size: var(--oc-fs-micro);
      line-height: var(--oc-space-5);
    }

    .tkm-wait-on {
      min-width: 0;
      overflow-wrap: anywhere;
    }

    .tkm-wait-note {
      color: var(--oc-text-muted);
    }

    .tkm-wait-link {
      --_bd: currentColor;
      min-width: 0;
      margin: calc(-1 * var(--oc-border));
      padding: 0;
      background: none;
      border: var(--oc-border) solid transparent;
      color: var(--oc-text-muted);
      font: inherit;
      text-align: left;
      text-decoration: underline;
      overflow-wrap: anywhere;
      cursor: pointer;
    }

    .tkm-wait-link:focus-visible {
      color: var(--oc-text-bright);
    }
  }
</style>

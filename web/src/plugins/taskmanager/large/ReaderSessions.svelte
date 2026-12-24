<script lang="ts">
  import { t } from '../../sdk';
  import type { TaskMessage } from './task-bridge';
  import { sessionLabelOfKey } from './reader-sessions.svelte';
  import { writerCounts, type ActorEntry } from './reader-model';

  let { item, actors }: { item: { thread: readonly TaskMessage[]; owner_session_key?: string; tagged_session_key?: string; tagged_by?: string | null }; actors: readonly ActorEntry[] } = $props();
  const nameOf = (key: string): string => sessionLabelOfKey(key, t('cplug.taskmanager.large.sessions.not_running'));
  const wrote = $derived([...writerCounts(item.thread, actors)]);
</script>

<div class="lv-sec" data-task-manager-large-sessions>
  <dl class="lv-kv">
    <dt>{t('cplug.taskmanager.large.sessions.owner')}</dt>
    <dd>{#if item.owner_session_key}{nameOf(item.owner_session_key)}{:else}<span class="lv-dim">{t('cplug.taskmanager.large.facts.none')}</span>{/if}</dd>
    <dt>{t('cplug.taskmanager.large.sessions.tagged')}</dt>
    <dd>{#if item.tagged_session_key}{item.tagged_by || nameOf(item.tagged_session_key)}{:else}<span class="lv-dim">{t('cplug.taskmanager.large.facts.none')}</span>{/if}</dd>
  </dl>
  <h3 class="lv-head">{t('cplug.taskmanager.large.sessions.wrote')}</h3>
  {#if wrote.length}<ul class="lv-list">{#each wrote as [key, n] (key)}<li>{nameOf(key)} <span class="lv-dim">{n}</span></li>{/each}</ul>
  {:else}<p class="lv-dim">{t('cplug.taskmanager.large.facts.none')}</p>{/if}
</div>

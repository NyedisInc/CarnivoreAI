<script lang="ts">
  import { t } from '../../sdk';
  import { messageTime, type TaskItem } from './task-bridge';
  import Mk2Subtasks from '../mk2/Mk2Subtasks.svelte';
  import type { BlockerEntry, WaitEntry } from './reader-model';

  let { item, waits, blockers }: { item: TaskItem; waits: readonly WaitEntry[]; blockers: readonly BlockerEntry[] } = $props();
  const live = (w: WaitEntry): boolean => w.status === 'active' || w.status === 'escalated';
  const none = $derived(waits.length === 0 && blockers.length === 0);
</script>

<div class="lv-sec" data-task-manager-large-blockers>
  {#if none}<p class="lv-dim">{t('cplug.taskmanager.large.blockers.none')}</p>{/if}
  {#if waits.length}
    <h3 class="lv-head">{t('cplug.taskmanager.large.blockers.waits')}</h3>
    <ul class="lv-list">
      {#each waits as w (w.id)}
        <li data-live={live(w)}><span class="lv-chip" data-live={live(w)}>{w.status}</span> {w.kind}: {w.waiting_on}
          <span class="lv-dim">{messageTime(w.set_at)}{#if w.ended_at}, {t('cplug.taskmanager.large.blockers.ended', { when: messageTime(w.ended_at) })}{:else}, {t('cplug.taskmanager.large.blockers.by', { when: messageTime(w.expect_by) })}{/if}</span>
          {#if w.ended_note}<span class="lv-dim"> {w.ended_note}</span>{/if}</li>
      {/each}
    </ul>
  {/if}
  {#if blockers.length}
    <h3 class="lv-head">{t('cplug.taskmanager.large.blockers.holds')}</h3>
    <ul class="lv-list">{#each blockers as b (b.id)}<li><span class="lv-chip" data-live={b.cleared_at === null}>{b.cleared_at === null ? t('cplug.taskmanager.large.blockers.holding') : t('cplug.taskmanager.large.blockers.cleared')}</span> {b.text}</li>{/each}</ul>
  {/if}
  <h3 class="lv-head">{t('cplug.taskmanager.tm.tab_subtasks')}</h3>
  <Mk2Subtasks {item} />
</div>

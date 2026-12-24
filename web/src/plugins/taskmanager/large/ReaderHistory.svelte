<script lang="ts">
  import { t } from '../../sdk';
  import { messageTime } from './task-bridge';
  import { sessionLabelOfKey } from './reader-sessions.svelte';
  import type { ActorEntry, LineageMove } from './reader-model';

  let { lineage, actors }: { lineage: readonly LineageMove[]; actors: readonly ActorEntry[] } = $props();
  const events = $derived([
    ...lineage.map((m) => ({ at: m.at, text: t('cplug.taskmanager.large.history.move', { from: m.from ?? t('cplug.taskmanager.large.history.created'), to: m.to ?? '', by: sessionLabelOfKey(m.by, m.by) }) })),
    ...actors.map((a) => ({ at: a.at, text: t('cplug.taskmanager.large.history.write', { op: a.op, who: sessionLabelOfKey(a.actor_key, a.actor_key) }) })),
  ].sort((a, b) => b.at - a.at));
</script>

<div class="lv-sec" data-task-manager-large-history>
  {#if events.length === 0}<p class="lv-dim">{t('cplug.taskmanager.large.history.none')}</p>
  {:else}<ul class="lv-list">{#each events as e, i (i)}<li><time class="lv-dim">{messageTime(e.at)}</time> {e.text}</li>{/each}</ul>{/if}
</div>

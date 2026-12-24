<script lang="ts">
  /* the Task Manager */
  import { t } from '../../sdk';
  import { messageTime } from './task-bridge';
  import { trailWho, type TrailMessage } from '../crosstalk-trail';

  let { rows }: { rows: readonly TrailMessage[] } = $props();
</script>

<div class="lv-sec" data-task-manager-large-crosstalk>
  {#if rows.length}
    <ol class="lv-list">
      {#each rows as row (row.id)}
        <li data-task-manager-large-crosstalk-row={row.id}>
          <span class="lv-dim">{messageTime(row.created_at)}</span> {trailWho(row, t('cplug.taskmanager.trail.unknown'))}: {row.preview}
        </li>
      {/each}
    </ol>
  {:else}
    <p class="lv-p lv-dim">{t('cplug.taskmanager.large.crosstalk.none')}</p>
  {/if}
</div>

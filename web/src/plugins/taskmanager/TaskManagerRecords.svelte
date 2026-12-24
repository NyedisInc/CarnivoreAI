<script lang="ts">
  import { itemRecordGroups, stampLabel } from '../sdk';

  let { itemId }: { itemId: number } = $props();

  const groups = $derived(itemRecordGroups(itemId));
</script>

{#each groups as group (group.pluginId)}
  <p class="tkm-records" data-task-manager-records={group.pluginId}>
    <span class="tkm-records-label">{group.label}:</span>
    {#each group.records as record, index (index)}
      <span class="tkm-records-entry">
        <span>{record.title}</span>
        <span class="tkm-records-state--{record.tone}">{record.state}</span>
        {#if record.at !== undefined}<span class="tkm-records-time">{stampLabel(new Date(record.at * 1000).toISOString())}</span>{/if}
      </span>
    {/each}
  </p>
{/each}

<style>
  @layer components {
    .tkm-records {
      display: flex;
      flex-wrap: wrap;
      gap: var(--oc-space-1) var(--oc-space-3);
      align-self: flex-start;
      min-width: 0;
      max-width: 100%;
      margin: 0;
      padding: 0 var(--oc-space-2);
      border: var(--oc-border) solid var(--oc-control-line);
      border-radius: var(--oc-radius-sm);
      color: var(--oc-text-secondary);
      font-family: var(--font-mono);
      font-size: var(--oc-fs-micro);
      line-height: var(--oc-space-5);
    }

    .tkm-records-label,
    .tkm-records-time {
      color: var(--oc-text-muted);
    }

    .tkm-records-entry {
      display: inline-flex;
      gap: var(--oc-space-1);
      min-width: 0;
      overflow-wrap: anywhere;
    }

    .tkm-records-state--waiting { color: var(--oc-yellow); }
    .tkm-records-state--running { color: var(--oc-green); }
    .tkm-records-state--ok { color: var(--oc-cyan); }
    .tkm-records-state--failed { color: var(--oc-coral); }
    .tkm-records-state--none { color: var(--oc-text-muted); }
  }
</style>

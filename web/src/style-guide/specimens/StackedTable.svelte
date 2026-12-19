<script lang="ts">
  import DataTable from '../../opscenter/ui/DataTable.svelte';
  import type { ColumnSpec } from '../../opscenter/engine/types';

  const columns: ColumnSpec[] = [
    { key: 'name', headKey: 'opscenter.column.account', minPx: 0, weight: 2 },
    { key: 'provider', headKey: 'opscenter.column.provider', minPx: 0, weight: 1 },
    { key: 'plan', headKey: 'opscenter.column.plan', minPx: 0, weight: 1 },
    { key: 'resets', headKey: 'opscenter.column.resets', minPx: 0, weight: 1 },
  ];
  const rows: Record<string, unknown>[] = [
    { name: 'band', band: true },
    { name: 'personal', provider: 'claude', plan: 'max', resets: '2h 10m' },
    { name: 'work', provider: 'codex', plan: 'pro', resets: '5d' },
  ];
</script>

<div class="sg-table-host sg-table-host--phone">
  <DataTable {columns} {rows} rowKey={(row) => String(row.name)} stacked band={(row) => row.band === true}>
    {#snippet cell(row, col)}
      <span>{String(row[col.key] ?? '')}</span>
    {/snippet}
  </DataTable>
</div>

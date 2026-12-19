<script lang="ts" module>
  import { defineWidget } from '../../widgets/shell/define-widget.svelte';

  export const RUNS_WIDGET = defineWidget({
    id: 'core.runs',
    scope: 'global',
    actions: [
      { id: 'start-run', labelKey: 'opscenter.cell.runs.start' },
      { id: 'open-runs', labelKey: 'opscenter.cell.runs.open_log' },
    ],
    state: {},
  });
</script>

<script lang="ts">
  import type { CellProps } from '../../lib/cell';
  import { t } from '../../../lib/i18n/index.svelte';
  import { Button, List, ListRow, Tag } from '../../../lib/base';
  import { truncatedTip } from '../../../lib/tooltip/truncated-tip';
  import type { Resource } from '../../api/poll.svelte';
  import { isLive, outcomeTone, outcomeWord, runLength, runTitle } from '../../../lib/runs/run-format';
  import { openRunTerminal } from '../../../lib/runs/run-panel';
  import { openRunsScreen } from '../../../lib/runs/screen-host';
  import { acquireRuns, releaseRuns } from '../../../lib/runs/runs-store.svelte';
  import type { RunInfo } from '../../../lib/runs/runs-api';
  import { RECENT_RUN_LIMIT, liveRuns, recentRuns } from '../../../lib/runs/runs-summary';
  import { startRunByHand } from '../../../lib/runs/start-run';
  import WidgetShell from '../../widgets/shell/WidgetShell.svelte';
  import { useWidget } from '../../widgets/shell/define-widget.svelte';
  import type { WidgetStatus } from '../../widgets/shell/widget-status';

  let props: CellProps = $props();

  const widget = useWidget(RUNS_WIDGET, () => props, () => ({
    'start-run': { run: () => void startRunByHand() },
    'open-runs': { run: () => void openRunsScreen() },
  }));

  let runs = $state.raw<Resource<RunInfo[]> | null>(null);
  $effect(() => {
    if (widget.visible !== 'shown') return;
    runs = acquireRuns();
    return () => {
      releaseRuns();
      runs = null;
    };
  });

  const live = $derived(liveRuns(runs?.data));
  const recent = $derived(recentRuns(runs?.data, RECENT_RUN_LIMIT));
  const nowSeconds = $derived((runs?.fetchedAt ?? Date.now()) / 1000);
  const status = $derived<WidgetStatus>(
    runs?.status === 'error' && !runs.data ? 'error'
      : !runs?.data ? (runs?.status === 'loading' || runs === null ? 'loading' : 'empty')
        : live.length + recent.length === 0 ? 'empty' : 'ready',
  );
  const emptyNote = $derived(status === 'empty' ? t('opscenter.cell.runs.empty') : '');
</script>

{#snippet rows(list: RunInfo[], label: string)}
  <List density="dense" {label}>
    {#snippet children()}
      {#each list as one (one.id)}
        {@const title = runTitle(one)}
        <ListRow density="dense" data-runs-row={one.id} data-outcome={one.outcome}>
          {#snippet children()}
            <Button variant="row" data-runs-open
              aria-label={t(isLive(one) ? 'opscenter.cell.runs.open_live' : 'opscenter.cell.runs.open_output', { name: title })}
              onclick={() => openRunTerminal(one.id)}>
              <span class="rw-row">
                <Tag tone={outcomeTone(one)} data-runs-outcome>{outcomeWord(one)}</Tag>
                <span class="rw-row__title" use:truncatedTip={title}>{title}</span>
                <span class="rw-row__length">{runLength(one, nowSeconds)}</span>
              </span>
            </Button>
          {/snippet}
        </ListRow>
      {/each}
    {/snippet}
  </List>
{/snippet}

<WidgetShell {widget} {status} note={emptyNote}>
  <div class="rw" data-runs-widget>
    {#if live.length}
      <p class="rw-label" data-runs-live-label>{t('opscenter.cell.runs.live')}</p>
      {@render rows(live, t('opscenter.cell.runs.list_live'))}
    {/if}
    {#if recent.length}
      <p class="rw-label" data-runs-recent-label>{t('opscenter.cell.runs.recent')}</p>
      {@render rows(recent, t('opscenter.cell.runs.list_recent'))}
    {/if}
  </div>
</WidgetShell>

<style>
  @layer components {
    .rw { flex: 1 1 auto; min-height: 0; overflow-y: auto; font-family: var(--font-mono); font-size: var(--oc-fs-label); }

    .rw-label {
      margin: 0;
      padding: var(--oc-space-1) var(--oc-space-2);
      background: var(--oc-ground-titlerow);
      box-shadow: inset 0 calc(-1 * var(--oc-border)) 0 var(--oc-line-rule);
      color: var(--oc-text-dim);
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-caps);
      text-transform: uppercase;
    }

    .rw-row { flex: 1 1 auto; inline-size: 100%; min-width: 0; display: flex; align-items: center; gap: var(--oc-space-2); }
    .rw-row__title { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .rw-row__length { flex: none; color: var(--oc-text-muted); font-size: var(--oc-fs-micro); font-variant-numeric: tabular-nums; }
  }
</style>

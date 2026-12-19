
<script lang="ts">
  import { SvelteSet } from 'svelte/reactivity';
  import { captureOpener, restoreOpenerFocus } from '../dialog-frame/opener-focus';
  import Button from '../base/Button.svelte';
  import List from '../base/List.svelte';
  import State from '../base/State.svelte';
  import Page from '../../opscenter/ui/Page.svelte';
  import type { Resource } from '../../opscenter/api/poll.svelte';
  import { t } from '../i18n/index.svelte';
  import { failureReason } from '../errors/failure-reason';
  import RunRow from './RunRow.svelte';
  import { openRunTerminal } from './run-panel';
  import { startRunByHand } from './start-run';
  import { stopRun, type RunInfo } from './runs-api';
  import { acquireRuns, releaseRuns } from './runs-store.svelte';

  let open = $state(false);
  let opener: HTMLElement | null = null;
  const expanded = new SvelteSet<string>();
  const stopping = new SvelteSet<string>();
  let notice = $state('');

  let runs = $state<Resource<RunInfo[]> | null>(null);
  $effect(() => {
    if (!open) return;
    runs = acquireRuns();
    return () => {
      releaseRuns();
      runs = null;
    };
  });
  const rows = $derived(runs?.data ?? []);
  const nowSeconds = $derived((runs?.fetchedAt ?? Date.now()) / 1000);

  export function show(): void {
    if (open) return;
    opener = captureOpener();
    open = true;
  }

  export function close(): void {
    if (!open) return;
    open = false;
    notice = '';
    restoreOpenerFocus(opener);
    opener = null;
  }

  export function isOpen(): boolean {
    return open;
  }

  function toggle(runId: string): void {
    if (expanded.has(runId)) expanded.delete(runId);
    else expanded.add(runId);
  }

  async function stop(runId: string): Promise<void> {
    stopping.add(runId);
    notice = '';
    try {
      await stopRun(runId);
    } catch (error) {
      notice = failureReason(error);
    } finally {
      stopping.delete(runId);
    }
  }
</script>

{#snippet notes()}<State inline kind="error" title={notice} data-runs-notice />{/snippet}

{#if open}
  <Page
    title={t('runs.page.title')}
    label={t('runs.page.label')}
    count={t(rows.length === 1 ? 'runs.page.count_one' : 'runs.page.count_many', { n: rows.length })}
    onClose={close}
    frame="column"
    notes={notice ? notes : undefined}
    data-runs-page=""
  >
    {#snippet actions()}
      <Button variant="confirm" data-run-start onclick={() => void startRunByHand()}>{t('runs.start.open')}</Button>
    {/snippet}
    {#if runs?.status === 'error' && rows.length === 0}
      <State kind="error" title={runs.error ?? undefined} onAction={() => void runs?.refresh(true)} />
    {:else if runs?.status === 'loading' && rows.length === 0}
      <State kind="loading" />
    {:else if rows.length === 0}
      <State title={t('runs.page.empty')} />
    {:else}
      <List density="roomy" label={t('runs.page.list')}>
        {#each rows as run (run.id)}
          <RunRow
            {run}
            {nowSeconds}
            expanded={expanded.has(run.id)}
            stopping={stopping.has(run.id)}
            onToggle={toggle}
            onOpen={openRunTerminal}
            onStop={(id) => void stop(id)}
          />
        {/each}
      </List>
    {/if}
  </Page>
{/if}

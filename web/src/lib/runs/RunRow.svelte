
<script lang="ts">
  import Button from '../base/Button.svelte';
  import ListRow from '../base/ListRow.svelte';
  import Tag from '../base/Tag.svelte';
  import { t } from '../i18n/index.svelte';
  import { whenLabel } from '../automations/format';
  import { isLive, outcomeTone, outcomeWord, runLength, runTitle, startedBy } from './run-format';
  import type { RunInfo } from './runs-api';

  type Props = {
    run: RunInfo;
    nowSeconds: number;
    expanded: boolean;
    stopping: boolean;
    onToggle: (runId: string) => void;
    onOpen: (runId: string) => void;
    onStop: (runId: string) => void;
  };
  let { run, nowSeconds, expanded, stopping, onToggle, onOpen, onStop }: Props = $props();

  const where = $derived(t('runs.row.where', { computer: run.computer, folder: run.working_dir, by: startedBy(run) }));
  const when = $derived(t('runs.row.when', { started: whenLabel(run.started_at), length: runLength(run, nowSeconds) }));
</script>

<ListRow primary={runTitle(run)} secondary={where} meta={when} data-run-row={run.id} data-outcome={run.outcome}>
  {#snippet lead()}<Tag tone={outcomeTone(run)} data-run-outcome>{outcomeWord(run)}</Tag>{/snippet}
  {#snippet actions()}
    {#if isLive(run) && run.attachable}
      <Button size="sm" data-run-open onclick={() => onOpen(run.id)}>{t('runs.open')}</Button>
    {/if}
    {#if isLive(run)}
      <Button size="sm" variant="danger" data-run-stop disabled={stopping} onclick={() => onStop(run.id)}>{t('runs.stop')}</Button>
    {/if}
    <Button size="sm" data-run-toggle aria-expanded={expanded} onclick={() => onToggle(run.id)}>{expanded ? t('runs.hide') : t('runs.show')}</Button>
  {/snippet}
  {#snippet below()}
    {#if expanded}
      <span class="rr-block" data-run-detail>
        <span class="rr-label">{t('runs.detail.command')}</span>
        <pre class="rr-pre" data-run-command>{run.command}</pre>
        <span class="rr-label">{t('runs.detail.output')}</span>
        <pre class="rr-pre" data-run-tail>{run.output_tail || (isLive(run) ? t('runs.detail.live') : t('runs.detail.no_output'))}</pre>
      </span>
    {/if}
  {/snippet}
</ListRow>

<style>
  @layer components {
    .rr-block { display: flex; flex-direction: column; gap: var(--oc-space-1); padding: var(--oc-space-1) 0 var(--oc-space-2); }

    .rr-label { font-size: var(--oc-fs-micro); letter-spacing: var(--oc-tracking-caps); text-transform: uppercase; color: var(--oc-text-muted); }

    .rr-pre {
      margin: 0; padding: var(--oc-space-2); max-height: 20em; overflow: auto;
      font-family: var(--font-mono, ui-monospace, monospace); font-size: var(--oc-fs-hint);
      color: var(--oc-text-secondary); background: var(--oc-ground-panel);
      box-shadow: inset 0 0 0 1px var(--oc-line-hairline);
      white-space: pre-wrap; word-break: break-word;
    }
  }
</style>

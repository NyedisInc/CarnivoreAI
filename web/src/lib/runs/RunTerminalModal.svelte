
<script lang="ts">
  import { onMount } from 'svelte';
  import Button from '../base/Button.svelte';
  import Tag from '../base/Tag.svelte';
  import ModalShell from '../dialog-frame/ModalShell.svelte';
  import { t } from '../i18n/index.svelte';
  import { failureReason } from '../errors/failure-reason';
  import RunTerminal from './RunTerminal.svelte';
  import { RUN_PANEL_H, RUN_PANEL_W } from './run-panel-size';
  import { closingSeconds, isLive, outcomeTone, outcomeWord, runTitle } from './run-format';
  import { acquireRuns, releaseRuns } from './runs-store.svelte';
  import { stopRun } from './runs-api';
  import { clock, startClock } from '../../opscenter/lib/frozen-clock.svelte';

  let { runId, close, register }: {
    runId: string;
    close: (value: null) => void;
    register?: (close: () => void) => void;
  } = $props();

  const runs = acquireRuns();
  $effect(() => releaseRuns);

  const run = $derived(runs.data?.find((one) => one.id === runId) ?? null);
  const title = $derived(run ? runTitle(run) : runId);
  const nowSeconds = $derived((clock.now, Date.now() / 1000));
  const closingIn = $derived(run ? closingSeconds(run, nowSeconds) : null);
  const counting = $derived(closingIn !== null);
  $effect(() => (counting ? startClock() : undefined));
  let stopping = $state(false);
  let stopError = $state('');

  function dismiss(): void {
    close(null);
  }

  async function stop(): Promise<void> {
    stopping = true;
    stopError = '';
    try {
      await stopRun(runId);
    } catch (error) {
      stopError = failureReason(error);
    } finally {
      stopping = false;
    }
  }

  function escapeCloses(event: KeyboardEvent): boolean {
    return !(event.target instanceof Element && event.target.closest('.oc-tl-body, .run-pane') !== null);
  }

  onMount(() => {
    register?.(dismiss);
  });
</script>

{#snippet headExtra()}
  <span class="run-head" data-run-head>
    {#if run}
      <Tag tone={outcomeTone(run)} data-run-outcome>{outcomeWord(run)}</Tag>
    {/if}
    {#if run && isLive(run)}
      <Button size="sm" variant="danger" disabled={stopping} data-run-stop onclick={() => void stop()}>{t('runs.stop')}</Button>
    {/if}
    {#if run && closingIn !== null}
      <span class="run-head__closing" data-run-closing>{t('runs.terminal.closing', { outcome: outcomeWord(run), seconds: closingIn })}</span>
      <Button size="sm" data-run-close onclick={dismiss}>{t('runs.terminal.close')}</Button>
    {/if}
    {#if stopError}<span class="run-head__error" role="alert">{stopError}</span>{/if}
  </span>
{/snippet}

<ModalShell
  title={t('runs.terminal.label', { name: title })}
  label={title}
  onCancel={dismiss}
  look="titlerow"
  width={RUN_PANEL_W}
  height={RUN_PANEL_H}
  fill
  {headExtra}
  trapFocus={false}
  escapeGuard={escapeCloses}
  data-run-panel
>
  <RunTerminal {runId} onReaped={dismiss} />
</ModalShell>

<style>
  @layer components {
    .run-head { display: inline-flex; align-items: center; gap: var(--oc-space-2); min-width: 0; }

    .run-head__closing { color: var(--oc-text-secondary); font-size: var(--oc-fs-hint); white-space: nowrap; }

    .run-head__error { color: var(--oc-coral); font-size: var(--oc-fs-hint); }
  }
</style>

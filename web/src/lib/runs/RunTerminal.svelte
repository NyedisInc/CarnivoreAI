
<script lang="ts">
  import { untrack } from 'svelte';
  import State from '../base/State.svelte';
  import { t } from '../i18n/index.svelte';
  import { inputFocus } from '../../opscenter/lib/input-focus.svelte';
  import { startLiveTerminal, type LiveTerminal } from '../../opscenter/cells/terminal-live/client';
  import { bindTerminalTheme } from '../../opscenter/cells/terminal-live/theme';
  import { acquireRuns, releaseRuns } from './runs-store.svelte';
  import { attachKey, plateFor, runSlot } from './run-terminal-model';
  import { outcomeWord } from './run-format';

  let { runId, onReaped }: { runId: string; onReaped?: () => void } = $props();

  const runs = acquireRuns();
  $effect(() => releaseRuns);

  const run = $derived(runs.data === null ? null : (runs.data.find((one) => one.id === runId) ?? undefined));
  const plate = $derived(plateFor(run));
  const key = $derived(attachKey(run));
  const slot = $derived(runSlot(runId));
  let bodyEl = $state<HTMLDivElement | null>(null);
  let wasLive = false;

  $effect(() => {
    if (plate === 'live') wasLive = true;
    else if (wasLive && plate !== 'loading') {
      wasLive = false;
      onReaped?.();
    }
  });

  $effect(() => {
    if (key === '' || !bodyEl) return;
    const body = bodyEl;
    const target = untrack(() => run);
    const owner = untrack(() => slot);
    const el = document.createElement('div');
    el.classList.add('run-pane', 'xterm-host');
    body.appendChild(el);
    const handle: LiveTerminal | null = startLiveTerminal(el, owner, target);
    if (!handle) {
      console.error('run_terminal_client_missing');
      return () => el.remove();
    }
    const stopTheme = bindTerminalTheme(handle.client, body, { pinnedTheme: null });
    return () => {
      stopTheme();
      inputFocus.forget(owner);
      handle.dispose();
      el.remove();
    };
  });

  function takeFocus(): void {
    inputFocus.claim(slot);
  }

  function dropFocus(event: FocusEvent): void {
    const next = event.relatedTarget;
    if (next instanceof Node && event.currentTarget instanceof Node && event.currentTarget.contains(next)) return;
    inputFocus.release(slot);
  }
</script>

<div class="run-term" data-run-terminal data-plate={plate} data-run={runId}>
  {#if plate === 'live'}
    <div
      class="run-term__body"
      data-terminal-role="primary"
      data-run-slot={slot}
      bind:this={bodyEl}
      onfocuscapture={takeFocus}
      onfocusincapture={takeFocus}
      onfocusoutcapture={dropFocus}
    ></div>
  {:else if plate === 'loading'}
    <State kind="loading" inline title={t('runs.terminal.loading')} />
  {:else if plate === 'missing'}
    <State inline title={t('runs.terminal.missing')} />
  {:else if run}
    <div class="run-term__ended" data-run-ended>
      <State inline title={t('runs.terminal.ended', { outcome: outcomeWord(run) })} />
      {#if run.output_tail}
        <pre class="run-term__tail" data-run-tail>{run.output_tail}</pre>
      {/if}
    </div>
  {/if}
</div>

<style>
  @layer components {
    .run-term { display: flex; flex-direction: column; height: 100%; min-height: 0; min-width: 0; }

    .run-term__body { position: relative; flex: 1 1 auto; min-height: 0; min-width: 0; display: flex; flex-direction: column; overflow: hidden; }

    .run-term__body :global(.run-pane) { position: relative; flex: 1 1 auto; min-height: 0; min-width: 0; padding-left: var(--oc-terminal-inset); display: flex; flex-direction: column; justify-content: flex-end; }

    .run-term__ended { display: flex; flex-direction: column; min-height: 0; flex: 1 1 auto; }

    .run-term__tail {
      flex: 1 1 auto; min-height: 0; margin: 0; overflow: auto;
      padding: var(--oc-space-2) var(--oc-space-3);
      font-family: var(--font-mono, ui-monospace, monospace); font-size: var(--oc-fs-body);
      color: var(--oc-text-secondary); background: var(--oc-ground-panel);
      white-space: pre-wrap; word-break: break-word;
    }
  }
</style>

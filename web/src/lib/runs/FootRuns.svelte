
<script lang="ts">
  import { auth } from '../../opscenter/api/auth.svelte';
  import type { Resource } from '../../opscenter/api/poll.svelte';
  import Icon from '../../opscenter/ui/Icon.svelte';
  import { Button } from '../base';
  import { t } from '../i18n/index.svelte';
  import type { RunInfo } from './runs-api';
  import { acquireRuns, releaseRuns } from './runs-store.svelte';
  import { runningCount } from './runs-summary';
  import { openRunsScreen } from './screen-host';

  let { width = $bindable(0) }: { width?: number } = $props();

  let runs = $state.raw<Resource<RunInfo[]> | null>(null);
  $effect(() => {
    if (auth.state === 'signed-out') return;
    runs = acquireRuns();
    return () => {
      releaseRuns();
      runs = null;
    };
  });
  const count = $derived(runningCount(runs?.data));
  const words = $derived(t(count === 1 ? 'usage.foot.runs.one' : 'usage.foot.runs.many', { n: count }));

  let slot = $state<HTMLElement | null>(null);
  $effect(() => {
    const el = slot;
    if (!el) return;
    const report = (): void => { width = el.offsetWidth; };
    report();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(report);
    observer.observe(el);
    return () => observer.disconnect();
  });

  function keepTerminalFocus(event: MouseEvent): void {
    event.preventDefault();
  }

  function open(event: MouseEvent): void {
    event.stopPropagation();
    openRunsScreen();
  }
</script>

<span class="oc-tfr" bind:this={slot} data-foot-runs-slot>
  {#if count > 0}
    <Button variant="quiet" size="bare" data-foot-runs aria-label={words} title={words} onmousedown={keepTerminalFocus} onclick={open}>
      <span class="oc-tfr-seg"><Icon name="terminal" size={12} /><span class="oc-tfr-num">{count}</span></span>
    </Button>
  {/if}
</span>

<style>
  @layer components {
    .oc-tfr { display: flex; flex: 0 0 auto; align-items: stretch; }

    .oc-tfr-seg {
      display: inline-flex;
      align-items: center;
      gap: var(--oc-space-1);
      padding-inline: var(--oc-space-3);
      box-shadow: inset 1px 0 0 0 var(--oc-line-rule);
      font-size: var(--oc-fs-label);
      white-space: nowrap;
    }

    .oc-tfr-num { color: var(--oc-green-bright); font-variant-numeric: tabular-nums; }
  }
</style>

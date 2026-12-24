
<script lang="ts">
  import { sessions } from '../../opscenter/api';
  import { rowFor } from '../../opscenter/cells/terminal-viewer/meta';
  import Icon from '../../opscenter/ui/Icon.svelte';
  import { Button } from '../base';
  import { t } from '../i18n/index.svelte';
  import StatusLed from '../StatusLed.svelte';
  import type { ControlSection } from './control-center';
  import { inProgressSpawned, spawnedChildrenOf, spawnedStatusKey } from './spawned-agents';

  let {
    sessionId,
    active = false,
    width = $bindable(0),
    onopen = undefined,
  }: {
    sessionId: string;
    active?: boolean;
    width?: number;
    onopen?: (section: ControlSection) => void;
  } = $props();

  const parentRow = $derived(rowFor(sessions.data, sessionId));
  const spawned = $derived(spawnedChildrenOf(sessions.data, parentRow));
  const inProgress = $derived(inProgressSpawned(spawned));
  const count = $derived(inProgress.length);

  const leadStatus = $derived.by(() => {
    if (inProgress.some((r) => r.status === 'working' || r.status === 'working_subagent')) return 'working';
    if (inProgress.some((r) => r.status === 'waiting')) return 'waiting';
    return 'starting';
  });

  const summary = $derived.by(() => {
    if (count === 0) return '';
    const list = inProgress.map((r) => `${r.name} (${t(spawnedStatusKey(r.status))})`).join(', ');
    return t(count === 1 ? 'usage.foot.spawned.one' : 'usage.foot.spawned.many', { count, list });
  });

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
    onopen?.('agents');
  }
</script>

<span class="oc-tfsp" bind:this={slot} data-foot-spawned-slot>
  {#if count > 0}
    <Button
      variant="quiet"
      size="bare"
      data-foot-spawned
      data-active={active ? 'true' : 'false'}
      aria-expanded={active ? 'true' : 'false'}
      aria-label={summary}
      title={summary}
      onmousedown={keepTerminalFocus}
      onclick={open}
    >
      <span class="oc-tfsp-seg">
        <span class="oc-tfsp-mark" data-foot-spawned-status={leadStatus} aria-hidden="true">
          <StatusLed status={leadStatus} size="8px" />
          <Icon name="bot" size={12} />
        </span>
        <span class="oc-tfsp-num">{count}</span>
      </span>
    </Button>
  {/if}
</span>

<style>
  @layer components {
    .oc-tfsp {
      display: flex;
      flex: 0 0 auto;
      align-items: stretch;
    }

    .oc-tfsp-seg {
      display: inline-flex;
      align-items: center;
      gap: var(--oc-space-1);
      padding-inline: var(--oc-space-2);
      box-shadow: inset 1px 0 0 0 var(--oc-line-rule);
      font-size: var(--oc-fs-label);
      color: var(--oc-text-secondary);
      white-space: nowrap;
    }

    .oc-tfsp-mark {
      display: inline-flex;
      flex-direction: row;
      align-items: center;
      gap: var(--oc-space-1);
    }

    .oc-tfsp-num {
      color: var(--oc-green-bright);
      font-variant-numeric: tabular-nums;
    }
  }
</style>

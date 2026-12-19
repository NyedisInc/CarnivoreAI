<script lang="ts" module>
  import { heldTask, loadWholeThread, startOpenTaskStore, type OpenTaskItem } from './open-task-store';
  import { matchesView, viewFilterActive } from '../task-manager-view-filter.svelte';

  /* the Task Manager */
  export function inList(id: number): boolean {
    const held = heldTask(id);
    return held !== null && !held.placeholder && held.state !== 'done';
  }

  export function hiddenByView(id: number): boolean {
    const held = heldTask(id);
    return held !== null && viewFilterActive() && !matchesView(held);
  }
</script>

<script lang="ts">
  /* the Task Manager */
  import { untrack } from 'svelte';
  import Mk2Frame from '../mk2/Mk2Frame.svelte';
  import Mk2TaskTabs from '../mk2/Mk2TaskTabs.svelte';
  import type { Mk2ViewHolder } from '../mk2/mk2-view-context';

  let { item, whole = false, large = false }: { item: OpenTaskItem; whole?: boolean; large?: boolean } = $props();

  const holder: Mk2ViewHolder = $state({ view: null });

  if (large) startOpenTaskStore();

  $effect(() => {
    if (!whole && item.thread_slim) void loadWholeThread(untrack(() => item.id));
  });
</script>

<div class="tms-open" class:tms-open--large={large} data-screen-open={item.id}>
  <Mk2Frame projectColors={false} statusBar={false} hiddenStatuses={[]} onShowAll={() => {}} taskState={large ? 'detailed' : 'opened'} view={holder}><Mk2TaskTabs {item} {large} detailed={large} /></Mk2Frame>
</div>

<style>
  @layer components {
    .tms-open {
      min-width: 0;
      padding: var(--oc-space-1) var(--oc-space-3) var(--oc-space-3);
      box-shadow: inset 0 -1px 0 var(--oc-line-hairline);
    }

    .tms-open--large {
      display: flex;
      flex: 1 1 auto;
      flex-direction: column;
      min-height: 0;
      padding: 0;
      box-shadow: none;
    }
  }
</style>

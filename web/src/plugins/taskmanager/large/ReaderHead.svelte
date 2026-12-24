<script lang="ts">
  import { isApproved } from './task-bridge';
  import TaskManagerMarkdown from '../TaskManagerMarkdown.svelte';
  import PeekHeadKeys from '../peek/PeekHeadKeys.svelte';
  import type { PeekItem } from '../peek/peek-feed.svelte';
  import type { RailView } from './rail/rail-model';

  let { item, project, group, state, owner = '', activity = '', layout = 'session' }: { item: PeekItem; project: string; group: string; state: string; owner?: string; activity?: string; layout?: RailView } = $props();
  const crumb = $derived([project, group, owner].filter(Boolean).join(' \u203a '));
  const subtitle = $derived([crumb, state, activity].filter(Boolean).join(' \u00b7 '));
</script>

<header class="rh rh--{layout}" data-task-manager-large-head>
  <PeekHeadKeys {item} closed={isApproved(item.state)} showLarge={false} />
  <div class="rh-text">
    {#if layout === 'session'}<div class="rh-line" data-task-manager-large-line data-state={item.state}>{crumb}</div>{/if}
    <div class="rh-row">
      {#if layout === 'compact'}<span class="rh-pill" data-task-manager-large-state data-state={item.state}>{state}</span>{/if}
      <div class="rh-title" data-task-manager-large-title><TaskManagerMarkdown text={item.title || item.text} inline /></div>
    </div>
    {#if layout === 'state'}<div class="rh-line" data-task-manager-large-line data-state={item.state}>{subtitle}</div>{/if}
  </div>
</header>

<style>
  @layer components {
    .rh {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      column-gap: var(--oc-space-3);
      row-gap: var(--oc-space-1);
      align-items: center;
      padding: var(--oc-space-3) var(--oc-space-5);
    }

    .rh-text { display: flex; grid-column: 2; grid-row: 1; flex-direction: column; gap: var(--oc-space-1); min-width: 0; }
    .rh-row { display: flex; gap: var(--oc-space-2); align-items: center; min-width: 0; }

    .rh-title {
      display: -webkit-box;
      min-width: 0;
      overflow: hidden;
      overflow-wrap: anywhere;
      color: var(--oc-text-bright);
      -webkit-line-clamp: 3;
      line-clamp: 3;
      -webkit-box-orient: vertical;
    }

    .rh--compact .rh-title { display: block; flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .rh-pill { flex: none; padding: 0 var(--oc-space-2); box-shadow: inset 0 0 0 1px var(--oc-cyan); border-radius: var(--oc-radius-xs); color: var(--oc-cyan); font-family: var(--font-mono); font-size: var(--oc-fs-label); }
    .rh-line { color: var(--oc-text-muted); font-family: var(--font-mono); font-size: var(--oc-fs-label); }
  }
</style>

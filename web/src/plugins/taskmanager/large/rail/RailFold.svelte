<script lang="ts">
  import { t } from '../../../sdk';
  import { buttonAttrs, FoldChevron } from '../../../sdk/ui';
  import type { RailFold } from './rail-model';

  let { fold, open, ontoggle }: { fold: RailFold; open: boolean; ontoggle: (key: string) => void } = $props();
</script>

<button type="button" class="lf lf--{fold.level}" {...buttonAttrs('row', 'auto')} style:--_depth={fold.depth} aria-expanded={open} data-task-manager-large-fold={fold.key} onclick={() => ontoggle(fold.key)}>
  <FoldChevron />
  <span class="lf-name">{fold.label}</span>
  <span class="lf-n">{fold.count}</span>
  {#if fold.unread > 0}<span class="lf-ub" title={t('cplug.taskmanager.large.rail.unread_n', { n: fold.unread })} data-task-manager-large-fold-unread>{fold.unread}</span>{/if}
</button>

<style>
  @layer components {
    .lf { display: flex; gap: var(--oc-space-2); align-items: center; width: 100%; padding: var(--oc-space-1) var(--oc-space-2) var(--oc-space-1) calc(var(--oc-space-1) + var(--_depth, 0) * var(--oc-space-3)); border: 0; background: none; color: var(--oc-text-secondary); font: inherit; text-align: left; cursor: pointer; }
    .lf:hover { background: var(--oc-ground-hover); }
    .lf-name { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .lf--project { color: var(--oc-text-bright); font-size: var(--oc-fs-label); letter-spacing: var(--oc-tracking-caps); text-transform: uppercase; }
    .lf--state { color: var(--oc-text-muted); font-size: var(--oc-fs-micro); letter-spacing: var(--oc-tracking-caps); text-transform: uppercase; }
    .lf-n { flex: none; color: var(--oc-text-dim); font-size: var(--oc-fs-micro); }
    .lf-ub { flex: none; min-width: var(--oc-space-4); padding: 0 var(--oc-space-1); border-radius: var(--oc-radius-round); background: var(--oc-orange); color: var(--oc-ground-page); font-size: var(--oc-fs-micro); text-align: center; }
  }
</style>

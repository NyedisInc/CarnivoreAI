<script lang="ts">
  import { Icon } from '../../../sdk/ui';
  import { t } from '../../../sdk';
  import { mdPlain } from '../../task-manager-markdown';
  import { STATUS_ICON, statusIconColor, statusKey, type TaskStatus } from '../task-bridge';
  import TaskAttachIcons from '../../viewed/TaskAttachIcons.svelte';
  import { SLIPPED_LABEL_KEYS, nextRun, nextRunLines, railTitle, type RailRow, type SlippedCode } from './rail-model';

  let { row, current, onpick, depth = 0, session = '' }: { row: RailRow & { slipped?: SlippedCode[] }; current: boolean; onpick: (row: RailRow) => void; depth?: number; session?: string } = $props();

  const status = $derived(row.status as TaskStatus);
  const next = $derived(nextRun(row, new Date(), t));
  const title = $derived(mdPlain(railTitle(row)));
  const tip = $derived([title, ...(next ? nextRunLines(next, t) : []), ...(row.slipped ?? []).map((code) => t(SLIPPED_LABEL_KEYS[code])), ...(session ? [t('cplug.taskmanager.large.rail.in_session', { session })] : [])].join('\n'));

  function key(event: KeyboardEvent): void {
    if (event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return;
    event.preventDefault();
    onpick(row);
  }
</script>

<div class="lr-row" class:lr-row--on={current} role="button" tabindex="0" aria-current={current ? 'true' : undefined} style:--_depth={depth} title={tip}
     data-task-manager-large-row={row.id} data-status={row.status} onclick={() => onpick(row)} onkeydown={key}>
  <span class="lr-mark" style:color={statusIconColor(status)} title={t(statusKey(status))}><Icon name={STATUS_ICON[status]} size={12} /></span>
  <span class="lr-title">{title}</span>
  {#if row.unread}<span class="lr-dot" aria-hidden="true"></span>{/if}
  <span class="lr-ics"><TaskAttachIcons item={row} /></span>
</div>

<style>
  @layer components {
    .lr-row {
      --_edge: transparent;
      display: flex;
      gap: var(--oc-space-2);
      align-items: center;
      padding: var(--oc-space-1) var(--oc-space-2) var(--oc-space-1) calc(var(--oc-space-3) + var(--_depth, 0) * var(--oc-space-3));
      border-left: var(--oc-space-0-5) solid var(--_edge);
      color: var(--oc-text-primary);
      white-space: nowrap;
      cursor: pointer;
    }

    .lr-row:hover { background: var(--oc-ground-hover); }
    .lr-row--on { --_edge: var(--oc-cyan); --_bd: var(--oc-cyan); background: var(--oc-surface-1); color: var(--oc-text-bright); }
    .lr-mark { display: inline-flex; flex: none; }
    .lr-title { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
    .lr-dot { flex: none; width: var(--oc-space-2); height: var(--oc-space-2); border-radius: var(--oc-radius-circle); background: var(--oc-orange); }
    .lr-ics { display: inline-flex; flex: none; align-items: center; gap: var(--oc-space-0-5); }
  }
</style>

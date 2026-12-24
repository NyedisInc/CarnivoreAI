<script lang="ts">
  import { IconButton } from '../../sdk/ui';
  import { t } from '../../sdk';
  import { openTaskLargeView } from '../../sdk/task-manager-large';
  import { attachState, type AttachItem, type AttachKind } from './attach-model';

  let { item }: { item: AttachItem } = $props();

  const KINDS: { kind: AttachKind; icon: string; count: string }[] = [
    { kind: 'boards', icon: 'kanban', count: 'cplug.taskmanager.viewed.boards_count' },
    { kind: 'files', icon: 'paperclip', count: 'cplug.taskmanager.viewed.files_count' },
  ];

  function open(event: MouseEvent): void {
    event.stopPropagation();
    void openTaskLargeView(item.list, item.id, { tab: 'attach' });
  }
</script>

{#each KINDS as { kind, icon, count } (kind)}
  {@const state = attachState(item, kind)}
  {#if state.look === 'none'}
    <span class="tkm-attach-slot" aria-hidden="true"></span>
  {:else}
    {@const seen = state.look === 'lit' ? t('cplug.taskmanager.viewed.unseen', { count: state.fresh }) : t('cplug.taskmanager.viewed.all_seen')}
    
    <span class="tkm-attach" data-lit={state.look === 'lit' ? '' : undefined}>
      <IconButton label={`${t(count, { count: state.total })}, ${seen}`} {icon} iconSize={12} iconStroke={1.75} variant="quiet"
                  style={state.look === 'lit' ? '--_btn-ink: var(--oc-orange)' : undefined}
                  data-task-manager-attach={kind} data-task-manager-attach-for={item.id} data-lit={state.look === 'lit' ? '' : undefined} onclick={open} />
      <span class="tkm-attach-n" aria-hidden="true" data-task-manager-attach-n={kind}>{state.total}</span>
    </span>
  {/if}
{/each}

<style>
  @layer components {
    .tkm-attach,
    .tkm-attach-slot {
      --_slot: calc(var(--oc-ibtn-size, var(--oc-control-h-xs)) + 2ch);
      flex: none;
      width: var(--_slot);
      font-family: var(--oc-font);
      font-size: var(--oc-fs-micro);
    }

    .tkm-attach {
      display: inline-flex;
      align-items: center;
    }

    .tkm-attach-n {
      color: var(--oc-text-muted);
    }

    .tkm-attach[data-lit] .tkm-attach-n {
      color: var(--oc-orange);
    }

    .tkm-attach-slot {
      display: inline-block;
      height: var(--oc-ibtn-size, var(--oc-control-h-xs));
    }
  }
</style>

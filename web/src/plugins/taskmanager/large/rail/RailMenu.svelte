<script lang="ts">
  /* no longer holds */
  import { t } from '../../../sdk';
  import { AnchoredPopup, buttonAttrs, Select } from '../../../sdk/ui';
  import { statusKey, type TaskStatus } from '../task-bridge';
  import { RAIL_SORTS, RAIL_STATUSES, SORT_KEYS, SORT_LABEL_KEY } from './rail-model';
  import { chooseProject, rail, toggleStatus } from './rail-state.svelte';
  import type { RailChoice } from './rail-rows.svelte';

  let { anchor, projects, groups, sessions, onClose }: { anchor: HTMLElement | null; projects: RailChoice[]; groups: RailChoice[]; sessions: RailChoice[]; onClose: () => void } = $props();

  const sortOptions = $derived(RAIL_SORTS.map((sort) => ({ value: sort, label: t(SORT_KEYS[sort]) })));
  const withAll = (allKey: string, choices: RailChoice[]): RailChoice[] => [{ value: '', label: t(allKey) }, ...choices];
</script>

<AnchoredPopup class="lm" label={t('cplug.taskmanager.large.rail.menu')} {anchor} escape="document" {onClose} data-task-manager-large-menu>
  <label class="lm-row"><span>{t(SORT_LABEL_KEY)}</span>
    <Select size="sm" bind:value={rail.sort} options={sortOptions} aria-label={t(SORT_LABEL_KEY)} data-task-manager-large-sort />
  </label>
  <label class="lm-row"><span>{t('cplug.taskmanager.large.rail.project')}</span>
    <Select size="sm" value={rail.project} options={withAll('cplug.taskmanager.large.rail.project_all', projects)} aria-label={t('cplug.taskmanager.large.rail.project')}
            onchange={(event) => chooseProject(event.currentTarget.value)} data-task-manager-large-project />
  </label>
  {#if rail.project && groups.length > 0}
    <label class="lm-row"><span>{t('cplug.taskmanager.large.rail.group')}</span>
      <Select size="sm" bind:value={rail.group} options={withAll('cplug.taskmanager.large.rail.group_all', groups)} aria-label={t('cplug.taskmanager.large.rail.group')} data-task-manager-large-group />
    </label>
  {/if}
  <label class="lm-row"><span>{t('cplug.taskmanager.large.rail.session')}</span>
    <Select size="sm" bind:value={rail.session} options={withAll('cplug.taskmanager.large.rail.session_all', sessions)} aria-label={t('cplug.taskmanager.large.rail.session')} data-task-manager-large-session />
  </label>
  <div class="lm-chips" role="group" aria-label={t('cplug.taskmanager.large.rail.statuses')}>
    {#each RAIL_STATUSES.filter((status) => status !== 'scheduled') as status (status)}
      
      <button type="button" class="oc-chip" {...buttonAttrs('secondary', 'bare')} aria-pressed={rail.statuses.includes(status)} data-task-manager-large-status={status} onclick={() => toggleStatus(status)}>
        {t(statusKey(status as TaskStatus))}
      </button>
    {/each}
  </div>
</AnchoredPopup>

<style>
  @layer components {
    :global(.lm) { display: flex; flex-direction: column; gap: var(--oc-space-1-5); width: 15rem; max-width: calc(100vw - var(--oc-space-4)); padding: var(--oc-space-2) var(--oc-space-3); z-index: var(--oc-z-shell-popover); }
    .lm-row { display: flex; gap: var(--oc-space-2); align-items: center; justify-content: space-between; color: var(--oc-text-muted); font-size: var(--oc-fs-micro); letter-spacing: var(--oc-tracking-caps); text-transform: uppercase; }
    .lm-row > :global(select), .lm-row > :global(*:last-child) { flex: 0 1 9rem; min-width: 0; }
    .lm-chips { display: flex; flex-wrap: wrap; gap: var(--oc-space-1); padding-top: var(--oc-space-1); box-shadow: inset 0 1px 0 var(--oc-line-rule); }
  }
</style>

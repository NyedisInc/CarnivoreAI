<script lang="ts">
  import { t } from '../../sdk';
  import { Sparkline } from '../../sdk/ui';
  import type { ReaderFactValues } from './reader-model';
  import type { RailView } from './rail/rail-model';

  let { facts, days, layout = 'session' }: { facts: ReaderFactValues; days: number[]; layout?: RailView } = $props();
  const none = $derived(t('cplug.taskmanager.large.facts.none'));
</script>

{#snippet text(name: string, label: string, value: string)}
  <div class="rf-cell" data-fact={name}><dt>{label}</dt><dd class:rf-dim={!value}>{value || none}</dd></div>
{/snippet}
{#snippet issue()}
  <div class="rf-cell" data-fact="issue">
    <dt>{t('cplug.taskmanager.large.facts.issue')}</dt>
    <dd class:rf-dim={facts.issueNumber === null}>
      {#if facts.issueNumber !== null}<a href={facts.issueUrl} target="_blank" rel="noopener noreferrer" aria-label={t('cplug.taskmanager.github_issue.open', { number: facts.issueNumber })}>#{facts.issueNumber}</a>{:else}{none}{/if}
    </dd>
  </div>
{/snippet}
{#snippet last()}
  <div class="rf-cell" data-fact="activity">
    <dt>{t('cplug.taskmanager.large.facts.activity')}</dt>
    <dd><span>{facts.activity || none}</span><span class="rf-bar" role="img" aria-label={t('cplug.taskmanager.large.activity_aria')}><Sparkline values={days} height={14} gap={1} barWidth={3} /></span></dd>
  </div>
{/snippet}

<div class="rf rf--{layout}" data-task-manager-large-facts data-layout={layout} role="group" aria-label={t('cplug.taskmanager.large.facts.label')}>
  {#if layout === 'compact'}
    <dl class="rf-grp">
      {@render text('project', t('cplug.taskmanager.large.facts.project'), facts.project)}
      {@render text('owner', t('cplug.taskmanager.large.facts.owner'), facts.owner)}
      {@render text('wait', t('cplug.taskmanager.large.facts.wait'), facts.wait)}
      {@render text('next', t('cplug.taskmanager.large.facts.next'), facts.next)}
      {@render issue()}
      {@render last()}
    </dl>
  {:else}
    <section class="rf-grp" data-fact-group="status"><h3 class="rf-gl">{t('cplug.taskmanager.large.facts.group.status')}</h3>
      <dl>{@render text('state', t('cplug.taskmanager.large.facts.state'), facts.state)}{@render text('wait', t('cplug.taskmanager.large.facts.wait'), facts.wait)}{@render text('next', t('cplug.taskmanager.large.facts.next'), facts.next)}</dl></section>
    <section class="rf-grp" data-fact-group="who"><h3 class="rf-gl">{t('cplug.taskmanager.large.facts.group.who')}</h3>
      <dl>{@render text('owner', t('cplug.taskmanager.large.facts.owner'), facts.owner)}{@render text('project', t('cplug.taskmanager.large.facts.project'), facts.project)}</dl></section>
    <section class="rf-grp" data-fact-group="links"><h3 class="rf-gl">{t('cplug.taskmanager.large.facts.group.links')}</h3>
      <dl>{@render issue()}{@render text('boards', t('cplug.taskmanager.large.facts.boards'), facts.boards)}</dl></section>
    <section class="rf-grp" data-fact-group="time"><h3 class="rf-gl">{t('cplug.taskmanager.large.facts.group.time')}</h3>
      <dl>{@render text('opened', t('cplug.taskmanager.large.facts.opened'), facts.opened)}{@render last()}</dl></section>
  {/if}
</div>

<style>
  @layer components {
    .rf { margin: 0; padding: var(--oc-space-2) var(--oc-space-5); }
    .rf dl { display: flex; flex-direction: column; gap: var(--oc-space-0-5); margin: 0; }
    .rf-grp { margin: 0; padding: 0; min-width: 0; }
    .rf-gl { margin: 0 0 var(--oc-space-1); color: var(--oc-orange); font-size: var(--oc-fs-micro); font-weight: normal; letter-spacing: var(--oc-tracking-caps); text-transform: uppercase; }
    .rf-cell { display: flex; gap: var(--oc-space-3); min-width: 0; }
    dt { color: var(--oc-text-muted); font-size: var(--oc-fs-micro); letter-spacing: var(--oc-tracking-caps); text-transform: uppercase; }
    dd { display: flex; align-items: center; gap: var(--oc-space-2); margin: 0; overflow-wrap: anywhere; color: var(--oc-text-primary); font-family: var(--font-mono); font-size: var(--oc-fs-label); }
    .rf-dim { color: var(--oc-text-dim); }
    .rf-bar { display: inline-flex; }

    .rf--session { display: flex; flex-wrap: wrap; gap: var(--oc-space-2) 0; }
    .rf--session .rf-grp { padding: 0 var(--oc-space-4); box-shadow: inset 1px 0 0 var(--oc-line-rule); }
    .rf--session .rf-grp:first-child { padding-left: 0; box-shadow: none; }
    .rf--compact .rf-grp { display: flex; flex-direction: row; flex-wrap: wrap; gap: var(--oc-space-1) var(--oc-space-5); }
    .rf--compact .rf-cell { gap: var(--oc-space-2); align-items: center; }
    .rf--state { display: flex; flex-direction: column; gap: var(--oc-space-3); padding: var(--oc-space-3); }
    .rf--state .rf-cell { justify-content: space-between; }
  }
</style>

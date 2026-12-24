<script lang="ts">
  /* the Task Manager */
  import { roundOpener, t } from '../../sdk';
  import { buttonAttrs } from '../../sdk/ui';
  import { titleWhenTruncated } from '../../sdk/ui';
  import { Icon } from '../../sdk/ui';
  import TaskManagerMarkdown from '../TaskManagerMarkdown.svelte';
  import { webLink, type Resource, type Task } from '../task-manager-design/model';
  import { answeredOf } from './mk2-answered';
  import Mk2Crosstalk from './Mk2Crosstalk.svelte';
  import type { ComponentProps } from 'svelte';
  import type { TaskClock } from '../../sdk/index';
  import { linkTarget } from '../huddle-review';
  import { detailRowsOf } from './mk2-detail-rows';
  import SharedThumb from '../task-manager-design/SharedThumb.svelte';
  import TaskManagerFiles from '../TaskManagerFiles.svelte';
  import TaskManagerWait from '../TaskManagerWait.svelte';
  import TaskManagerRecords from '../TaskManagerRecords.svelte';

  let { task, item, onResource, onSource, detailed = false, large = false, clock = null, group = '', state = '' }: { task: Task; item: ComponentProps<typeof Mk2Crosstalk>['item']; onResource: (id: string) => void; onSource: (resource: Resource) => void; detailed?: boolean; large?: boolean; clock?: TaskClock | null; group?: string; state?: string } = $props();

  const answered = $derived(answeredOf(task.messages));
  async function openBoard(resource: Resource): Promise<void> {
    const round = resource.shared?.round;
    if (!round) return;
    try {
      await roundOpener()?.({ slug: round.slug, revision: round.revision });
    } catch {
    }
  }

  const boardOpens = (resource: Resource): boolean => resource.type === 'board' && !!resource.shared?.round && roundOpener() !== null;

  function openEntry(resource: Resource): void {
    if (boardOpens(resource)) void openBoard(resource);
    else onResource(resource.id);
  }

  const resources = $derived(task.shared ?? task.review?.resources ?? []);
  const more = $derived(large ? detailRowsOf(item, { clock, group, state }) : []);
  const reviewLink = $derived(large && item.review_link ? linkTarget(item.review_link.trim(), window.location) : null);
</script>

<div class="tm-details"><div class="tn-overline">{t('cplug.taskmanager.tm.details_task')}</div><div class="tn-md"><TaskManagerMarkdown text={task.original ?? task.text} /></div><dl><dt>{t('cplug.taskmanager.tm.project')}</dt><dd>{task.project}</dd><dt>{t('cplug.taskmanager.tm.agent')}</dt><dd>{task.agent}</dd>{#each more as row (row.id)}<dt>{t(row.labelKey)}</dt><dd data-mk2-detail={row.id}>{row.value}</dd>{/each}{#if task.parent}<dt>{t('cplug.taskmanager.tm.parent')}</dt><dd>{t('cplug.taskmanager.tm.task_n', { n: task.parent })}</dd>{/if}{#if answered}<dt>{t('cplug.taskmanager.tm.answered')}</dt><dd data-mk2-answered={answered.answered ? 'yes' : 'no'}>{answered.answered ? (answered.time ? t('cplug.taskmanager.tm.answered_yes_at', { time: answered.time }) : t('cplug.taskmanager.tm.answered_yes')) : t('cplug.taskmanager.tm.answered_no')}</dd>{/if}</dl>
  {#if task.githubIssue}<a class="tn-resource" use:titleWhenTruncated {...buttonAttrs('secondary', 'sm')} data-mk2-issue href={webLink(task.githubIssue.url)} target="_blank" rel="noopener noreferrer"><Icon name="github" size={12} strokeWidth={2} />{task.githubIssue.repo} #{task.githubIssue.number}<Icon name="external" size={12} strokeWidth={2} /></a>{/if}
  {#if reviewLink}<a class="tn-resource" use:titleWhenTruncated {...buttonAttrs('secondary', 'sm')} data-mk2-review-link href={reviewLink.href} target={reviewLink.kind === 'external' ? '_blank' : undefined} rel="noopener noreferrer"><Icon name={reviewLink.kind === 'external' ? 'external' : 'link'} size={12} strokeWidth={2} />{item.review_link}</a>{/if}
  
  <TaskManagerWait {item} watchedOnly />
  <TaskManagerRecords itemId={item.id} />
  {#if task.note}<div class="tn-overline">{t('cplug.taskmanager.tm.your_note')}</div><div class="tn-md"><TaskManagerMarkdown text={task.note} /></div>{/if}
  {#if item.from_inbox?.text}<div class="tn-overline">{t('cplug.taskmanager.tm.add_box_words')}</div><div class="tn-md" data-mk2-add-box-words><TaskManagerMarkdown text={item.from_inbox.text} /></div>{/if}
  <div class="tn-line between"><span class="tn-overline">{t('cplug.taskmanager.tm.shared_here')}</span><span class="tn-subtle">{t('cplug.taskmanager.tm.shared_count', { n: resources.length })}</span></div>
  <div class="tm-shared-list">{#each resources as resource}
    <div class="tm-shared-item" data-task-manager-shared={resource.type}><button type="button" class="tm-shared-open" data-btn="row" onclick={() => openEntry(resource)}>
      {#if resource.type === 'image' && resource.shared?.file}<SharedThumb itemId={task.id} fileId={resource.shared.file.id} />{:else}<Icon name={resource.type === 'board' ? 'components' : resource.type === 'link' ? 'link' : 'docs'} size={16} strokeWidth={2} />{/if}
      <span><span>{resource.name}</span><small>{t(`cplug.taskmanager.tm.kind_${resource.type ?? 'page'}`)} · {resource.rev ?? t('cplug.taskmanager.tm.rev_current')}{resource.unavailable ? ` · ${t('cplug.taskmanager.tm.unavailable')}` : ''}</small></span>
    </button>{#if boardOpens(resource)}<button type="button" class="tn-chip" data-task-manager-open-board={resource.shared?.round?.slug} {...buttonAttrs('secondary', 'sm')} aria-label={t('cplug.taskmanager.tm.open_board_named', { name: resource.name })} title={t('cplug.taskmanager.tm.open_board_named', { name: resource.name })} onclick={() => void openBoard(resource)}><Icon name="external" size={12} strokeWidth={2} /></button>{/if}{#if Number.isInteger(resource.source)}<button type="button" class="tn-chip" use:titleWhenTruncated {...buttonAttrs('secondary', 'sm')} aria-label={t('cplug.taskmanager.tm.view_named_in_conversation', { name: resource.name })} onclick={() => onSource(resource)}><Icon name="chat" size={12} strokeWidth={2} /></button>{/if}</div>
    {#if large && resource.type === 'image' && resource.shared?.file}<div class="tm-shared-picture" data-task-manager-shared-picture><TaskManagerFiles itemId={task.id} files={[resource.shared.file]} large /></div>{/if}
  {:else}<p class="tn-subtle">{t('cplug.taskmanager.tm.no_shared')}</p>{/each}</div>
  {#if task.review && (task.review.checks.length || task.review.history.length)}<details open={detailed}><summary>{t('opscenter.cell.task_manager_mk2.review_history')}</summary>{#each task.review.checks as check}<div class="tn-history-event">{t(check.checked ? 'opscenter.cell.task_manager_mk2.check_approved' : 'opscenter.cell.task_manager_mk2.check_outstanding')} · {check.label} · r{check.version}</div>{/each}{#each task.review.history as line}<div class="tn-history-event">{line}</div>{/each}</details>{/if}
  <Mk2Crosstalk {item} />
</div>

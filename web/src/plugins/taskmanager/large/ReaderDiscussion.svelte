<script lang="ts">
  import { tick } from 'svelte';
  import { TaskAgeClock, t } from '../../sdk';
  import { isApproved, listNameOf, reviewOf, TaskReply, TaskReview, wrapperParts, type TaskItem } from './task-bridge';
  import { listLabel } from '../task-manager-schedule-project';
  import { stepsOfItem } from '../task-manager-steps.svelte';
  import { taskOf } from '../task-manager-design/adapter';
  import { inspectionOf } from '../task-manager-design/inspection.svelte';
  import { decisionKeys } from '../chat/chat-model';
  import TaskManagerRowPosts from '../TaskManagerRowPosts.svelte';
  import PeekReplacedAnswers from '../peek/PeekReplacedAnswers.svelte';
  import Mk2Discussion from '../mk2/Mk2Discussion.svelte';
  import Mk2SharedViewer from '../mk2/Mk2SharedViewer.svelte';
  import Mk2ReviewChecks from '../mk2/Mk2ReviewChecks.svelte';
  import { actionableIdOf } from '../mk2/mk2-task-tabs';
  import type { Resource } from '../task-manager-design/model';
  import { largeView } from './large-view-state.svelte';
  import { rail } from './rail/rail-state.svelte';
  import '../mk2/mk2-design.css';

  let { item }: { item: TaskItem } = $props();

  const ages = new TaskAgeClock();
  $effect(() => ages.hold());
  const project = $derived(listLabel(item.list, listNameOf(item.list)));
  const task = $derived(taskOf({ item, project, list: item.list }, { steps: stepsOfItem(item.list, item.id), clock: ages.wording() }));
  const view = $derived(inspectionOf(task.id, () => task.messages, 'large'));

  const review = $derived(reviewOf(item));
  const actionable = $derived(actionableIdOf(item));
  const showCard = $derived(!isApproved(item.state) && ((review !== null && actionable === null) || actionable !== null));

  const source = $derived(largeView.message === null ? -1 : task.messages.findIndex((m) => m.id === String(largeView.message)));
  let host: HTMLElement | undefined = $state();
  let viewer = $state<Resource | null>(null);
  let resourceVersion = $state('');

  function openResource(id: string): void {
    const found = (task.shared ?? task.review?.resources ?? []).find((r) => r.id === id);
    if (!found) return;
    viewer = found;
    resourceVersion = found.rev ?? '';
  }

  $effect(() => {
    const wanted = largeView.message;
    if (wanted === null || source < 0) return;
    void tick().then(() => {
      const el = host?.querySelector<HTMLElement>(`[data-message-index="${source}"]`);
      if (!el) return;
      el.removeAttribute('data-large-pulse');
      void el.offsetWidth;
      el.setAttribute('data-large-pulse', '');
      el.addEventListener('animationend', () => el.removeAttribute('data-large-pulse'), { once: true });
      largeView.message = null;
    });
  });
</script>


<div class="rd mk2-design" data-mk2-large data-mk2-reader bind:this={host} data-task-manager-large-discussion={item.id}>
  <PeekReplacedAnswers {item} shown={actionable} />
  {#if showCard}
    <section class="rd-needs" data-task-manager-large-needs aria-label={t('cplug.taskmanager.large.needs')}>
      {#if review && actionable === null}<TaskReview block={review} id={item.id} issue={item.github_issue} foldAll unfolded />{/if}
      {#if actionable !== null}<TaskManagerRowPosts {item} parts={wrapperParts('opened', item)} only={actionable} unfolded oneLine formOpen />{/if}
      <Mk2ReviewChecks {item} />
    </section>
  {/if}
  {#if viewer}
    <Mk2SharedViewer itemId={task.id} resource={viewer} backTab="discussion" bind:version={resourceVersion} onBack={() => { viewer = null; }} onSource={() => { viewer = null; }} />
  {:else}
    <Mk2Discussion {task} {view} {source} detailed newest whole metaColumn={rail.view === 'compact'} onResource={openResource} />
  {/if}
  {#if !decisionKeys(item)}<div class="rd-reply" data-task-manager-large-reply={item.id}><TaskReply {item} keepDraft /></div>{/if}
</div>

<style>
  @layer components {
    .rd { display: flex; flex-direction: column; gap: var(--oc-space-4); min-width: 0; }
    .rd-needs { display: flex; flex-direction: column; gap: var(--oc-space-3); padding: var(--oc-space-3); box-shadow: inset 0 0 0 1px var(--oc-line-hairline); }
    .rd-reply { margin-top: var(--oc-space-2); }
  }
</style>

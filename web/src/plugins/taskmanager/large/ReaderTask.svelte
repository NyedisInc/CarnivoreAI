<script lang="ts">
  /* and the three */
  import { onMount, setContext, untrack } from 'svelte';
  import { State } from '../../sdk/ui';
  import { ageWords, t } from '../../sdk';
  import { isApproved, listNameOf, stateKey, tasksOnScreen } from './task-bridge';
  import { groupsOf } from '../task-manager-groups.svelte';
  import { listLabel } from '../task-manager-schedule-project';
  import { waitLine } from '../task-manager-wait';
  import { nextLine } from './reader-next';
  import TaskManagerWait from '../TaskManagerWait.svelte';
  import TaskManagerRecords from '../TaskManagerRecords.svelte';
  import { issueNumber } from '../task-manager-github-issue';
  import { stateWords } from '../mk2/mk2-detail-rows';
  import { subtasksOf } from '../mk2/mk2-subtasks';
  import Mk2Frame from '../mk2/Mk2Frame.svelte';
  import type { Mk2ViewHolder } from '../mk2/mk2-view-context';
  import { createPeekFeed } from '../peek/peek-feed.svelte';
  import { PEEK_CONTEXT, type PeekContext } from '../peek/peek-context';
  import { clearPeekNotice, peekNoticeOf, trackPeekNotice } from '../peek/peek-notices.svelte';
  import TaskManagerTickConfirm from '../TaskManagerTickConfirm.svelte';
  import { usePlace } from '../tick-place';
  import { closeTickConfirm } from '../task-manager-tick-confirm.svelte';
  import { largeView, selectTask, type ReaderTab } from './large-view-state.svelte';
  import { createDossierFeed } from './reader-feeds.svelte';
  import { activityBuckets, dayWords, lastActivity, sessionCount, tabCounts, writerCounts, type ReaderFactValues } from './reader-model';
  import { sessionLabelOfKey } from './reader-sessions.svelte';
  import { rail } from './rail/rail-state.svelte';
  import ReaderHead from './ReaderHead.svelte';
  import ReaderFacts from './ReaderFacts.svelte';
  import ReaderTabs from './ReaderTabs.svelte';
  import ReaderDiscussion from './ReaderDiscussion.svelte';
  import ReaderProgress from './ReaderProgress.svelte';
  import ReaderAttach from './ReaderAttach.svelte';
  import ReaderProof from './ReaderProof.svelte';
  import ReaderBlockers from './ReaderBlockers.svelte';
  import ReaderSessions from './ReaderSessions.svelte';
  import ReaderHistory from './ReaderHistory.svelte';
  import ReaderLinks from './ReaderLinks.svelte';
  import ReaderCrosstalk from './ReaderCrosstalk.svelte';
  import { createTrailFeed } from '../crosstalk-trail-feed.svelte';
  import './large-layout.css';

  let { list, id }: { list: string; id: number } = $props();

  closeTickConfirm();
  usePlace();
  const feed = createPeekFeed(untrack(() => id));
  const dossier = createDossierFeed(untrack(() => id));
  const holder: Mk2ViewHolder = $state({ view: null });
  setContext<PeekContext>(PEEK_CONTEXT, {
    landed: (answer) => { clearPeekNotice(untrack(() => id)); feed.landed(answer); },
    reread: () => { clearPeekNotice(untrack(() => id)); void feed.load(); },
  });
  trackPeekNotice(untrack(() => id));
  onMount(() => {
    void feed.load();
    void dossier.load();
    return () => { feed.dispose(); dossier.dispose(); };
  });

  const item = $derived(feed.item);
  const project = $derived(listLabel(item?.list ?? list, listNameOf(item?.list ?? list)));
  const group = $derived(item?.group ? (groupsOf(item.list).find((g) => g.id === item.group)?.name ?? '') : '');
  const stateWord = $derived(item ? stateWords(isApproved(item.state), item.closure?.outcome, t(stateKey(item.state))) : '');
  const ownerKey = $derived(item?.owner_session_key ?? '');
  const writers = $derived(item ? writerCounts(item.thread, dossier.actors) : new Map<string, number>());
  const fresh = $derived((item?.attached?.boards_new ?? 0) + (item?.attached?.files_new ?? 0));
  const last = $derived(item ? lastActivity(item, dossier.lineage) : 0);
  const words = { t, due: { today: t('cplug.taskmanager.schedule.today'), tomorrow: t('cplug.taskmanager.schedule.tomorrow') } };
  const facts = $derived<ReaderFactValues>({
    state: stateWord,
    project,
    boards: (item?.attached?.boards_new ?? 0) > 0 ? t('cplug.taskmanager.large.facts.boards_new', { n: item?.attached?.boards_new ?? 0 }) : '',
    opened: dayWords(item?.created_at ?? 0),
    owner: ownerKey ? sessionLabelOfKey(ownerKey, t('cplug.taskmanager.large.sessions.not_running')) : '',
    wait: item ? waitLine(item, new Date(), words).on : '',
    next: item ? nextLine(item, new Date(), words) : '',
    issueNumber: issueNumber(item?.github_issue),
    issueUrl: item?.github_issue ?? '',
    activity: last ? t('cplug.taskmanager.large.facts.ago', { age: ageWords(last * 1000, Date.now(), false) }) : '',
  });
  const days = $derived(item ? activityBuckets(item, dossier.lineage, Math.floor(Date.now() / 1000)) : []);
  const trail = createTrailFeed(() => id);
  const counts = $derived(item ? tabCounts({
    item, lineage: dossier.lineage, actors: dossier.actors, waits: dossier.waits,
    subtasks: subtasksOf(item.id, tasksOnScreen()).length,
    sessions: sessionCount(ownerKey, item.tagged_session_key ?? '', writers),
  }) : {});
  const tabBadges = $derived({ ...counts, crosstalk: trail.rows.length });
  const said = $derived(peekNoticeOf(id));
  const idBase = $derived(`tm-large-${id}`);

  function jump(message: number): void { selectTask(list, id, 'discussion', message); }
  function pick(tab: ReaderTab): void { largeView.tab = tab; }
</script>

<div class="lv" class:lv--side={rail.view === 'state'} data-task-manager-large-task={id} data-view={rail.view}>
  {#if item}
    <Mk2Frame projectColors={false} statusBar={false} hiddenStatuses={[]} onShowAll={() => {}} taskState="detailed" view={holder}>
      <div class="lv-main">
        <ReaderHead {item} {project} {group} state={stateWord} owner={facts.owner} activity={facts.activity} layout={rail.view} />
        <div class="lv-sticky">
          {#if rail.view !== 'state'}<ReaderFacts {facts} {days} layout={rail.view} />{/if}
          <ReaderTabs tab={largeView.tab} counts={tabBadges} {fresh} onSelect={pick} {idBase} />
        </div>
        <div class="lv-body" role="tabpanel" id={`${idBase}-panel-${largeView.tab}`} aria-labelledby={`${idBase}-tab-${largeView.tab}`} data-task-manager-large-tab={largeView.tab}>
          {#if largeView.tab === 'discussion'}<ReaderDiscussion {item} />
          {:else if largeView.tab === 'progress'}<ReaderProgress {item} lineage={dossier.lineage} onJump={jump} />
          {:else if largeView.tab === 'attach'}<ReaderAttach {item} onJump={jump} />
          {:else if largeView.tab === 'proof'}<ReaderProof {item} onJump={jump} />
          {:else if largeView.tab === 'blockers'}<ReaderBlockers {item} waits={dossier.waits} blockers={dossier.blockers} />
          {:else if largeView.tab === 'sessions'}<ReaderSessions {item} actors={dossier.actors} />
          {:else if largeView.tab === 'crosstalk'}<ReaderCrosstalk rows={trail.rows} />
          {:else if largeView.tab === 'history'}<ReaderHistory lineage={dossier.lineage} actors={dossier.actors} />
          {:else}<ReaderLinks {item} onJump={jump} /><TaskManagerWait {item} watchedOnly /><TaskManagerRecords itemId={item.id} />{/if}
        </div>
      </div>
      {#if rail.view === 'state'}<aside class="lv-side" data-task-manager-large-side><ReaderFacts {facts} {days} layout="state" /></aside>{/if}
    </Mk2Frame>
  {:else if feed.status === 'gone'}
    <State title={t('cplug.taskmanager.large.gone')} data-task-manager-large-gone />
  {:else if feed.status === 'error'}
    <State kind="error" title={t('cplug.taskmanager.peek.failed', { reason: feed.error })} actionLabel={t('cplug.taskmanager.peek.retry')} onAction={() => void feed.load()} data-task-manager-large-failed />
  {:else}
    <State kind="loading" />
  {/if}
  {#if said}<State kind="warn" inline title={said} data-task-manager-large-notice />{/if}
  <TaskManagerTickConfirm />
</div>

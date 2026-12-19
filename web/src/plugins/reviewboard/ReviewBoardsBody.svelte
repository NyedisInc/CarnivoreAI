<script lang="ts">
  /* could not be read */
  import { onMount } from 'svelte';
  import { announceFailure, openPages, projectColorOf, projectColorVar, projectIdOfKey, familyOf, projectNameOfKey, resourcePush, t } from '../sdk';
  import { Field } from '../sdk/ui';
  import { TASK_MANAGER_LIST_FAMILY, followTaskManagerDelta } from '../sdk/task-manager-delta';
  import BoardsGroup from './BoardsGroup.svelte';
  import { fetchBoards, openRound } from './board-api';
  import { NO_PROJECT, boardMatches, groupBoards, openBoardSlugs, projectLabel } from './board-groups';
  import { BOARDS_TOPIC, type BoardListRow } from './board-model';
  import { boardTasksMoved, shownTaskIds } from './closed-reviews-delta';
  import './board.css';

  const POLL_MS = 30000;
  const NO_COLOR = projectColorVar(null);

  let boards = $state<BoardListRow[]>([]);
  let loaded = $state(false);
  let failed = $state(false);
  let query = $state('');
  let foldedProjects = $state<ReadonlySet<string>>(new Set());
  let openedClosed = $state<ReadonlySet<string>>(new Set());
  /* an older answer */
  let generation = 0;

  const groups = $derived(groupBoards(boards.filter((b) => boardMatches(b, query))));
  const opened = $derived(openBoardSlugs((openPages.data ?? []).map((p) => p.key)));

  async function load(): Promise<void> {
    const mine = ++generation;
    try {
      const answer = await fetchBoards();
      if (mine !== generation) return;
      boards = answer.boards ?? [];
      failed = false;
    } catch (err) {
      if (mine !== generation) return;
      console.warn('reviewboard: boards read failed', { error: err instanceof Error ? err.message : String(err) });
      failed = true;
    } finally {
      if (mine === generation) loaded = true;
    }
  }

  function open(board: BoardListRow): void {
    openRound({ slug: board.slug }).catch((err: unknown) => {
      console.warn('reviewboard: open board failed', { slug: board.slug, error: err instanceof Error ? err.message : String(err) });
      announceFailure(t('cplug.reviewboard.closed.open_failed'));
    });
  }

  function flip(set: ReadonlySet<string>, key: string): ReadonlySet<string> {
    const next = new Set(set);
    if (!next.delete(key)) next.add(key);
    return next;
  }

  function colorOf(key: string): string {
    const id = projectIdOfKey(key);
    return id === null ? NO_COLOR : projectColorVar(projectColorOf(id));
  }

  onMount(() => {
    void load();
    const stopBoards = resourcePush().pushOrPoll(() => void load(), POLL_MS, [BOARDS_TOPIC]);
    const stopTasks = followTaskManagerDelta({
      touches: (delta) => boardTasksMoved(delta, shownTaskIds(boards)),
      fallback: (topic) => familyOf(topic) === TASK_MANAGER_LIST_FAMILY,
      refresh: () => void load(),
    });
    return () => {
      stopBoards();
      stopTasks();
    };
  });
</script>

<div class="rb-bl" data-review-boards>
  <div class="rb-bl-filter"><Field variant="search" block label={t('cplug.reviewboard.list.filter')} bind:value={query} placeholder={t('cplug.reviewboard.list.filter')} data-board-list-filter /></div>
  {#if !loaded}
    <p class="rb-note" role="status">{t('cplug.reviewboard.list.loading')}</p>
  {:else if failed && boards.length === 0}
    <p class="rb-note rb-note--error" role="status" data-board-list-failed>{t('cplug.reviewboard.list.failed')}</p>
  {:else if groups.length === 0}
    <p class="rb-note" data-board-list-empty>{t(boards.length === 0 ? 'cplug.reviewboard.page.no_boards' : 'cplug.reviewboard.list.no_match')}</p>
  {:else}
    {#each groups as group (group.key)}
      <BoardsGroup
        {group} label={projectLabel(group.key, projectNameOfKey, t('cplug.reviewboard.list.no_project'))} color={group.key === NO_PROJECT ? NO_COLOR : colorOf(group.key)}
        {opened} folded={foldedProjects.has(group.key)} closedFolded={!openedClosed.has(group.key)}
        ontoggle={() => (foldedProjects = flip(foldedProjects, group.key))} onclosedtoggle={() => (openedClosed = flip(openedClosed, group.key))} onopen={open}
      />
    {/each}
    {#if failed}<p class="rb-note rb-note--error" role="status" data-board-list-failed>{t('cplug.reviewboard.list.failed')}</p>{/if}
  {/if}
</div>

<style>
  @layer components {
    .rb-bl {
      display: flex;
      flex-direction: column;
      min-height: 0;
      overflow-y: auto;
      font-family: var(--font-mono);
      font-size: var(--oc-fs-body);
    }

    .rb-bl-filter {
      padding: var(--oc-space-2) var(--oc-space-3);
    }
  }
</style>

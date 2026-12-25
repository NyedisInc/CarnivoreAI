<script lang="ts">
  import Button from '../base/Button.svelte';
  import Segmented from '../base/Segmented.svelte';
  import './control-center.css';
  import { openSession, sessions } from '../../opscenter/api';
  import type { SessionInfo } from '../../opscenter/api/types';
  import StatusLed from '../StatusLed.svelte';
  import Tabs, { type TabDef } from '../../opscenter/ui/Tabs.svelte';
  import { rowFor } from '../../opscenter/cells/terminal-viewer/meta';
  import { elapsed } from '../../opscenter/lib/format';
  import { t } from '../i18n/index.svelte';
  import { measuredRows, secondsSince, stalledText, type SubagentRow } from '../subagents/subagents';
  import { readSessionWork } from '../session-stats/session-work';
  import { emptyMessage, fetchTimers, type SessionTimers } from '../timers/timers';
  import { splitTimers, type TimerLine } from '../timers/timer-times';
  import {
    processesEmpty,
    stopMessage,
    terminateProcess,
    type BackgroundProcess,
    type SessionBackgroundWork,
  } from '../background-work/background-work';
  import {
    batchMessage,
    interruptMessage,
    interruptSession,
    listedAgents,
    processesOf,
    refreshKey,
    terminateAll,
    leftoverRows,
    processText,
    stopLeftovers,
    revealInside,
    workCounts,
    CONTROL_SECTIONS,
    type ControlSection,
  } from './control-center';
  import { isRemoteRow, openPort, portLines } from './ports';
  import { spawnedChildrenOf, spawnedStatusKey, type SpawnedAgentRow } from './spawned-agents';

  let {
    sessionId,
    focus = null,
    layout = 'columns',
  }: { sessionId: string; focus?: ControlSection | null; layout?: 'columns' | 'accordion' | 'tabs' | 'owner-list' } = $props();

  // svelte-ignore state_referenced_locally
  let openAccordion = $state<ControlSection>(focus ?? CONTROL_SECTIONS[0]!);
  function sectionOpen(section: ControlSection): boolean {
    return (layout !== 'accordion' && layout !== 'tabs') || openAccordion === section;
  }
  function headerVisible(section: ControlSection): boolean {
    return layout !== 'tabs' || openAccordion === section;
  }

  let ownerFilter = $state<'all' | 'agents' | 'shells' | 'timers'>('all');

  let timers = $state<SessionTimers | null>(null);
  let agentRows = $state<SubagentRow[] | null>(null);
  let work = $state<SessionBackgroundWork | null>(null);
  let failed = $state<Partial<Record<ControlSection, string>>>({});
  let notice = $state<Partial<Record<ControlSection, string>>>({});
  let armed = $state<string | null>(null);
  let busy = $state(false);
  let nowMs = $state(Date.now());
  let root = $state<HTMLElement | null>(null);

  const listingRow = $derived(rowFor(sessions.data, sessionId) as Record<string, unknown> | null);
  const key = $derived(refreshKey(listingRow));
  const spawned = $derived(spawnedChildrenOf(sessions.data, listingRow as SessionInfo | null));
  /* the pushed listing */
  const ports = $derived(portLines(listingRow));
  const portsRemote = $derived(isRemoteRow(listingRow));
  const timerLines = $derived(splitTimers(timers?.timers ?? [], nowMs));
  const liveTimers = $derived(timerLines.live.length);
  let historyOpen = $state(false);
  const agents = $derived(agentRows ? listedAgents(agentRows, work) : null);
  const processes = $derived(work?.state === 'ok' ? work.processes : []);
  const leftovers = $derived(leftoverRows(processes));
  const counts = $derived(workCounts(agentRows, work));
  const agentsBadge = $derived(spawned.length > 0 ? (counts.agents ?? 0) + spawned.length : counts.agents);
  const sectionTabs = $derived<TabDef[]>(CONTROL_SECTIONS.map((section) => ({
    id: section,
    label: t(`control_center.section.${section}`),
    badge: section === 'timers' ? (timers ? liveTimers : null) : section === 'agents' ? agentsBadge
      : section === 'ports' ? ports.length : counts.shells,
  })));
  const processesNote = $derived(work ? processesEmpty(work) : null);
  const unownedProcesses = $derived(
    processes.filter((p) => !p.agent_id || !(agents ?? []).some((a) => a.id === p.agent_id)),
  );

  let generation = 0;
  async function readAll(force = false): Promise<void> {
    const mine = ++generation;
    const [tm, { subagents: ag, work: bw }] = await Promise.all([
      Promise.allSettled([fetchTimers(sessionId)]).then(([r]) => r), readSessionWork(sessionId, key, { force })]);
    if (mine !== generation) return;
    nowMs = Date.now();
    const why = (r: PromiseRejectedResult): string => (r.reason as Error)?.message ?? String(r.reason);
    const next: Partial<Record<ControlSection, string>> = {};
    if (tm.status === 'fulfilled') timers = tm.value;
    else next.timers = t('timers.list.failed', { reason: why(tm) });
    if (ag.status === 'fulfilled') {
      agentRows = measuredRows(ag.value);
      if (agentRows === null) next.agents = t('subagents.list.unchecked');
    } else next.agents = t('subagents.list.failed', { reason: why(ag) });
    if (bw.status === 'fulfilled') work = bw.value;
    else next.processes = t('background_work.list.failed', { reason: why(bw) });
    failed = next;
  }

  $effect(() => {
    void key;
    void readAll();
  });
  $effect(() => () => { generation += 1; });

  $effect(() => {
    const section = focus;
    if (!section) return;
    if (layout === 'accordion' || layout === 'tabs') { openAccordion = section; return; }
    if (!root) return;
    const el = root.querySelector<HTMLElement>(`[data-scc-section="${section}"]`);
    if (el) revealInside(root, el);
  });

  function age(iso: string | null): string {
    const seconds = secondsSince(iso, nowMs);
    return seconds === null ? t('opscenter.value.not_measured') : elapsed(seconds);
  }

  function arm(what: string, section: ControlSection): void {
    armed = what;
    notice = { ...notice, [section]: undefined };
  }

  async function act(section: ControlSection, run: () => Promise<string>): Promise<void> {
    busy = true;
    try {
      notice = { ...notice, [section]: await run() };
    } finally {
      busy = false;
      armed = null;
    }
    await readAll(true);
  }

  const stopOne = (row: BackgroundProcess) => act('processes', () =>
    terminateProcess(sessionId, row).then(stopMessage, stopMessage));
  const stopMany = (section: ControlSection, rows: BackgroundProcess[]) => act(section, () =>
    terminateAll(sessionId, rows).then(batchMessage, batchMessage));
  const stopLeft = () => act('processes', () =>
    stopLeftovers(sessionId, leftovers).then(batchMessage, batchMessage));
  const interrupt = () => act('agents', () =>
    interruptSession(sessionId).then(interruptMessage, interruptMessage));

  function onKeydown(event: KeyboardEvent): void {
    if (event.key !== 'Escape' || armed === null) return;
    event.preventDefault();
    event.stopPropagation();
    armed = null;
  }
</script>


{#snippet timerRow(line: TimerLine)}
  <li class="scc-row" data-scc-timer={line.live ? 'live' : 'ended'}>
    <span class="scc-type">{line.lead}</span>
    <span class="scc-text">{line.prompt}</span>
    <span class="scc-num" data-live={line.live ? 'true' : 'false'}>{line.when}</span>
  </li>
{/snippet}


{#snippet confirm(ask: string, yes: string, run: () => void)}
  <div class="scc-confirm" role="group">
    <span class="scc-ask">{ask}</span>
    <span class="scc-answers">
      <Button variant="danger" size="sm" disabled={busy} onclick={run}
        >{busy ? t('background_work.stop.stopping') : yes}</Button>
      <Button size="sm" disabled={busy}
        onclick={() => { armed = null; }}>{t('background_work.stop.cancel')}</Button>
    </span>
  </div>
{/snippet}


{#snippet processCells(p: BackgroundProcess)}
  <span class="scc-type">{p.task_id ?? t('background_work.process.shell')}</span>
  <span class="scc-text">{processText(p)}</span>
  <span class="scc-num">{age(p.started_at)}</span>
  {#if armed !== `proc:${p.pid}`}
    <Button variant="danger" size="sm" data-scc-stop disabled={busy}
      onclick={() => arm(`proc:${p.pid}`, 'processes')}>{t('background_work.stop.arm')}</Button>
  {/if}
{/snippet}


{#snippet leftoverAction()}
  {#if leftovers.length > 0}
    {#if armed === 'leftovers'}
      {@render confirm(t('control_center.processes.leftovers_ask', { count: leftovers.length }),
        t('control_center.processes.leftovers_yes'), () => void stopLeft())}
    {:else}
      <Button variant="danger" size="sm" data-scc-leftovers disabled={busy}
        onclick={() => arm('leftovers', 'processes')}>{t('control_center.processes.leftovers')}</Button>
    {/if}
  {/if}
{/snippet}


{#snippet processConfirm(p: BackgroundProcess)}
  {#if armed === `proc:${p.pid}`}
    {@render confirm(t('background_work.stop.ask', { pid: String(p.pid), count: p.children }),
      t('background_work.stop.yes'), () => void stopOne(p))}
  {/if}
{/snippet}


{#snippet spawnedCells(row: SpawnedAgentRow)}
  <span class="scc-type scc-spawned-status" data-spawned-state={row.inProgress ? 'active' : 'idle'}>
    <StatusLed status={row.status} size="8px" />
    <span>{t(spawnedStatusKey(row.status))}</span>
  </span>
  <span class="scc-text scc-spawned-main">
    <Button
      variant="quiet"
      size="bare"
      data-scc-spawned-open={row.sessionId}
      title={t('control_center.spawned.open_title', { name: row.name })}
      onclick={() => openSession(row.sessionId, row.tmuxSession, { gesture: true })}
    >{row.name}</Button>
    {#if row.model}<span class="scc-spawned-model">{row.model}</span>{/if}
  </span>
  <span class="scc-num">{age(row.createdAt)}</span>
{/snippet}


{#snippet agentCells(row: SubagentRow, own: BackgroundProcess[], quietWhenNone: boolean)}
  <span class="scc-type">{row.agent_type ?? t('subagents.list.type_unknown')}</span>
  <span class="scc-text">{row.description ?? t('subagents.list.no_description')}</span>
  {@const stalled = stalledText(row, nowMs)}
  <span class="scc-num" class:scc-num--stalled={stalled !== null}>{stalled ?? (row.status === 'running' ? age(row.started_at) : t('control_center.agents.finished'))}</span>
  {#if own.length > 0 && armed !== `agent:${row.id}`}
    <Button variant="danger" size="sm" data-scc-stop disabled={busy}
      onclick={() => arm(`agent:${row.id}`, 'agents')}>{t('background_work.stop.arm')}</Button>
  {:else if own.length === 0 && quietWhenNone}
    <span class="scc-quiet">{t('control_center.agents.no_shells')}</span>
  {/if}
{/snippet}


{#snippet agentConfirm(row: SubagentRow, own: BackgroundProcess[])}
  {#if armed === `agent:${row.id}`}
    {@render confirm(t('control_center.agents.stop_ask', { count: own.length }), t('background_work.stop.yes'),
      () => void stopMany('agents', own))}
  {/if}
{/snippet}

{#snippet head(section: ControlSection, count: number | null, action: string | null, what: string)}
  
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <header class="scc-head" data-scc-toggle={layout === 'accordion' ? 'true' : 'false'}
    role={layout === 'accordion' ? 'button' : undefined}
    tabindex={layout === 'accordion' ? 0 : undefined}
    aria-expanded={layout === 'accordion' ? (sectionOpen(section) ? 'true' : 'false') : undefined}
    onclick={() => { if (layout === 'accordion') openAccordion = section; }}
    onkeydown={(event) => {
      if (layout !== 'accordion' || (event.key !== 'Enter' && event.key !== ' ')) return;
      event.preventDefault();
      openAccordion = section;
    }}>
    <h3 class="scc-label">{t(`control_center.section.${section}`)}</h3>
    {#if count !== null}<span class="scc-count">{count}</span>{/if}
    {#if action && armed !== what}
      <Button variant="danger" size="sm" data-scc-act disabled={busy}
        onclick={() => arm(what, section)}>{action}</Button>
    {/if}
  </header>
{/snippet}


{#snippet tabsRail()}
  <Tabs tabs={sectionTabs} active={openAccordion} onSelect={(id) => { openAccordion = id as ControlSection; }}
    label={t('control_center.label')} idBase="scc" class="scc-tabs" />
{/snippet}


{#snippet ownerList()}
  {@const chipCount = (kind: 'all' | 'agents' | 'shells' | 'timers') =>
    kind === 'all' ? spawned.length + (agents?.length ?? 0) + processes.length + liveTimers
      : kind === 'agents' ? spawned.length + (agents?.length ?? 0)
      : kind === 'shells' ? processes.length
      : liveTimers}
  <div class="scc-owner-toolbar">
    <Segmented label={t('control_center.owner.filter_label')} value={ownerFilter} data-scc-owner-filter
      options={(['all', 'agents', 'shells', 'timers'] as const).map((kind) => ({
        value: kind, label: `${t(`control_center.owner.chip.${kind}`)} ${chipCount(kind)}`, attrs: { 'data-scc-owner-chip': kind },
      }))}
      onchange={(next) => { ownerFilter = next as typeof ownerFilter; }} />
    <div class="scc-owner-actions">
      {#if armed === 'all:agents'}
        {@render confirm(t('control_center.agents.all_ask'), t('control_center.agents.all_yes'), () => void interrupt())}
      {:else if agents && agents.some((a) => a.status === 'running')}
        <Button variant="danger" size="sm" data-scc-act disabled={busy} onclick={() => arm('all:agents', 'agents')}>{t('control_center.agents.all')}</Button>
      {/if}
      {#if armed === 'all:processes'}
        {@render confirm(t('control_center.processes.all_ask', { count: processes.length }), t('control_center.processes.all_yes'),
          () => void stopMany('processes', processes))}
      {:else if processes.length > 0}
        <Button variant="danger" size="sm" data-scc-act disabled={busy} onclick={() => arm('all:processes', 'processes')}>{t('control_center.processes.all')}</Button>
      {/if}
      {@render leftoverAction()}
    </div>
  </div>
  {#if notice.agents}<p class="scc-note scc-notice" role="status">{notice.agents}</p>{/if}
  {#if notice.processes}<p class="scc-note scc-notice" role="status">{notice.processes}</p>{/if}
  <ul class="scc-owner-list" data-scc-section="agents">
    {#if ownerFilter === 'all' || ownerFilter === 'timers'}
      {#each timerLines.live as line (line.id)}
        <li class="scc-row" data-scc-kind="timers">
          <span class="scc-owner-kind">{t('control_center.owner.kind.timers')}</span>
          {@render timerRow(line)}
        </li>
      {/each}
    {/if}
    {#if ownerFilter === 'all' || ownerFilter === 'agents' || ownerFilter === 'shells'}
      {#if ownerFilter !== 'shells'}
        {#each spawned as row (row.sessionId)}
          <li class="scc-row" data-scc-kind="agents" data-scc-spawned={row.sessionId} data-spawned-state={row.inProgress ? 'active' : 'idle'}>
            <span class="scc-owner-kind">{t('control_center.owner.kind.spawned')}</span>
            {@render spawnedCells(row)}
          </li>
        {/each}
      {/if}
      {#each agents ?? [] as row (row.id)}
        {@const own = processesOf(work, row.id)}
        {#if ownerFilter !== 'shells'}
          <li class="scc-row" data-scc-kind="agents">
            <span class="scc-owner-kind">{t('control_center.owner.kind.agents')}</span>
            {@render agentCells(row, own, false)}
          </li>
          {@render agentConfirm(row, own)}
        {/if}
        {#each own as p (p.pid)}
          <li class="scc-row scc-row--nested" data-scc-kind="shells">
            <span class="scc-owner-kind">{t('control_center.owner.kind.shells')}</span>
            {@render processCells(p)}
          </li>
          {@render processConfirm(p)}
        {/each}
      {/each}
      {#if ownerFilter !== 'agents'}
        {#each unownedProcesses as p (p.pid)}
          <li class="scc-row" data-scc-kind="shells">
            <span class="scc-owner-kind">{t('control_center.owner.kind.shells')}</span>
            {@render processCells(p)}
          </li>
          {@render processConfirm(p)}
        {/each}
      {/if}
    {/if}
    {#if spawned.length === 0 && (agents ?? []).length === 0 && unownedProcesses.length === 0 && timerLines.live.length === 0}
      <li class="scc-note" data-scc-empty="owner-list">{t('control_center.owner.empty')}</li>
    {/if}
  </ul>
{/snippet}


{#snippet portsSection()}
  <div class="scc-section" data-scc-section="ports" data-focused={focus === 'ports' ? 'true' : 'false'}
    data-open={sectionOpen('ports') ? 'true' : 'false'}>
    {#if headerVisible('ports')}{@render head('ports', ports.length, null, '')}{/if}
    {#if sectionOpen('ports')}
    {#if ports.length === 0}
      <p class="scc-note" data-scc-empty="ports">{t('control_center.ports.empty')}</p>
    {:else}
      <ul class="scc-list">
        {#each ports as line (line.port)}
          <li class="scc-row" data-scc-port={line.port}>
            {#if portsRemote}
              <span class="scc-type" title={t('control_center.ports.remote')}>:{line.port}</span>
            {:else}
              <span class="scc-type"><Button variant="quiet" size="sm" data-scc-port-open
                aria-expanded={armed === `port:${line.port}` ? 'true' : 'false'}
                title={t('control_center.ports.open_title', { port: String(line.port) })}
                onclick={() => { armed = armed === `port:${line.port}` ? null : `port:${line.port}`; }}>:{line.port}</Button></span>
            {/if}
            <span class="scc-text">{line.process ?? t('control_center.ports.no_process')}</span>
            <span class="scc-num" data-lan={line.lan ? 'true' : 'false'}
              title={line.lan ? t('control_center.ports.lan_title') : undefined}>{line.lan ? t('control_center.ports.lan') : line.address}</span>
          </li>
          {#if armed === `port:${line.port}`}
            <div class="scc-confirm" data-scc-choice role="group">
              <span class="scc-answers">
                <Button variant="confirm" size="sm" data-scc-open="here"
                  onclick={() => { armed = null; void openPort(line.port, 'here'); }}>{t('control_center.ports.open_here')}</Button>
                <Button size="sm" data-scc-open="browser"
                  onclick={() => { armed = null; void openPort(line.port, 'browser'); }}>{t('control_center.ports.open_browser')}</Button>
              </span>
            </div>
          {/if}
        {/each}
      </ul>
    {/if}
    {/if}
  </div>
{/snippet}

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section class="scc" data-layout={layout} aria-label={t('control_center.label')} bind:this={root} onkeydown={onKeydown}>
{#if layout === 'owner-list'}
  {@render ownerList()}
  {@render portsSection()}
{:else}
{#if layout === 'tabs'}{@render tabsRail()}{/if}
  <div class="scc-section" data-scc-section="timers" data-focused={focus === 'timers' ? 'true' : 'false'}
    data-open={sectionOpen('timers') ? 'true' : 'false'}>
    {#if headerVisible('timers')}{@render head('timers', timers ? liveTimers : null, null, '')}{/if}
    {#if sectionOpen('timers')}
    {#if failed.timers}
      <p class="scc-note" role="status">{failed.timers}</p>
    {:else if timers === null}
      <p class="scc-note" role="status">{t('timers.list.loading')}</p>
    {:else if emptyMessage(timers)}
      <p class="scc-note" data-scc-empty="timers">{emptyMessage(timers)}</p>
    {:else}
      
      {#if timerLines.live.length === 0}
        <p class="scc-note" data-scc-empty="timers-live">{t('control_center.timers.none_live')}</p>
      {:else}
        <ul class="scc-list">
          {#each timerLines.live as line (line.id)}
            {@render timerRow(line)}
          {/each}
        </ul>
      {/if}
      {#if timerLines.history.length > 0}
        <Button variant="quiet" size="sm" data-scc-fold aria-expanded={historyOpen ? 'true' : 'false'}
          style="width: 100%; justify-content: flex-start; --_btn-ink: var(--oc-text-dim)"
          onclick={() => { historyOpen = !historyOpen; }}
          >{t('control_center.timers.history', { count: timerLines.history.length })}</Button>
        {#if historyOpen}
          <ul class="scc-list" data-scc-history="true">
            {#each timerLines.history as line (line.id)}
              {@render timerRow(line)}
            {/each}
          </ul>
        {/if}
      {/if}
    {/if}
    {/if}
  </div>

  <div class="scc-section" data-scc-section="agents" data-focused={focus === 'agents' ? 'true' : 'false'}
    data-open={sectionOpen('agents') ? 'true' : 'false'}>
    {#if headerVisible('agents')}{@render head('agents', agentsBadge,
      agents && agents.some((a) => a.status === 'running') ? t('control_center.agents.all') : null, 'all:agents')}{/if}
    {#if sectionOpen('agents')}
    {#if armed === 'all:agents'}
      {@render confirm(t('control_center.agents.all_ask'), t('control_center.agents.all_yes'), () => void interrupt())}
    {/if}
    {#if notice.agents}<p class="scc-note scc-notice" role="status">{notice.agents}</p>{/if}
    {#if spawned.length > 0}
      <div class="scc-subhead" data-scc-spawned-heading>{t('control_center.spawned.heading')}</div>
      <ul class="scc-list" data-scc-spawned-list>
        {#each spawned as row (row.sessionId)}
          <li class="scc-row" data-scc-spawned={row.sessionId} data-spawned-state={row.inProgress ? 'active' : 'idle'}>
            {@render spawnedCells(row)}
          </li>
        {/each}
      </ul>
      {#if agents && agents.length > 0}
        <div class="scc-subhead">{t('control_center.spawned.subagents_heading')}</div>
      {/if}
    {/if}
    {#if failed.agents}
      <p class="scc-note" role="status">{failed.agents}</p>
    {:else if agents === null && spawned.length === 0}
      <p class="scc-note" role="status">{t('subagents.list.loading')}</p>
    {:else if agents !== null && agents.length === 0 && spawned.length === 0}
      <p class="scc-note" data-scc-empty="agents">{t('background_work.list.no_agents')}</p>
    {:else if agents && agents.length > 0}
      <ul class="scc-list">
        {#each agents as row (row.id)}
          {@const own = processesOf(work, row.id)}
          <li class="scc-row" data-scc-agent={row.id}>
            {@render agentCells(row, own, true)}
          </li>
          {@render agentConfirm(row, own)}
        {/each}
      </ul>
    {/if}
    {/if}
  </div>

  <div class="scc-section" data-scc-section="processes" data-focused={focus === 'processes' ? 'true' : 'false'}
    data-open={sectionOpen('processes') ? 'true' : 'false'}>
    {#if headerVisible('processes')}{@render head('processes', counts.shells,
      processes.length > 0 ? t('control_center.processes.all') : null, 'all:processes')}{/if}
    {#if sectionOpen('processes')}
    {#if armed === 'all:processes'}
      {@render confirm(t('control_center.processes.all_ask', { count: processes.length }), t('control_center.processes.all_yes'),
        () => void stopMany('processes', processes))}
    {/if}
    {#if leftovers.length > 0}<div class="scc-owner-actions">{@render leftoverAction()}</div>{/if}
    {#if notice.processes}<p class="scc-note scc-notice" role="status">{notice.processes}</p>{/if}
    {#if failed.processes}
      <p class="scc-note" role="status">{failed.processes}</p>
    {:else if work === null}
      <p class="scc-note" role="status">{t('background_work.list.loading')}</p>
    {:else if processesNote}
      <p class="scc-note" data-scc-empty={work.state}>{processesNote}</p>
    {:else}
      <ul class="scc-list">
        {#each processes as row (row.pid)}
          <li class="scc-row" data-scc-pid={row.pid}>
            {@render processCells(row)}
            <span class="scc-meta">{t('background_work.process.meta', { pid: String(row.pid), count: row.children })}</span>
          </li>
          {@render processConfirm(row)}
        {/each}
      </ul>
    {/if}
    {/if}
  </div>
  {@render portsSection()}
{/if}
</section>

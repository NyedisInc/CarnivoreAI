<script lang="ts" module>
  import { defineWidget } from '../../widgets/shell/define-widget.svelte';

  export const CPU_MONITOR_WIDGET = defineWidget({ id: 'core.cpu-monitor', scope: 'global', actions: [], state: {} });
</script>

<script lang="ts">
  import type { CellProps } from '../../lib/cell';
  import { openSession } from '../../api/host';
  import { t } from '../../../lib/i18n/index.svelte';
  import Button from '../../../lib/base/Button.svelte';
  import IconButton from '../../../lib/base/IconButton.svelte';
  import State from '../../../lib/base/State.svelte';
  import { stateKindOf } from '../../../lib/base/state-kind';
  import Icon from '../../ui/Icon.svelte';
  import Tabs, { panelAttrs, type TabDef } from '../../ui/Tabs.svelte';
  import WidgetShell from '../../widgets/shell/WidgetShell.svelte';
  import { useWidget } from '../../widgets/shell/define-widget.svelte';
  import CpuChart from './CpuChart.svelte';
  import {
    agentBarShare,
    agentColorsForMachine,
    buildMachineChart,
    buildPackChart,
    formatCpu,
    formatRss,
    hostTone,
    hottestPackAgents,
    machineColors,
  } from './meta';
  import { acquireCpuMonitor, cpuMonitor, type CpuAgent, type CpuMachine } from './store.svelte';

  let props: CellProps = $props();
  const widget = useWidget(CPU_MONITOR_WIDGET, () => props);

  $effect(() => acquireCpuMonitor());

  const showRss = $derived(widget.widthState !== 'compact');
  const showChart = $derived(widget.heightState !== 'compact');

  const resourceNow = $derived(cpuMonitor.current);
  const data = $derived(resourceNow?.status === 'ok' && resourceNow.data ? resourceNow.data : null);
  const machines = $derived(data?.machines ?? []);
  const packMode = $derived(machines.length > 1);

  let selectedTab = $state<string>('all');
  let expandedAgents = $state<Record<string, boolean>>({});
  let expandedOther = $state<Record<string, boolean>>({});

  const activeTab = $derived.by((): string => {
    if (!packMode) return machines[0]?.install_id ?? 'all';
    if (selectedTab === 'all') return 'all';
    if (machines.some((m) => m.install_id === selectedTab)) return selectedTab;
    return 'all';
  });

  const activeMachine = $derived<CpuMachine | null>(
    activeTab === 'all' ? null : (machines.find((m) => m.install_id === activeTab) ?? machines[0] ?? null),
  );

  const mColors = $derived(machineColors(machines));
  const packChart = $derived(
    data && packMode ? buildPackChart(data.pack_summary, machines, mColors) : null,
  );
  const packHotAgents = $derived(packMode ? hottestPackAgents(machines, 12) : []);

  const activeAgentColors = $derived(activeMachine ? agentColorsForMachine(activeMachine) : new Map<string, string>());
  const machineChart = $derived(
    activeMachine && activeMachine.live ? buildMachineChart(activeMachine, activeAgentColors) : null,
  );
  const activeAgentPeak = $derived(
    activeMachine ? Math.max(10, ...activeMachine.agents.map((a) => a.cpu_pct)) : 10,
  );

  const tabDefs = $derived.by((): TabDef[] => {
    if (!packMode || !data) return [];
    const tabs: TabDef[] = [
      {
        id: 'all',
        label: t('opscenter.cpu_monitor.tab_all'),
        badge: data.pack_summary.avg_cpu_pct !== null ? formatCpu(data.pack_summary.avg_cpu_pct) : null,
      },
    ];
    for (const m of machines) {
      tabs.push({
        id: m.install_id,
        label: m.label,
        badge: m.live ? formatCpu(m.cpu_percent) : '—',
        dot: m.pressure_pegged,
        dotLabel: m.pressure_pegged ? t('opscenter.cpu_monitor.pegged') : undefined,
      });
    }
    return tabs;
  });

  const notice = $derived.by((): string => {
    if (data && machines.length > 0) return '';
    if (!resourceNow || resourceNow.status === 'loading') return t('opscenter.cpu_monitor.loading');
    if (resourceNow.status === 'signed-out') return t('opscenter.cpu_monitor.signed_out');
    if (data && machines.length === 0) return t('opscenter.cpu_monitor.empty');
    return resourceNow.error ?? t('opscenter.cpu_monitor.error');
  });

  function agentUid(machineId: string, agentKey: string): string {
    return `${machineId}::${agentKey}`;
  }

  function toggleAgent(machineId: string, agentKey: string): void {
    const uid = agentUid(machineId, agentKey);
    expandedAgents = { ...expandedAgents, [uid]: !expandedAgents[uid] };
  }

  function toggleOther(machineId: string): void {
    expandedOther = { ...expandedOther, [machineId]: !expandedOther[machineId] };
  }

  function jumpToMachine(machineId: string, expandAgentKey?: string): void {
    selectedTab = machineId;
    if (expandAgentKey) {
      const uid = agentUid(machineId, expandAgentKey);
      expandedAgents = { ...expandedAgents, [uid]: true };
    }
  }

  function openAgentTerminal(agent: CpuAgent): void {
    if (!agent.session_uuid) return;
    openSession(agent.session_uuid, null, { gesture: true });
  }

  function machineStateLabel(state: string): string {
    if (state === 'disconnected') return t('opscenter.cpu_monitor.state_disconnected');
    if (state === 'stale') return t('opscenter.cpu_monitor.state_stale');
    if (state === 'waiting') return t('opscenter.cpu_monitor.state_waiting');
    return state;
  }
</script>

<WidgetShell {widget}>
  {#if notice}
    <State inline kind={stateKindOf(resourceNow?.status)} title={notice} />
  {:else if data}
    <div class="oc-cpu" data-cpu-monitor data-pack-mode={packMode ? 'true' : undefined}>
      {#if packMode}
        <Tabs
          tabs={tabDefs}
          active={activeTab}
          onSelect={(id) => (selectedTab = id)}
          label={t('opscenter.cpu_monitor.tabs_label')}
          idBase="oc-cpu"
          compact
          joined
        />
      {/if}

      {#if activeTab === 'all' && packMode}
        <div class="oc-cpu-panel" {...panelAttrs('oc-cpu', 'all')} data-cpu-view="all">
          <div class="oc-cpu-vitals" data-cpu-vitals>
            <span class="oc-cpu-vital">
              <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.online')}</span>
              <span class="oc-cpu-vital__v">{data.pack_summary.reporting_count}/{data.pack_summary.machine_count}</span>
            </span>
            <span class="oc-cpu-vital">
              <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.avg_cpu')}</span>
              <span class="oc-cpu-vital__v oc-cpu-tone--{hostTone(data.pack_summary.avg_cpu_pct)}">{formatCpu(data.pack_summary.avg_cpu_pct)}</span>
            </span>
            {#if data.pack_summary.total_cores !== null}
              <span class="oc-cpu-vital">
                <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.cores')}</span>
                <span class="oc-cpu-vital__v">{data.pack_summary.total_cores}</span>
              </span>
            {/if}
            <span class="oc-cpu-vital">
              <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.agents_cpu')}</span>
              <span class="oc-cpu-vital__v">{formatCpu(data.pack_summary.total_carnivore_cpu_pct)}</span>
            </span>
            <span class="oc-cpu-vital">
              <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.agents')}</span>
              <span class="oc-cpu-vital__v">{data.pack_summary.total_agents}</span>
            </span>
          </div>

          {#if showChart && packChart}
            <CpuChart model={packChart} ariaLabel={t('opscenter.cpu_monitor.pack_chart_label')} />
          {/if}

          <div class="oc-cpu-scroll" data-cpu-scroll>
            <section class="oc-cpu-sec" aria-label={t('opscenter.cpu_monitor.computers_heading')}>
              <header class="oc-cpu-sechead">{t('opscenter.cpu_monitor.computers_heading')}</header>
              <ol class="oc-cpu-list">
                {#each machines as m (m.install_id)}
                  {@const color = mColors.get(m.install_id) ?? 'var(--oc-cyan)'}
                  <li class="oc-cpu-item" data-cpu-machine={m.install_id}>
                    <Button variant="row" size="auto" onclick={() => jumpToMachine(m.install_id)}>
                      <span class="oc-cpu-row">
                        <span class="oc-cpu-swatch" style="background:{m.live ? color : 'var(--oc-text-dim)'}" aria-hidden="true"></span>
                        <span class="oc-cpu-name">{m.label}</span>
                        {#if m.is_self}
                          <span class="oc-cpu-tag">{t('opscenter.cpu_monitor.this_computer')}</span>
                        {/if}
                        {#if m.live}
                          <span class="oc-gauge oc-cpu-bar" data-scale="1" aria-hidden="true">
                            <span class="oc-gauge__bar">
                              <span class="oc-gauge__fill" style="width:{Math.min(100, Math.max(0, m.cpu_percent ?? 0)).toFixed(1)}%;background:{color}"></span>
                            </span>
                          </span>
                          <span class="oc-cpu-val oc-cpu-tone--{hostTone(m.cpu_percent, m.pressure_pegged)}">{formatCpu(m.cpu_percent)}</span>
                          {#if showRss}
                            <span class="oc-cpu-meta">{t('opscenter.cpu_monitor.agent_count', { count: m.agent_count })}</span>
                          {/if}
                        {:else}
                          <span class="oc-cpu-offline">{machineStateLabel(m.state)}</span>
                        {/if}
                      </span>
                    </Button>
                  </li>
                {/each}
              </ol>
            </section>

            <section class="oc-cpu-sec" aria-label={t('opscenter.cpu_monitor.top_agents_heading')}>
              <header class="oc-cpu-sechead">{t('opscenter.cpu_monitor.top_agents_heading')}</header>
              {#if packHotAgents.length === 0}
                <p class="oc-cpu-quiet" role="status">{t('opscenter.cpu_monitor.no_agents')}</p>
              {:else}
                <ol class="oc-cpu-list">
                  {#each packHotAgents as row (row.uid)}
                    <li class="oc-cpu-item" data-cpu-pack-agent={row.uid}>
                      <Button variant="row" size="auto" onclick={() => jumpToMachine(row.machineId, row.agent.key)}>
                        <span class="oc-cpu-agent-wrap">
                          <span class="oc-cpu-row">
                            <span class="oc-cpu-swatch" style="background:{row.color}" aria-hidden="true"></span>
                            <span class="oc-cpu-name">{row.agent.name}</span>
                            <span class="oc-cpu-tag">{row.machineLabel}</span>
                            <span class="oc-gauge oc-cpu-bar" data-scale="1" aria-hidden="true">
                              <span class="oc-gauge__bar">
                                <span class="oc-gauge__fill" style="width:{(row.share * 100).toFixed(1)}%;background:{row.color}"></span>
                              </span>
                            </span>
                            <span class="oc-cpu-val">{formatCpu(row.agent.cpu_pct)}</span>
                            {#if showRss}
                              <span class="oc-cpu-meta">{formatRss(row.agent.rss_mb)}</span>
                            {/if}
                          </span>
                          {#if row.agent.procs.length > 0}
                            <span class="oc-cpu-pills">
                              {#each row.agent.procs.slice(0, 3) as proc (proc.pid)}
                                <span class="oc-cpu-pill oc-cpu-pill--{proc.role}">
                                  <span class="oc-cpu-pill__name">{proc.name}</span>
                                  <span class="oc-cpu-pill__cpu">{formatCpu(proc.cpu_pct)}</span>
                                </span>
                              {/each}
                            </span>
                          {/if}
                        </span>
                      </Button>
                    </li>
                  {/each}
                </ol>
              {/if}
            </section>
          </div>
        </div>
      {:else if activeMachine}
        <div class="oc-cpu-panel" {...(packMode ? panelAttrs('oc-cpu', activeMachine.install_id) : {})} data-cpu-view="machine" data-cpu-active-machine={activeMachine.install_id}>
          {#if !activeMachine.live}
            <State inline kind="empty" title={t('opscenter.cpu_monitor.machine_offline', { label: activeMachine.label, state: machineStateLabel(activeMachine.state) })} />
          {:else}
            <div class="oc-cpu-vitals" data-cpu-vitals>
              <span class="oc-cpu-vital">
                <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.cpu')}</span>
                <span class="oc-cpu-vital__v oc-cpu-tone--{hostTone(activeMachine.cpu_percent, activeMachine.pressure_pegged)}">{formatCpu(activeMachine.cpu_percent)}</span>
              </span>
              {#if activeMachine.cores !== null}
                <span class="oc-cpu-vital">
                  <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.cores')}</span>
                  <span class="oc-cpu-vital__v">{activeMachine.cores}</span>
                </span>
              {/if}
              {#if activeMachine.load_1 !== null}
                <span class="oc-cpu-vital">
                  <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.load')}</span>
                  <span class="oc-cpu-vital__v">{activeMachine.load_1.toFixed(2)}</span>
                </span>
              {/if}
              {#if activeMachine.memory_percent !== null}
                <span class="oc-cpu-vital">
                  <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.ram')}</span>
                  <span class="oc-cpu-vital__v">{formatCpu(activeMachine.memory_percent)}</span>
                </span>
              {/if}
              <span class="oc-cpu-vital">
                <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.agents_cpu')}</span>
                <span class="oc-cpu-vital__v">{formatCpu(activeMachine.carnivore_cpu_pct)}</span>
              </span>
              <span class="oc-cpu-vital">
                <span class="oc-cpu-vital__k">{t('opscenter.cpu_monitor.other_cpu')}</span>
                <span class="oc-cpu-vital__v">{formatCpu(activeMachine.other_cpu_pct)}</span>
              </span>
            </div>

            {#if showChart && machineChart}
              <CpuChart model={machineChart} ariaLabel={t('opscenter.cpu_monitor.machine_chart_label', { label: activeMachine.label })} />
            {/if}

            <div class="oc-cpu-scroll" data-cpu-scroll>
              <section class="oc-cpu-sec" aria-label={t('opscenter.cpu_monitor.agents_heading')}>
                <header class="oc-cpu-sechead">
                  <span>{t('opscenter.cpu_monitor.agents_heading')}</span>
                  <span class="oc-cpu-sechead__meta">{activeMachine.agent_count}</span>
                </header>
                {#if activeMachine.agents.length === 0}
                  <p class="oc-cpu-quiet" role="status">{t('opscenter.cpu_monitor.no_agents')}</p>
                {:else}
                  <ol class="oc-cpu-list">
                    {#each activeMachine.agents as agent (agent.key)}
                      {@const uid = agentUid(activeMachine.install_id, agent.key)}
                      {@const isOpen = !!expandedAgents[uid]}
                      {@const color = activeAgentColors.get(agent.key) ?? 'var(--oc-cyan)'}
                      {@const share = agentBarShare(agent.cpu_pct, activeAgentPeak)}
                      {@const procPeak = Math.max(10, ...agent.procs.map((p) => p.cpu_pct))}
                      <li class="oc-cpu-item" data-cpu-agent={agent.key} data-expanded={isOpen ? 'true' : undefined}>
                        <div class="oc-cpu-agent-line">
                          <span class="oc-cpu-agent-main">
                            <Button
                              variant="row"
                              size="auto"
                              aria-expanded={isOpen}
                              onclick={() => toggleAgent(activeMachine.install_id, agent.key)}
                            >
                              <span class="oc-cpu-agent-wrap">
                                <span class="oc-cpu-row">
                                  <span class="oc-cpu-chev" aria-hidden="true">
                                    <Icon name={isOpen ? 'chevron-down' : 'chevron-right'} size={12} />
                                  </span>
                                  <span class="oc-cpu-swatch" style="background:{color}" aria-hidden="true"></span>
                                  <span class="oc-cpu-name">{agent.name}</span>
                                  <span class="oc-gauge oc-cpu-bar" data-scale="1" aria-hidden="true">
                                    <span class="oc-gauge__bar">
                                      <span class="oc-gauge__fill" style="width:{(share * 100).toFixed(1)}%;background:{color}"></span>
                                    </span>
                                  </span>
                                  <span class="oc-cpu-val">{formatCpu(agent.cpu_pct)}</span>
                                  {#if showRss}
                                    <span class="oc-cpu-meta">{formatRss(agent.rss_mb)}</span>
                                  {/if}
                                </span>
                                {#if !isOpen && agent.procs.length > 0}
                                  <span class="oc-cpu-pills oc-cpu-pills--indent">
                                    {#each agent.procs.slice(0, 3) as proc (proc.pid)}
                                      <span class="oc-cpu-pill oc-cpu-pill--{proc.role}">
                                        <span class="oc-cpu-pill__name">{proc.name}</span>
                                        <span class="oc-cpu-pill__cpu">{formatCpu(proc.cpu_pct)}</span>
                                      </span>
                                    {/each}
                                    {#if agent.proc_count > agent.procs.slice(0, 3).length}
                                      <span class="oc-cpu-pill oc-cpu-pill--more">+{agent.proc_count - agent.procs.slice(0, 3).length}</span>
                                    {/if}
                                  </span>
                                {/if}
                              </span>
                            </Button>
                          </span>
                          {#if activeMachine.is_self && agent.session_uuid}
                            <span class="oc-cpu-jump">
                              <IconButton
                                label={t('opscenter.cpu_monitor.open_terminal', { name: agent.name })}
                                icon="terminal"
                                variant="quiet"
                                iconSize={12}
                                onclick={() => openAgentTerminal(agent)}
                              />
                            </span>
                          {/if}
                        </div>

                        {#if isOpen}
                          <div class="oc-cpu-procs" data-cpu-procs={agent.key}>
                            {#if agent.procs.length === 0}
                              <p class="oc-cpu-quiet">{t('opscenter.cpu_monitor.no_proc_detail')}</p>
                            {:else}
                              <ol class="oc-cpu-proclist">
                                {#each agent.procs as proc (proc.pid)}
                                  {@const pShare = agentBarShare(proc.cpu_pct, procPeak)}
                                  <li class="oc-cpu-procrow" data-cpu-proc={proc.pid}>
                                    <span class="oc-cpu-procrow__name">{proc.name}</span>
                                    <span class="oc-cpu-pill oc-cpu-pill--{proc.role}">{proc.role}</span>
                                    {#if showRss}
                                      <span class="oc-cpu-procrow__pid">pid {proc.pid}</span>
                                    {/if}
                                    <span class="oc-gauge oc-cpu-procrow__bar" data-scale="1" aria-hidden="true">
                                      <span class="oc-gauge__bar">
                                        <span class="oc-gauge__fill" style="width:{(pShare * 100).toFixed(1)}%;background:{color}"></span>
                                      </span>
                                    </span>
                                    <span class="oc-cpu-val">{formatCpu(proc.cpu_pct)}</span>
                                    {#if showRss}
                                      <span class="oc-cpu-meta">{formatRss(proc.rss_mb)}</span>
                                    {/if}
                                  </li>
                                {/each}
                              </ol>
                            {/if}
                          </div>
                        {/if}
                      </li>
                    {/each}
                  </ol>
                {/if}
              </section>

              {#if activeMachine.other_procs.length > 0 || activeMachine.other_cpu_pct > 0}
                {@const otherOpen = !!expandedOther[activeMachine.install_id]}
                {@const otherPeak = Math.max(10, ...activeMachine.other_procs.map((p) => p.cpu_pct))}
                <section class="oc-cpu-sec oc-cpu-sec--other" aria-label={t('opscenter.cpu_monitor.other_heading')}>
                  <Button
                    variant="row"
                    size="auto"
                    aria-expanded={otherOpen}
                    onclick={() => toggleOther(activeMachine.install_id)}
                  >
                    <span class="oc-cpu-sechead oc-cpu-sechead--toggle">
                      <span class="oc-cpu-sechead__lead">
                        <Icon name={otherOpen ? 'chevron-down' : 'chevron-right'} size={12} />
                        <span>{t('opscenter.cpu_monitor.other_heading')}</span>
                      </span>
                      <span class="oc-cpu-sechead__meta">
                        {formatCpu(activeMachine.other_cpu_pct)}
                        {#if showRss && activeMachine.other_rss_mb > 0}
                          · {formatRss(activeMachine.other_rss_mb)}
                        {/if}
                      </span>
                    </span>
                  </Button>
                  {#if otherOpen}
                    <div class="oc-cpu-procs" data-cpu-other-procs>
                      {#if activeMachine.other_procs.length === 0}
                        <p class="oc-cpu-quiet">{t('opscenter.cpu_monitor.no_proc_detail')}</p>
                      {:else}
                        <ol class="oc-cpu-proclist">
                          {#each activeMachine.other_procs as proc (proc.pid)}
                            {@const pShare = agentBarShare(proc.cpu_pct, otherPeak)}
                            <li class="oc-cpu-procrow" data-cpu-other-proc={proc.pid}>
                              <span class="oc-cpu-procrow__name">{proc.name}</span>
                              <span class="oc-cpu-pill oc-cpu-pill--{proc.role}">{proc.role}</span>
                              {#if showRss}
                                <span class="oc-cpu-procrow__pid">pid {proc.pid}</span>
                              {/if}
                              <span class="oc-gauge oc-cpu-procrow__bar" data-scale="1" aria-hidden="true">
                                <span class="oc-gauge__bar">
                                  <span class="oc-gauge__fill" style="width:{(pShare * 100).toFixed(1)}%;background:var(--oc-text-dim)"></span>
                                </span>
                              </span>
                              <span class="oc-cpu-val">{formatCpu(proc.cpu_pct)}</span>
                              {#if showRss}
                                <span class="oc-cpu-meta">{formatRss(proc.rss_mb)}</span>
                              {/if}
                            </li>
                          {/each}
                        </ol>
                      {/if}
                    </div>
                  {/if}
                </section>
              {/if}
            </div>
          {/if}
        </div>
      {/if}
    </div>
  {/if}
</WidgetShell>

<style>
  @layer components {
    .oc-cpu {
      display: flex;
      flex-direction: column;
      height: 100%;
      min-width: 0;
      min-height: 0;
      font-family: var(--font-mono);
    }

    .oc-cpu-panel {
      display: flex;
      flex: 1 1 0;
      flex-direction: column;
      min-width: 0;
      min-height: 0;
    }

    .oc-cpu-vitals {
      display: flex;
      flex: none;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--oc-space-1) var(--oc-space-3);
      padding: var(--oc-space-1) var(--oc-space-2);
      border-bottom: var(--oc-border) solid var(--oc-line-faint);
      background: var(--oc-ground-titlerow);
    }

    .oc-cpu-vital {
      display: inline-flex;
      align-items: baseline;
      gap: var(--oc-space-1);
      white-space: nowrap;
    }

    .oc-cpu-vital__k {
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-label);
      text-transform: uppercase;
      color: var(--oc-text-dim);
    }

    .oc-cpu-vital__v {
      font-size: var(--oc-fs-micro);
      font-variant-numeric: tabular-nums;
      color: var(--oc-text-bright);
    }

    .oc-cpu-tone--ok {
      color: var(--oc-cyan);
    }

    .oc-cpu-tone--warn {
      color: var(--oc-yellow);
    }

    .oc-cpu-tone--hot {
      color: var(--oc-coral);
    }

    .oc-cpu-scroll {
      display: flex;
      flex: 0 1 auto;
      flex-direction: column;
      min-height: 0;
      max-height: 58%;
      overflow-y: auto;
      scrollbar-width: thin;
      border-top: var(--oc-border) solid var(--oc-line-rule);
    }

    .oc-cpu-sec {
      display: flex;
      flex-direction: column;
      min-width: 0;
      padding: var(--oc-space-1) var(--oc-space-2);
    }

    .oc-cpu-sec + .oc-cpu-sec {
      border-top: var(--oc-border) solid var(--oc-line-faint);
    }

    .oc-cpu-sec--other {
      padding-top: var(--oc-space-0-5);
    }

    .oc-cpu-sechead {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--oc-space-2);
      padding: var(--oc-space-0-5) 0 var(--oc-space-1);
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-label);
      text-transform: uppercase;
      color: var(--oc-text-muted);
    }

    .oc-cpu-sechead--toggle {
      width: 100%;
      padding: var(--oc-space-1) 0;
    }

    .oc-cpu-sechead__lead {
      display: inline-flex;
      align-items: center;
      gap: var(--oc-space-1);
    }

    .oc-cpu-sechead__meta {
      font-variant-numeric: tabular-nums;
      color: var(--oc-text-dim);
    }

    .oc-cpu-list {
      margin: 0;
      padding: 0;
      list-style: none;
    }

    .oc-cpu-item {
      border-top: var(--oc-border) solid var(--oc-line-faint);
    }

    .oc-cpu-item:first-child {
      border-top: none;
    }

    .oc-cpu-agent-line {
      display: flex;
      align-items: flex-start;
      gap: var(--oc-space-1);
      min-width: 0;
    }

    .oc-cpu-agent-main {
      display: flex;
      flex: 1 1 0;
      min-width: 0;
    }

    .oc-cpu-jump {
      flex: none;
      padding-top: var(--oc-space-0-5);
    }

    .oc-cpu-agent-wrap {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-0-5);
      width: 100%;
      min-width: 0;
      padding: var(--oc-space-1) 0;
    }

    .oc-cpu-row {
      display: flex;
      align-items: center;
      gap: var(--oc-space-1-5);
      width: 100%;
      min-width: 0;
    }

    .oc-cpu-chev {
      display: inline-flex;
      flex: none;
      color: var(--oc-text-dim);
    }

    .oc-cpu-swatch {
      flex: none;
      width: var(--oc-space-2);
      height: var(--oc-space-2);
      border-radius: var(--oc-radius-xs);
    }

    .oc-cpu-name {
      flex: 1 1 8ch;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-size: var(--oc-fs-body);
      color: var(--oc-text-primary);
      text-align: left;
    }

    .oc-cpu-tag {
      flex: none;
      padding: 0 var(--oc-space-1);
      border: var(--oc-border) solid var(--oc-line-frame);
      border-radius: var(--oc-radius-xs);
      font-size: var(--oc-fs-micro);
      color: var(--oc-text-dim);
      white-space: nowrap;
    }

    .oc-cpu-bar {
      flex: 1.4 1 5ch;
      min-width: 36px;
      --oc-gauge-h: var(--oc-space-1);
    }

    .oc-cpu-val {
      flex: none;
      min-width: 5ch;
      font-size: var(--oc-fs-micro);
      font-variant-numeric: tabular-nums;
      text-align: right;
      color: var(--oc-text-bright);
    }

    .oc-cpu-meta {
      flex: none;
      min-width: 5.5ch;
      font-size: var(--oc-fs-micro);
      font-variant-numeric: tabular-nums;
      text-align: right;
      color: var(--oc-text-dim);
      white-space: nowrap;
    }

    .oc-cpu-offline {
      flex: none;
      font-size: var(--oc-fs-micro);
      color: var(--oc-text-dim);
      text-transform: lowercase;
    }

    .oc-cpu-pills {
      display: flex;
      flex-wrap: wrap;
      gap: var(--oc-space-1);
      min-width: 0;
      padding-left: calc(var(--oc-space-2) + var(--oc-space-1-5));
    }

    .oc-cpu-pills--indent {
      padding-left: calc(var(--oc-space-3) + var(--oc-space-2) + var(--oc-space-3));
    }

    .oc-cpu-pill {
      display: inline-flex;
      align-items: center;
      gap: var(--oc-space-1);
      max-width: 100%;
      padding: 0 var(--oc-space-1);
      border: var(--oc-border) solid var(--oc-line-frame);
      border-radius: var(--oc-radius-xs);
      background: var(--oc-ground-raised);
      font-size: var(--oc-fs-micro);
      line-height: var(--oc-lh-tight);
      color: var(--oc-text-secondary);
      white-space: nowrap;
    }

    .oc-cpu-pill__name {
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 16ch;
    }

    .oc-cpu-pill__cpu {
      font-variant-numeric: tabular-nums;
      color: var(--oc-text-dim);
    }

    .oc-cpu-pill--test {
      border-color: var(--oc-yellow);
      color: var(--oc-yellow);
    }

    .oc-cpu-pill--build {
      border-color: var(--oc-cyan);
      color: var(--oc-cyan);
    }

    .oc-cpu-pill--render {
      border-color: var(--oc-coral);
      color: var(--oc-coral);
    }

    .oc-cpu-pill--agent {
      border-color: var(--oc-violet);
      color: var(--oc-violet);
    }

    .oc-cpu-pill--browser {
      border-color: var(--oc-orange);
      color: var(--oc-orange);
    }

    .oc-cpu-pill--more {
      color: var(--oc-text-dim);
    }

    .oc-cpu-procs {
      margin: 0 0 var(--oc-space-1) var(--oc-space-3);
      padding: var(--oc-space-1) var(--oc-space-1-5);
      border: var(--oc-border) solid var(--oc-line-faint);
      border-radius: var(--oc-radius-sm);
      background: var(--oc-ground-titlerow);
    }

    .oc-cpu-proclist {
      margin: 0;
      padding: 0;
      list-style: none;
    }

    .oc-cpu-procrow {
      display: flex;
      align-items: center;
      gap: var(--oc-space-1-5);
      min-width: 0;
      padding: var(--oc-space-0-5) 0;
      font-size: var(--oc-fs-micro);
    }

    .oc-cpu-procrow + .oc-cpu-procrow {
      border-top: var(--oc-border) solid var(--oc-line-faint);
    }

    .oc-cpu-procrow__name {
      flex: 1 1 8ch;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--oc-text-primary);
    }

    .oc-cpu-procrow__pid {
      flex: none;
      font-variant-numeric: tabular-nums;
      color: var(--oc-text-dim);
      white-space: nowrap;
    }

    .oc-cpu-procrow__bar {
      flex: 1 1 4ch;
      min-width: 28px;
      --oc-gauge-h: var(--oc-space-0-5);
    }

    .oc-cpu-quiet {
      margin: var(--oc-space-1) 0;
      font-size: var(--oc-fs-micro);
      color: var(--oc-text-muted);
    }
  }
</style>


import { assignAgentColors } from '../../viz/agents';
import type { CpuAgent, CpuMachine, PackCpuSummary } from './store.svelte';

export interface ChartSeries {
  key: string;
  label: string;
  color: string;
  dashed?: boolean;
  latest: number;
  points: string;
  area?: string;
}

export interface CpuChartModel {
  series: ChartSeries[];
  yMax: number;
  yMidLabel: string;
  yMaxLabel: string;
  hasHistory: boolean;
  xStartLabel: string;
  xEndLabel: string;
}

export interface PackAgentRow {
  uid: string;
  machineId: string;
  machineLabel: string;
  isSelf: boolean;
  agent: CpuAgent;
  color: string;
  share: number;
}

export const CHART_W = 320;
export const CHART_H = 88;
const PAD_L = 34;
const PAD_R = 6;
const PAD_T = 6;
const PAD_B = 14;
const PLOT_W = CHART_W - PAD_L - PAD_R;
const PLOT_H = CHART_H - PAD_T - PAD_B;
const MAX_CHART_SERIES = 6;

export function formatCpu(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  if (val >= 10 || val === 0) return `${Math.round(val)}%`;
  return `${val.toFixed(1)}%`;
}

export function formatRss(mb: number | null | undefined): string {
  if (mb === null || mb === undefined || Number.isNaN(mb)) return '—';
  if (mb >= 1024) return `${(mb / 1024).toFixed(1)}G`;
  return `${Math.round(mb)}M`;
}

export function hostTone(pct: number | null | undefined, pegged = false): 'ok' | 'warn' | 'hot' {
  if (pegged || (pct !== null && pct !== undefined && pct >= 85)) return 'hot';
  if (pct !== null && pct !== undefined && pct >= 60) return 'warn';
  return 'ok';
}

function shortTime(ts: number): string {
  const d = new Date(ts * 1000);
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  const ss = String(d.getSeconds()).padStart(2, '0');
  return `${hh}:${mm}:${ss}`;
}

function niceCeil(rawMax: number, floor: number): number {
  const target = Math.max(floor, rawMax * 1.12);
  const steps = [10, 25, 50, 100, 150, 200, 300, 400, 500, 600, 800, 1000, 1200, 1600, 2400, 3200];
  for (const s of steps) {
    if (target <= s) return s;
  }
  return Math.ceil(target / 400) * 400;
}

function buildPolyline(values: readonly number[], yMax: number): { points: string; area: string } {
  const n = values.length;
  if (n === 0) return { points: '', area: '' };
  const coords: string[] = [];
  const stepX = n > 1 ? PLOT_W / (n - 1) : 0;
  for (let i = 0; i < n; i += 1) {
    const x = n > 1 ? PAD_L + i * stepX : PAD_L + PLOT_W;
    const clamped = Math.max(0, Math.min(yMax, values[i] ?? 0));
    const y = PAD_T + PLOT_H - (clamped / yMax) * PLOT_H;
    coords.push(`${x.toFixed(1)},${y.toFixed(1)}`);
  }
  const baseY = (PAD_T + PLOT_H).toFixed(1);
  const firstX = (n > 1 ? PAD_L : PAD_L + PLOT_W).toFixed(1);
  const lastX = (PAD_L + PLOT_W).toFixed(1);
  return {
    points: coords.join(' '),
    area: `${firstX},${baseY} ${coords.join(' ')} ${lastX},${baseY}`,
  };
}

export function machineColors(machines: readonly CpuMachine[]): Map<string, string> {
  return assignAgentColors(machines.map((m) => m.install_id));
}

export function agentColorsForMachine(machine: CpuMachine): Map<string, string> {
  return assignAgentColors(machine.agents.map((a) => a.key));
}

export function buildPackChart(
  summary: PackCpuSummary,
  machines: readonly CpuMachine[],
  colors: Map<string, string>,
): CpuChartModel {
  const hist = summary.history ?? [];
  const reporting = machines.filter((m) => m.live).slice(0, MAX_CHART_SERIES);
  let maxVal = 0;
  for (const pt of hist) {
    for (const m of reporting) {
      const v = pt.machines[m.install_id] ?? 0;
      if (v > maxVal) maxVal = v;
    }
  }
  const yMax = Math.min(100, niceCeil(maxVal, 25));
  const series: ChartSeries[] = reporting.map((m, idx) => {
    const vals = hist.map((pt) => pt.machines[m.install_id] ?? 0);
    const { points, area } = buildPolyline(vals, yMax);
    return {
      key: m.install_id,
      label: m.label,
      color: colors.get(m.install_id) ?? 'var(--oc-cyan)',
      latest: m.cpu_percent ?? 0,
      points,
      area: idx === 0 ? area : undefined,
    };
  });
  return {
    series,
    yMax,
    yMidLabel: `${Math.round(yMax / 2)}%`,
    yMaxLabel: `${Math.round(yMax)}%`,
    hasHistory: hist.length >= 2 && series.length > 0,
    xStartLabel: hist.length > 0 ? shortTime(hist[0]!.ts) : '',
    xEndLabel: hist.length > 0 ? shortTime(hist[hist.length - 1]!.ts) : '',
  };
}

export function buildMachineChart(
  machine: CpuMachine,
  colors: Map<string, string>,
): CpuChartModel {
  const hist = machine.history ?? [];
  const topAgents = machine.agents.slice(0, MAX_CHART_SERIES);
  let maxVal = 0;
  for (const pt of hist) {
    for (const a of topAgents) {
      const v = pt.agents[a.key] ?? 0;
      if (v > maxVal) maxVal = v;
    }
  }
  const yMax = niceCeil(maxVal, 25);
  const series: ChartSeries[] = topAgents.map((a, idx) => {
    const vals = hist.map((pt) => pt.agents[a.key] ?? 0);
    const { points, area } = buildPolyline(vals, yMax);
    return {
      key: a.key,
      label: a.name,
      color: colors.get(a.key) ?? 'var(--oc-cyan)',
      latest: a.cpu_pct,
      points,
      area: idx === 0 ? area : undefined,
    };
  });
  return {
    series,
    yMax,
    yMidLabel: `${Math.round(yMax / 2)}%`,
    yMaxLabel: `${Math.round(yMax)}%`,
    hasHistory: hist.length >= 2 && series.length > 0,
    xStartLabel: hist.length > 0 ? shortTime(hist[0]!.ts) : '',
    xEndLabel: hist.length > 0 ? shortTime(hist[hist.length - 1]!.ts) : '',
  };
}

export function hottestPackAgents(machines: readonly CpuMachine[], limit = 12): PackAgentRow[] {
  const rows: Omit<PackAgentRow, 'color' | 'share'>[] = [];
  for (const m of machines) {
    if (!m.live) continue;
    for (const agent of m.agents) {
      rows.push({
        uid: `${m.install_id}::${agent.key}`,
        machineId: m.install_id,
        machineLabel: m.label,
        isSelf: m.is_self,
        agent,
      });
    }
  }
  rows.sort((a, b) => b.agent.cpu_pct - a.agent.cpu_pct || b.agent.rss_mb - a.agent.rss_mb);
  const top = rows.slice(0, limit);
  const colors = assignAgentColors(top.map((r) => r.uid));
  const peak = Math.max(10, ...top.map((r) => r.agent.cpu_pct));
  return top.map((r) => ({
    ...r,
    color: colors.get(r.uid) ?? 'var(--oc-cyan)',
    share: Math.max(0.03, Math.min(1, r.agent.cpu_pct / peak)),
  }));
}

export function agentBarShare(cpuPct: number, peak: number): number {
  if (cpuPct <= 0) return 0;
  return Math.max(0.03, Math.min(1, cpuPct / Math.max(10, peak)));
}

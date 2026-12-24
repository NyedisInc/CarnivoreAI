
import { authFetch } from '../../api/auth.svelte';
import { resource, type Resource } from '../../api/poll.svelte';

export interface CpuProcess {
  pid: number;
  name: string;
  role: string;
  cpu_pct: number;
  rss_mb: number;
}

export interface CpuAgent {
  key: string;
  session_id: number | null;
  session_uuid: string | null;
  agent_id: number | null;
  name: string;
  cpu_pct: number;
  rss_mb: number;
  proc_count: number;
  procs: CpuProcess[];
}

export interface MachineHistoryPoint {
  ts: number;
  cpu_percent: number | null;
  carnivore_cpu_pct: number;
  agents: Record<string, number>;
}

export interface CpuMachine {
  install_id: string;
  label: string;
  is_self: boolean;
  is_master: boolean;
  state: string;
  live: boolean;
  age_seconds: number | null;
  cores: number | null;
  cpu_percent: number | null;
  busy_cores: number | null;
  load_1: number | null;
  memory_percent: number | null;
  pressure_pegged: boolean;
  carnivore_cpu_pct: number;
  carnivore_rss_mb: number;
  other_cpu_pct: number;
  other_rss_mb: number;
  agent_count: number;
  agents: CpuAgent[];
  other_procs: CpuProcess[];
  truncated_agents: number;
  history: MachineHistoryPoint[];
}

export interface PackHistoryPoint {
  ts: number;
  avg_cpu_pct: number | null;
  machines: Record<string, number>;
}

export interface PackCpuSummary {
  machine_count: number;
  reporting_count: number;
  total_cores: number | null;
  avg_cpu_pct: number | null;
  total_carnivore_cpu_pct: number;
  total_carnivore_rss_mb: number;
  total_agents: number;
  history: PackHistoryPoint[];
}

export interface PackCpuResponse {
  ts: number;
  pack_mode: boolean;
  pack_summary: PackCpuSummary;
  machines: CpuMachine[];
}

export const PACK_CPU_FALLBACK_MS = 10000;

export const PACK_CPU_TOPICS = ['pack_cpu', 'pack_machines'] as const;

export function demoPackCpu(): PackCpuResponse {
  const now = Math.floor(Date.now() / 1000);
  return {
    ts: now,
    pack_mode: true,
    pack_summary: {
      machine_count: 2,
      reporting_count: 2,
      total_cores: 28,
      avg_cpu_pct: 48.5,
      total_carnivore_cpu_pct: 368.0,
      total_carnivore_rss_mb: 2480.0,
      total_agents: 3,
      history: [
        { ts: now - 12, avg_cpu_pct: 39.0, machines: { 'demo-self': 32.0, 'demo-studio': 46.0 } },
        { ts: now - 9, avg_cpu_pct: 44.0, machines: { 'demo-self': 36.0, 'demo-studio': 52.0 } },
        { ts: now - 6, avg_cpu_pct: 51.0, machines: { 'demo-self': 41.0, 'demo-studio': 61.0 } },
        { ts: now - 3, avg_cpu_pct: 46.5, machines: { 'demo-self': 35.0, 'demo-studio': 58.0 } },
        { ts: now, avg_cpu_pct: 48.5, machines: { 'demo-self': 37.0, 'demo-studio': 60.0 } },
      ],
    },
    machines: [
      {
        install_id: 'demo-self',
        label: 'desk',
        is_self: true,
        is_master: true,
        state: 'self',
        live: true,
        age_seconds: 0,
        cores: 16,
        cpu_percent: 37.0,
        busy_cores: 5.9,
        load_1: 4.12,
        memory_percent: 58.0,
        pressure_pegged: false,
        carnivore_cpu_pct: 148.0,
        carnivore_rss_mb: 980.0,
        other_cpu_pct: 28.0,
        other_rss_mb: 640.0,
        agent_count: 2,
        agents: [
          {
            key: 'demo-game',
            session_id: 1,
            session_uuid: 'demo-game',
            agent_id: 1,
            name: 'Game',
            cpu_pct: 112.0,
            rss_mb: 620.0,
            proc_count: 4,
            procs: [
              { pid: 4102, name: 'pytest', role: 'test', cpu_pct: 84.0, rss_mb: 310.0 },
              { pid: 4101, name: 'claude', role: 'agent', cpu_pct: 18.0, rss_mb: 240.0 },
              { pid: 4118, name: 'vite', role: 'build', cpu_pct: 10.0, rss_mb: 70.0 },
            ],
          },
          {
            key: 'demo-builder',
            session_id: 2,
            session_uuid: 'demo-builder',
            agent_id: 2,
            name: 'builder',
            cpu_pct: 36.0,
            rss_mb: 360.0,
            proc_count: 3,
            procs: [
              { pid: 5210, name: 'vitest', role: 'test', cpu_pct: 26.0, rss_mb: 220.0 },
              { pid: 5201, name: 'agy', role: 'agent', cpu_pct: 10.0, rss_mb: 140.0 },
            ],
          },
        ],
        other_procs: [
          { pid: 801, name: 'chrome', role: 'browser', cpu_pct: 19.0, rss_mb: 420.0 },
          { pid: 802, name: 'carnivore-server', role: 'system', cpu_pct: 9.0, rss_mb: 220.0 },
        ],
        truncated_agents: 0,
        history: [
          { ts: now - 12, cpu_percent: 32.0, carnivore_cpu_pct: 120.0, agents: { 'demo-game': 95.0, 'demo-builder': 25.0 } },
          { ts: now - 9, cpu_percent: 36.0, carnivore_cpu_pct: 138.0, agents: { 'demo-game': 108.0, 'demo-builder': 30.0 } },
          { ts: now - 6, cpu_percent: 41.0, carnivore_cpu_pct: 162.0, agents: { 'demo-game': 124.0, 'demo-builder': 38.0 } },
          { ts: now - 3, cpu_percent: 35.0, carnivore_cpu_pct: 140.0, agents: { 'demo-game': 106.0, 'demo-builder': 34.0 } },
          { ts: now, cpu_percent: 37.0, carnivore_cpu_pct: 148.0, agents: { 'demo-game': 112.0, 'demo-builder': 36.0 } },
        ],
      },
      {
        install_id: 'demo-studio',
        label: 'studio',
        is_self: false,
        is_master: false,
        state: 'connected',
        live: true,
        age_seconds: 3,
        cores: 12,
        cpu_percent: 60.0,
        busy_cores: 7.2,
        load_1: 6.4,
        memory_percent: 66.0,
        pressure_pegged: false,
        carnivore_cpu_pct: 220.0,
        carnivore_rss_mb: 1500.0,
        other_cpu_pct: 14.0,
        other_rss_mb: 320.0,
        agent_count: 1,
        agents: [
          {
            key: 'demo-render',
            session_id: 9,
            session_uuid: 'demo-render',
            agent_id: null,
            name: 'render',
            cpu_pct: 220.0,
            rss_mb: 1500.0,
            proc_count: 2,
            procs: [
              { pid: 9011, name: 'blender', role: 'render', cpu_pct: 208.0, rss_mb: 1320.0 },
              { pid: 9001, name: 'codex', role: 'agent', cpu_pct: 12.0, rss_mb: 180.0 },
            ],
          },
        ],
        other_procs: [],
        truncated_agents: 0,
        history: [
          { ts: now - 12, cpu_percent: 46.0, carnivore_cpu_pct: 180.0, agents: { 'demo-render': 180.0 } },
          { ts: now - 9, cpu_percent: 52.0, carnivore_cpu_pct: 205.0, agents: { 'demo-render': 205.0 } },
          { ts: now - 6, cpu_percent: 61.0, carnivore_cpu_pct: 240.0, agents: { 'demo-render': 240.0 } },
          { ts: now - 3, cpu_percent: 58.0, carnivore_cpu_pct: 215.0, agents: { 'demo-render': 215.0 } },
          { ts: now, cpu_percent: 60.0, carnivore_cpu_pct: 220.0, agents: { 'demo-render': 220.0 } },
        ],
      },
    ],
  };
}

export const cpuMonitor = $state<{ current: Resource<PackCpuResponse> | null }>({ current: null });

let holders = 0;
let offVisible: (() => void) | null = null;

function make(): Resource<PackCpuResponse> {
  let made: Resource<PackCpuResponse> | null = null;
  made = resource<PackCpuResponse>(
    () => {
      if (typeof document !== 'undefined' && document.hidden && made?.data) return Promise.resolve(made.data);
      return authFetch<PackCpuResponse>('/pack/cpu');
    },
    {
      intervalMs: PACK_CPU_FALLBACK_MS,
      name: 'pack-cpu',
      demo: demoPackCpu,
      topics: [...PACK_CPU_TOPICS],
    },
  );
  return made;
}

export function acquireCpuMonitor(): () => void {
  holders += 1;
  if (holders === 1) {
    cpuMonitor.current = make();
    const onVisible = (): void => {
      if (!document.hidden) void cpuMonitor.current?.refresh(true);
    };
    document.addEventListener('visibilitychange', onVisible);
    offVisible = () => document.removeEventListener('visibilitychange', onVisible);
  }
  let released = false;
  return () => {
    if (released) return;
    released = true;
    holders -= 1;
    if (holders === 0) {
      offVisible?.();
      offVisible = null;
      cpuMonitor.current?.stop();
      cpuMonitor.current = null;
    }
  };
}

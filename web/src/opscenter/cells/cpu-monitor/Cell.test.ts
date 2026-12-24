// @vitest-environment jsdom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CellProps } from '../../lib/cell';
import { demoPackCpu, type PackCpuResponse } from './store.svelte';

const state = vi.hoisted(() => ({
  status: 'ok' as 'ok' | 'loading' | 'error' | 'signed-out',
  data: null as PackCpuResponse | null,
  error: null as string | null,
  acquired: 0,
  released: 0,
}));

vi.mock('./store.svelte', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./store.svelte')>();
  return {
    ...actual,
    cpuMonitor: {
      get current() {
        return {
          status: state.status,
          data: state.data,
          error: state.error,
          refresh: vi.fn(),
          stop: vi.fn(),
        };
      },
    },
    acquireCpuMonitor: () => {
      state.acquired += 1;
      return () => {
        state.released += 1;
      };
    },
  };
});

import Cell from './Cell.svelte';

function makeProps(overrides: Partial<CellProps> = {}): CellProps {
  return {
    width: 480,
    height: 360,
    widthState: 'standard',
    heightState: 'full',
    ...overrides,
  };
}

let mounted: ReturnType<typeof mount> | null = null;
let target: HTMLDivElement | null = null;

function mountCell(overrides: Partial<CellProps> = {}): HTMLDivElement {
  target = document.createElement('div');
  document.body.appendChild(target);
  mounted = mount(Cell, { target, props: makeProps(overrides) });
  flushSync();
  return target;
}

describe('cpu-monitor Cell', () => {
  beforeEach(() => {
    state.status = 'ok';
    state.data = demoPackCpu();
    state.error = null;
    state.acquired = 0;
    state.released = 0;
  });

  afterEach(() => {
    if (mounted) {
      unmount(mounted);
      mounted = null;
    }
    target?.remove();
    target = null;
  });

  it('renders Pack tabs, All Pack chart, computers, and hottest agents', () => {
    const root = mountCell();
    expect(state.acquired).toBe(1);
    const tabs = [...root.querySelectorAll('[role="tab"]')].map((el) => el.textContent?.toLowerCase() ?? '');
    expect(tabs.some((t) => t.includes('all pack'))).toBe(true);
    expect(tabs.some((t) => t.includes('desk'))).toBe(true);
    expect(tabs.some((t) => t.includes('studio'))).toBe(true);
    expect(root.querySelector('[data-cpu-view="all"]')).toBeTruthy();
    expect(root.querySelector('[data-cpu-chart] svg')).toBeTruthy();
    expect(root.textContent).toContain('render');
    expect(root.textContent).toContain('blender');
    expect(root.textContent).toContain('pytest');
  });

  it('switches to a computer tab and expands an agent to inspect child processes', () => {
    const root = mountCell();
    const deskTab = root.querySelector('[data-tab="demo-self"]') as HTMLButtonElement;
    expect(deskTab).toBeTruthy();
    deskTab.click();
    flushSync();
    expect(root.querySelector('[data-cpu-active-machine="demo-self"]')).toBeTruthy();
    const gameRow = root.querySelector('[data-cpu-agent="demo-game"] [data-btn="row"]') as HTMLButtonElement;
    expect(gameRow).toBeTruthy();
    gameRow.click();
    flushSync();
    const procs = root.querySelector('[data-cpu-procs="demo-game"]');
    expect(procs).toBeTruthy();
    expect(procs?.textContent).toContain('pytest');
    expect(procs?.textContent).toContain('pid 4102');
    expect(procs?.textContent).toContain('claude');
  });

  it('jumps from All Pack hottest agent straight to its computer tab expanded', () => {
    const root = mountCell();
    const hotAgent = root.querySelector('[data-cpu-pack-agent="demo-studio::demo-render"] [data-btn="row"]') as HTMLButtonElement;
    expect(hotAgent).toBeTruthy();
    hotAgent.click();
    flushSync();
    expect(root.querySelector('[data-cpu-active-machine="demo-studio"]')).toBeTruthy();
    expect(root.querySelector('[data-cpu-procs="demo-render"]')?.textContent).toContain('blender');
  });

  it('hides Pack tab bar in standalone single-machine mode', () => {
    const single = demoPackCpu();
    single.pack_mode = false;
    single.machines = [single.machines[0]!];
    single.pack_summary.machine_count = 1;
    single.pack_summary.reporting_count = 1;
    state.data = single;
    const root = mountCell();
    expect(root.querySelector('[role="tablist"]')).toBeNull();
    expect(root.querySelector('[data-cpu-active-machine="demo-self"]')).toBeTruthy();
  });

  it('renders loading state when awaiting first sample', () => {
    state.status = 'loading';
    state.data = null;
    const root = mountCell();
    expect(root.textContent?.toLowerCase()).toContain('reading');
  });
});

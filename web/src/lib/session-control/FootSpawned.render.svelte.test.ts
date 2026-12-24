/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import type { SessionInfo } from '../../opscenter/api/types';

const { sessionList, openSessionMock } = vi.hoisted(() => ({
  sessionList: { data: [] as SessionInfo[] },
  openSessionMock: vi.fn(),
}));

vi.mock('../../opscenter/api', async () => {
  const actual = await vi.importActual<typeof import('../../opscenter/api')>('../../opscenter/api');
  return {
    ...actual,
    sessions: sessionList,
    openSession: (...args: unknown[]) => openSessionMock(...args),
    sessionUsage: vi.fn(() => ({
      data: {
        state: 'ok', family: 'claude', model: 'claude-opus-4', model_display_name: 'Opus 4', model_cost_tier: 3, effort: null,
        input_tokens: 1, output_tokens: 1, cache_read_input_tokens: null, cache_creation_input_tokens: null, total_tokens: 2,
        cost_estimate_usd: 0, context_used_tokens: 1000, context_window_tokens: 200000, context_remaining_pct: 99,
        as_of: '2026-12-21T17:00:00Z', detail: null, account: null,
      },
      status: 'ok',
    })),
    releaseSessionUsage: vi.fn(),
  };
});
vi.mock('../../opscenter/api/ledger.svelte', () => ({ ledger: { data: { accounts: [] } } }));
vi.mock('../timers/timers', async () => {
  const actual = await vi.importActual<typeof import('../timers/timers')>('../timers/timers');
  return { ...actual, fetchTimers: vi.fn(async () => ({ state: 'ok', timers: [] })) };
});
vi.mock('../session-stats/session-work', () => ({
  readSessionWork: vi.fn(async () => ({
    subagents: { status: 'fulfilled', value: { state: 'ok', subagents: [] } },
    work: { status: 'fulfilled', value: { state: 'ok', owners: 'ok', processes: [] } },
  })),
}));
vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });

import { setLocale } from '../i18n/index.svelte';
import TerminalFoot from '../../opscenter/cells/terminal-live/TerminalFoot.svelte';
import { inProgressSpawned, isSpawnedInProgress, spawnedChildrenOf } from './spawned-agents';

setLocale('en');

function makeRow(overrides: Partial<SessionInfo> & { id: string; rowId: number }): SessionInfo {
  const { id, rowId, ...rest } = overrides;
  return {
    session: { id, created_at: '2026-12-21T17:00:00Z' },
    session_row_id: rowId,
    tmux_session: `carnivore_${id}`,
    label: id,
    agent_family: 'claude',
    activity_status: 'idle',
    account_id: null,
    ...rest,
  } as SessionInfo;
}

const mounted: ReturnType<typeof mount>[] = [];
beforeEach(() => {
  sessionList.data = [];
  openSessionMock.mockReset();
  localStorage.clear();
});
afterEach(async () => {
  for (const c of mounted.splice(0)) await unmount(c);
  document.body.replaceChildren();
});

function mountFoot(sessionId: string): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalFoot, { target, props: { sessionId, width: 900 } }));
  flushSync();
  return target;
}

describe('spawned-agents pure selector', () => {
  test('selects spawned children, excludes manual forks, and sorts in-progress first', () => {
    const parent = makeRow({ id: 'ses_parent', rowId: 633, label: 'API-Budgets' });
    const childIdle = makeRow({
      id: 'ses_c1', rowId: 781, label: 'opus-idle', parent_session_id: 633, fork_kind: 'spawn', agent_managed: true,
      activity_status: 'idle', session: { id: 'ses_c1', created_at: '2026-12-21T17:05:00Z' } as never,
    });
    const childWorking = makeRow({
      id: 'ses_c2', rowId: 784, label: 'worker-settings-audit', parent_session_id: 633, fork_kind: 'spawn',
      agent_managed: true, activity_status: 'working', running_model: 'opus',
      session: { id: 'ses_c2', created_at: '2026-12-21T17:09:00Z' } as never,
    });
    const manualFork = makeRow({
      id: 'ses_fork', rowId: 785, label: 'user-fork', parent_session_id: 633, fork_kind: 'fork',
      agent_managed: false, activity_status: 'working',
    });
    const rows = spawnedChildrenOf([parent, childIdle, childWorking, manualFork], parent);
    expect(rows.map((r) => [r.name, r.status, r.inProgress])).toEqual([
      ['worker-settings-audit', 'working', true],
      ['opus-idle', 'idle', false],
    ]);
    expect(inProgressSpawned(rows).map((r) => r.name)).toEqual(['worker-settings-audit']);
    expect(isSpawnedInProgress('working_subagent')).toBe(true);
    expect(isSpawnedInProgress('waiting')).toBe(true);
    expect(isSpawnedInProgress('starting')).toBe(true);
    expect(isSpawnedInProgress('idle')).toBe(false);
    expect(isSpawnedInProgress('dead')).toBe(false);
  });
});

describe('TerminalFoot + ControlCenter spawned agents', () => {
  test('shows agent icon, spinning indicator, and count 1 when one spawned agent is working; expands to list all spawned agents', async () => {
    const parent = makeRow({ id: 'ses_budget', rowId: 633, label: 'API-Budgets', activity_status: 'idle' });
    const workingChild = makeRow({
      id: 'ses_opus', rowId: 784, label: 'worker-settings-audit', parent_session_id: 633,
      fork_kind: 'spawn', agent_managed: true, activity_status: 'working', running_model: 'opus',
    });
    const idleChild = makeRow({
      id: 'ses_done', rowId: 781, label: 'opus-visual-rules-r2', parent_session_id: 633,
      fork_kind: 'spawn', agent_managed: true, activity_status: 'idle', running_model: 'opus',
    });
    sessionList.data = [parent, workingChild, idleChild];

    const el = mountFoot('ses_budget');
    const btn = el.querySelector<HTMLButtonElement>('[data-foot-spawned]');
    expect(btn).not.toBeNull();
    expect(btn!.querySelector('svg')).not.toBeNull();
    expect(btn!.querySelector('[data-foot-spawned-status="working"] .status-led')).not.toBeNull();
    expect(btn!.querySelector('.oc-tfsp-num')?.textContent?.trim()).toBe('1');
    expect(btn!.getAttribute('title')).toContain('worker-settings-audit');

    btn!.click();
    await tick();
    flushSync();

    const spawnedRows = [...el.querySelectorAll<HTMLElement>('[data-scc-spawned]')];
    expect(spawnedRows).toHaveLength(2);
    expect(spawnedRows[0]!.getAttribute('data-spawned-state')).toBe('active');
    expect(spawnedRows[0]!.textContent).toContain('worker-settings-audit');
    expect(spawnedRows[0]!.textContent).toContain('working');
    expect(spawnedRows[1]!.getAttribute('data-spawned-state')).toBe('idle');
    expect(spawnedRows[1]!.textContent).toContain('opus-visual-rules-r2');
    expect(spawnedRows[1]!.textContent).toContain('idle');

    const openBtn = el.querySelector<HTMLButtonElement>('[data-scc-spawned-open="ses_opus"]')!;
    openBtn.click();
    expect(openSessionMock).toHaveBeenCalledWith('ses_opus', 'carnivore_ses_opus', { gesture: true });
  });

  test('hides the collapsed indicator completely when all spawned agents are idle', () => {
    const parent = makeRow({ id: 'ses_budget', rowId: 633, label: 'API-Budgets' });
    const idleChild = makeRow({
      id: 'ses_done', rowId: 781, label: 'opus-visual-rules-r2', parent_session_id: 633,
      fork_kind: 'spawn', agent_managed: true, activity_status: 'idle',
    });
    sessionList.data = [parent, idleChild];

    const el = mountFoot('ses_budget');
    expect(el.querySelector('[data-foot-spawned]')).toBeNull();
  });
});

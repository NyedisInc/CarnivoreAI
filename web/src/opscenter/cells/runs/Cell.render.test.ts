/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import type { RunInfo } from '../../../lib/runs/runs-api';
import { run } from '../../../lib/runs/fixtures';

const store = new SvelteMap<string, unknown>([['data', null], ['status', 'ok']]);
const acquired = vi.hoisted(() => vi.fn());
const released = vi.hoisted(() => vi.fn());
const visible = vi.hoisted(() => ({ value: 'shown' }));
vi.mock('../../../lib/runs/runs-store.svelte', () => ({
  acquireRuns: () => {
    acquired();
    return { get data() { return store.get('data'); }, get status() { return store.get('status'); }, error: null, fetchedAt: 2000, refresh: vi.fn(), stop() {} };
  },
  releaseRuns: () => released(),
  currentRuns: () => store.get('data'),
}));
const openTerminal = vi.hoisted(() => vi.fn());
vi.mock('../../../lib/runs/run-panel', () => ({ openRunTerminal: (id: string) => openTerminal(id) }));
const startByHand = vi.hoisted(() => vi.fn());
vi.mock('../../../lib/runs/start-run', () => ({ startRunByHand: () => startByHand() }));
const openLog = vi.hoisted(() => vi.fn());
vi.mock('../../../lib/runs/screen-host', () => ({ openRunsScreen: () => openLog() }));

vi.mock('../../shell/frame-header.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../shell/frame-header.svelte')>();
  return { ...real, useFrameHeader: () => ({ hostId: 'runs-host', takesBars: false }) };
});
vi.mock('../../widgets/shell/define-widget.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../widgets/shell/define-widget.svelte')>();
  return {
    ...real,
    useWidget: (...args: Parameters<typeof real.useWidget>) => {
      const handle = real.useWidget(...args);
      return new Proxy(handle, { get: (target, key) => (key === 'visible' ? visible.value : Reflect.get(target, key)) });
    },
  };
});

import Cell from './Cell.svelte';
import { declaredActionsFor } from '../../widgets/menu/declared-actions.svelte';
import { metaFor } from '../../engine/meta';

let host: HTMLElement;
let app: ReturnType<typeof mount> | null = null;

const done = (n: number, over: Partial<RunInfo> = {}): RunInfo =>
  run({ id: `run_${String(n).padStart(12, '0')}`, label: `job ${n}`, outcome: 'exited', exit_code: 0, attachable: false, session: null, session_id: null, ended_at: 1090, ...over });

async function draw(): Promise<void> {
  app = mount(Cell, { target: host, props: { width: 320, height: 300, meta: metaFor('runs'), instance: 'runs-1' } as never });
  flushSync();
  await tick();
}

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  store.set('data', null);
  store.set('status', 'ok');
  visible.value = 'shown';
});
afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
  for (const fn of [acquired, released, openTerminal, startByHand, openLog]) fn.mockClear();
});

const rowIds = (): (string | null)[] => [...host.querySelectorAll('[data-runs-row]')].map((el) => el.getAttribute('data-runs-row'));

describe('the runs widget', () => {
  test('lists the live runs first, then only the last ten finished ones with their exit code', async () => {
    store.set('data', [done(20, { exit_code: 3 }), run({ id: 'run_aaaaaaaaaaaa', label: 'export' }), ...Array.from({ length: 14 }, (_, i) => done(i + 1))]);
    await draw();
    const ids = rowIds();
    expect(ids[0]).toBe('run_aaaaaaaaaaaa');
    expect(ids).toHaveLength(1 + 10);
    expect(host.querySelector('[data-runs-live-label]')).not.toBeNull();
    expect(host.querySelector('[data-runs-recent-label]')).not.toBeNull();
    expect(host.querySelector('[data-runs-row="run_000000000020"] [data-runs-outcome]')?.textContent).toBe('exit 3');
    expect(host.querySelector('[data-runs-row="run_aaaaaaaaaaaa"] [data-runs-outcome]')?.textContent).toBe('running');
  });

  test('a press on a row opens that run, live or finished', async () => {
    store.set('data', [run({ id: 'run_aaaaaaaaaaaa' }), done(7)]);
    await draw();
    (host.querySelector('[data-runs-row="run_aaaaaaaaaaaa"] [data-runs-open]') as HTMLElement).click();
    (host.querySelector('[data-runs-row="run_000000000007"] [data-runs-open]') as HTMLElement).click();
    expect(openTerminal.mock.calls).toEqual([['run_aaaaaaaaaaaa'], ['run_000000000007']]);
  });

  test('start a run and open the run log are items of the widget menu, and no row or body draws a menu button', async () => {
    store.set('data', [done(1)]);
    await draw();
    const actions = declaredActionsFor('runs-host');
    expect(actions.map((a) => a.id)).toEqual(['start-run', 'open-runs']);
    expect(actions[0]!.label).toBe('start a run');
    actions[0]!.run();
    actions[1]!.run();
    expect(startByHand).toHaveBeenCalledTimes(1);
    expect(openLog).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[aria-haspopup]')).toBeNull();
  });

  test('an empty log says what will appear and where to start a run', async () => {
    store.set('data', []);
    await draw();
    expect(rowIds()).toEqual([]);
    expect(host.querySelector('[data-widget-note="empty"]')?.textContent).toContain('no runs yet');
  });

  test('a copy that is not shown holds no lease on the list; a shown one holds one and gives it back', async () => {
    visible.value = 'hidden';
    await draw();
    expect(acquired).not.toHaveBeenCalled();
    unmount(app!);
    app = null;
    visible.value = 'shown';
    await draw();
    expect(acquired).toHaveBeenCalledTimes(1);
    unmount(app!);
    app = null;
    expect(released).toHaveBeenCalledTimes(1);
  });
});

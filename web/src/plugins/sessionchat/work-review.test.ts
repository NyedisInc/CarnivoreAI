/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, unmount } from 'svelte';
import { det, draw, push, rows, settle, strip, type Drawn } from './fixtures/work-draw.test-helpers';
import ChatScreen from './ChatScreen.svelte';
import { ChatStore } from './store.svelte';
import { StepCache } from './steps.svelte';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { FakeApi, FakeFeed, UUID, cursorAt, ev, frame, page, state, summaryOf } from './fixtures/chat';
import type { StepDetail, StepState } from './step-types';
import type { TimelineEvent } from './types';

afterEach(() => {
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  drafts.clear();
  sends.reset();
});

describe('finding 1: no re-read storm', () => {
  test('2,400 steps held: an append that adds no new step asks the list nothing', async () => {
    const evs: TimelineEvent[] = [];
    let o = 10;
    while (evs.filter((e) => e.kind === 'tool_call').length < 2400) {
      evs.push(ev(o++, 'reply'));
      for (let i = 0; i < 20; i += 1) evs.push(ev(o++, 'tool_call', { name: 'Bash' }));
    }
    const d = await draw(evs, () => {}, o);
    for (let i = 0; i < 60; i += 1) await settle();
    const per: number[] = [];
    for (let k = 0; k < 3; k += 1) {
      const before = d.api.of('steps').length;
      await push(d, k + 1, [ev(o++, 'reply')], o);
      for (let i = 0; i < 30; i += 1) await settle();
      per.push(d.api.of('steps').length - before);
    }
    expect(per).toEqual([0, 0, 0]);
    unmount(d.app);
  }, 120000);

  test('the cache never drops a step the chat still holds, and stays bounded by what is held', async () => {
    const held = new Set(Array.from({ length: 1800 }, (_, i) => `h${i}`));
    const lists: string[][] = [];
    const cache = new StepCache({ list: async (ids) => { lists.push([...ids]); return { session_uuid: UUID, steps: ids.map((id) => summaryOf(id)) }; }, detail: async (id) => det(id) }, () => held);
    cache.wantSummaries([...held]);
    for (let i = 0; i < 40; i += 1) await settle();
    const calls = lists.length;
    cache.wantSummaries([...held]);
    for (let i = 0; i < 10; i += 1) await settle();
    expect(lists.length).toBe(calls);
    expect(cache.summary('h0')?.status).toBe('ready');
    held.clear();
    cache.wantSummaries(['fresh']);
    for (let i = 0; i < 4; i += 1) await settle();
    expect(cache.summary('h0')).toBeUndefined();
  });
});

describe('finding 2: what is open stays open', () => {
  test('an opened lone step stays open, with its detail and focus, when a second step lands', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' })], (a) => { a.stepAnswer = (id) => det(id); });
    const first = d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!;
    first.focus();
    first.click();
    await settle();
    expect(d.target.querySelector('[data-sc-step-detail]')).not.toBeNull();
    await push(d, 1, [ev(110, 'tool_call', { name: 'Bash' })], 110);
    expect(strip(d.target)!.getAttribute('aria-expanded')).toBe('true');
    expect(d.target.querySelectorAll('[data-sc-step-detail]')).toHaveLength(1);
    const active = document.activeElement as HTMLElement;
    expect(active.classList.contains('sc-wk-row')).toBe(true);
    expect(active.getAttribute('aria-expanded')).toBe('true');
    unmount(d.app);
  });

  test('a lone step left closed makes a closed strip', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' })]);
    await push(d, 1, [ev(110, 'tool_call', { name: 'Bash' })], 110);
    expect(strip(d.target)!.getAttribute('aria-expanded')).toBe('false');
    unmount(d.app);
  });
});

describe('finding 3: a refresh asked for while a read is out is remembered', () => {
  test('a list refresh asked for during a re-read is done after it', async () => {
    const step = { st: 'running' as StepState };
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'tool_call')], (a) => { a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: step.st })); });
    const held: Array<() => void> = [];
    const real = d.api.steps.bind(d.api);
    d.api.steps = async (s, ids, ...rest) => { const answer = await real(s, ids, ...rest); await new Promise<void>((resolve) => held.push(resolve)); return answer; };
    await push(d, 1, [], 110);
    step.st = 'done';
    await push(d, 2, [], 120);
    await push(d, 3, [ev(130, 'reply'), ev(140, 'turn_end')], 140);
    for (let i = 0; i < 6; i += 1) { for (const release of held.splice(0)) release(); await settle(); }
    expect(d.target.querySelector('[data-sc-running]')).toBeNull();
    unmount(d.app);
  });

  test('a step whose FIRST read is out when its result lands is read again', async () => {
    const step = { st: 'running' as StepState };
    let open: () => void = () => {};
    let first = true;
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'tool_call')], (a) => {
      a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: step.st }));
      const real = a.steps.bind(a);
      a.steps = async (s, ids, ...rest) => {
        const answer = await real(s, ids, ...rest);
        if (first) { first = false; await new Promise<void>((resolve) => { open = resolve; }); }
        return answer;
      };
    });
    step.st = 'done';
    await push(d, 1, [ev(130, 'reply'), ev(140, 'turn_end')], 140);
    open();
    for (let i = 0; i < 4; i += 1) await settle();
    expect(d.target.querySelector('[data-sc-running]')).toBeNull();
    unmount(d.app);
  });

  test('a first page read again (go to latest) refreshes the running steps', async () => {
    let st: StepState = 'running';
    const evs = [ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'tool_call')];
    const d = await draw(evs, (a) => { a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: st })); });
    expect(d.target.querySelector('[data-sc-running]')).not.toBeNull();
    d.store.win.capped = true;
    st = 'done';
    d.api.newest = page([...evs, ev(200, 'reply'), ev(210, 'turn_end')], { next: cursorAt(210) });
    d.api.stateAnswer = state(210);
    await d.store.load();
    await settle();
    expect(d.target.querySelector('[data-sc-running]')).toBeNull();
    unmount(d.app);
  });

  test('a detail refresh asked for during a detail read is done after it', async () => {
    const gates: Array<() => void> = [];
    let current: StepState = 'running';
    const cache = new StepCache({
      list: async (ids) => ({ session_uuid: UUID, steps: ids.map((id) => summaryOf(id, { state: current })) }),
      detail: async (id) => { const answer = det(id, { state: current }); await new Promise<void>((resolve) => gates.push(resolve)); return answer; },
    });
    const release = async (): Promise<void> => { for (let i = 0; i < 3; i += 1) { for (const g of gates.splice(0)) g(); await settle(); } };
    cache.wantDetail('a');
    await release();
    cache.refreshRunning();
    await settle();
    current = 'done';
    cache.refreshRunning();
    await release();
    const entry = cache.detail('a');
    expect(entry?.status === 'ready' && entry.value.state).toBe('done');
  });
});

describe('finding 4: running only shows while the session is live', () => {
  test.each([['dead', undefined], ['', 'asleep']])('a %s session shows no running mark, its step reads stopped', async (status, mode) => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'tool_call')], (a) => {
      if (mode === 'asleep') a.stateAnswer = state(100, { live: null } as never);
      a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: 'running' }));
    }, 100, mode === 'asleep' ? undefined : () => ({ activity_status: status }));
    expect(d.target.querySelector('[data-sc-running]')).toBeNull();
    strip(d.target)!.click();
    await settle();
    expect(rows(d.target).map((r) => r.closest('[data-sc-step]')!.getAttribute('data-state'))).toEqual(['interrupted', 'interrupted']);
    unmount(d.app);
  });

  test('a live session still shows running', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'tool_call')], (a) => { a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: 'running' })); }, 100, () => ({ activity_status: 'working' }));
    expect(d.target.querySelector('[data-sc-running]')).not.toBeNull();
    unmount(d.app);
  });
});

describe('finding 5 (client): an interrupted summary in the newest run is read again', () => {
  const ids = (store: ChatStore): string[] => store.events.filter((e) => e.kind === 'tool_call').map((e) => e.id);

  test('the newest run is re-read until it settles; an older run is not', async () => {
    const asked: string[][] = [];
    let latest: StepState = 'interrupted';
    const api = new FakeApi();
    api.newest = page([ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'reply'), ev(40, 'prompt'), ev(50, 'tool_call')], { next: cursorAt(100) });
    api.stepsAnswer = (list) => { asked.push([...list]); return list.map((id) => summaryOf(id, { state: id.includes(':50:') ? latest : 'interrupted' })); };
    const feed = new FakeFeed();
    const store = new ChatStore('ses_1', { api, feed });
    store.start();
    await settle();
    const [older, newest] = ids(store) as [string, string];
    store.wantRunSteps({ stepIds: [older, newest] });
    await settle();
    asked.length = 0;
    latest = 'done';
    api.forward = [page([ev(60, 'reply')], { next: cursorAt(110) })];
    feed.push(frame(1, 110));
    await settle();
    expect(asked.flat()).toEqual([newest]);
    expect(store.steps.progress(newest)?.state).toBe('done');
    api.forward = [page([ev(70, 'prompt'), ev(80, 'tool_call')], { next: cursorAt(120) })];
    feed.push(frame(2, 120));
    await settle();
    asked.length = 0;
    api.forward = [page([ev(90, 'reply')], { next: cursorAt(130) })];
    feed.push(frame(3, 130));
    await settle();
    expect(asked.flat()).not.toContain(older);
    expect(asked.flat()).not.toContain(newest);
  });
});

describe('finding 6: unknown is not read again on every append', () => {
  test('10 appends, no list read', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call'), ev(30, 'tool_call')], (a) => { a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: 'unknown' })); });
    const before = d.api.of('steps').length;
    for (let k = 1; k <= 10; k += 1) await push(d, k, [], 100 + k);
    expect(d.api.of('steps').length - before).toBe(0);
    unmount(d.app);
  });
});

describe('finding 7: a settled answer beats an unsettled one', () => {
  test('a detail read before the result, landing after the list said done, does not flip the row back', async () => {
    const gates: Array<() => void> = [];
    let st: StepState = 'running';
    const cache = new StepCache({
      list: async (ids) => ({ session_uuid: UUID, steps: ids.map((id) => summaryOf(id, { state: st })) }),
      detail: async (id) => { const answer = det(id, { state: st, result: null }); await new Promise<void>((resolve) => gates.push(resolve)); return answer; },
    });
    cache.wantSummaries(['a']);
    await settle();
    cache.wantDetail('a');
    await settle();
    st = 'done';
    cache.refreshRunning();
    await settle();
    gates[0]!();
    await settle();
    expect(cache.progress('a')?.state).toBe('done');
  });

  test('a failed re-read of a detail the list moved past shows failed, not reading forever', async () => {
    let st: StepState = 'running';
    let fail = false;
    const cache = new StepCache({
      list: async (ids) => ({ session_uuid: UUID, steps: ids.map((id) => summaryOf(id, { state: st })) }),
      detail: async (id) => { if (fail) throw new Error('net'); return det(id, { state: st }); },
    });
    cache.wantSummaries(['a']);
    await settle();
    cache.wantDetail('a');
    await settle();
    st = 'done';
    fail = true;
    cache.refreshRunning();
    for (let i = 0; i < 3; i += 1) await settle();
    expect(cache.detailView('a')?.status).toBe('failed');
    fail = false;
    cache.retry();
    for (let i = 0; i < 3; i += 1) await settle();
    expect(cache.detailView('a')?.status).toBe('ready');
  });
});

function stubScroller(d: Drawn, size: { height: number; view: number; top: number }): { fire: () => void } {
  const log = d.target.querySelector<HTMLElement>('[data-sc-log]')!;
  Object.defineProperty(log, 'scrollHeight', { get: () => size.height, configurable: true });
  Object.defineProperty(log, 'clientHeight', { get: () => size.view, configurable: true });
  Object.defineProperty(log, 'scrollTop', { get: () => size.top, set: (v: number) => { size.top = Math.max(0, Math.min(v, size.height - size.view)); }, configurable: true });
  return { fire: () => { for (const watch of observers) watch(); } };
}
const observers: Array<() => void> = [];
class FakeResize { constructor(cb: () => void) { observers.push(cb); } observe(): void {} disconnect(): void {} }

async function drawWithResize(events: TimelineEvent[], setup: (a: FakeApi) => void = () => {}): Promise<Drawn> {
  observers.length = 0;
  vi.stubGlobal('ResizeObserver', FakeResize);
  return draw(events, setup);
}

describe('finding 8: show more keeps the rows where they are', () => {
  test('the pressed button is not the held line (the row above it is), and focus lands on the first new row', async () => {
    const steps = Array.from({ length: 250 }, (_, i) => ev(20 + i, 'tool_call', { name: 'Bash' }));
    const d = await drawWithResize([ev(10, 'prompt'), ...steps, ev(500, 'reply')]);
    const size = { height: 5000, view: 400, top: 1200 };
    const sc = stubScroller(d, size);
    strip(d.target)!.click();
    await settle();
    const more = d.target.querySelector<HTMLButtonElement>('.sc-wk-more')!;
    const lastRow = more.previousElementSibling!;
    const at = { more: 500, row: 480 };
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      const top = this === more ? at.more : this === lastRow ? at.row : 0;
      return { top, bottom: top, left: 0, right: 0, width: 0, height: 0, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
    });
    more.click();
    await settle();
    at.more = 2500;
    sc.fire();
    expect(size.top).toBe(1200);
    expect(document.activeElement).toBe(rows(d.target)[100]);
    unmount(d.app);
  });
});

describe('finding 9: closing a step at the end resumes following', () => {
  test('after open and close at the end, new lines are followed', async () => {
    const d = await drawWithResize([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' }), ev(30, 'reply')], (a) => { a.stepAnswer = (id) => det(id); });
    const size = { height: 1000, view: 400, top: 600 };
    const sc = stubScroller(d, size);
    sc.fire();
    const row = rows(d.target)[0]!;
    row.click();
    await settle();
    size.height = 1300;
    sc.fire();
    row.click();
    await settle();
    size.height = 1000;
    sc.fire();
    size.height = 1600;
    await push(d, 1, [ev(110, 'reply'), ev(120, 'prompt'), ev(130, 'reply')], 130);
    expect(size.top).toBe(1600 - 400);
    unmount(d.app);
  });
});

describe('finding 10: an open strip stays open when older history lands on top', () => {
  test('the strip is still open after older steps join it', async () => {
    const d = await draw([ev(50, 'tool_call'), ev(60, 'tool_call'), ev(70, 'reply')], (a) => { a.newest.next_before = 50; a.older = [page([ev(10, 'prompt'), ev(30, 'tool_call')])]; });
    strip(d.target)!.click();
    await settle();
    expect(strip(d.target)!.getAttribute('aria-expanded')).toBe('true');
    await d.store.loadOlder();
    await settle();
    expect(strip(d.target)!.getAttribute('aria-expanded')).toBe('true');
    expect(rows(d.target)).toHaveLength(3);
    unmount(d.app);
  });
});

describe('finding 11: the strip time covers the last step end', () => {
  test('two steps, the second takes ten minutes: the strip says about ten minutes', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call'), ev(21, 'tool_call'), ev(900, 'reply')], (a) => {
      a.stepsAnswer = (ids) => ids.map((id, i) => summaryOf(id, i === 0
        ? { started: '2026-12-11T10:00:00Z', ended: '2026-12-11T10:00:01Z' } : { started: '2026-12-11T10:00:01Z', ended: '2026-12-11T10:10:01Z' }));
    });
    expect(d.target.querySelector('.sc-wk-time')?.textContent).toContain('10m');
    unmount(d.app);
  });
});

describe('finding 12: an opened detail is not read aloud by the live region', () => {
  test('the detail sits in a region that says off', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' })], (a) => { a.stepAnswer = (id) => det(id); });
    d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!.click();
    await settle();
    const detail = d.target.querySelector('[data-sc-step-detail]')!;
    expect(detail.closest('[aria-live]')?.getAttribute('aria-live')).toBe('off');
    unmount(d.app);
  });
});

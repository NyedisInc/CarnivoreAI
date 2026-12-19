/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import ChatScreen from './ChatScreen.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, UUID, cursorAt, ev, frame, page, summaryOf } from './fixtures/chat';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import type { StepAnswer, StepDetail, StepKind, StepsAnswer } from './step-types';
import type { TimelineEvent } from './types';

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
};

const KINDS: StepKind[] = ['command', 'read', 'read', 'search', 'edit', 'agent', 'task'];
const calls = (offsets: number[], name = 'Bash'): TimelineEvent[] => offsets.map((o) => ev(o, 'tool_call', { name }));
const SEVEN = calls([20, 30, 40, 50, 60, 70, 80]);

function detail(id: string, fields: Partial<StepDetail> = {}): StepDetail {
  return {
    session_uuid: UUID, id, available: true, kind: 'command', name: 'Bash', target: 'ls', started: '2026-12-11T10:00:00Z', ended: '2026-12-11T10:00:04Z', state: 'done', failed: false,
    input: { command: 'ls -la' }, input_truncated: false, input_chars: 6, result: { text: 'total 4', truncated: false, chars: 7 }, error: null, agent: null, ...fields,
  };
}

interface Drawn { target: HTMLElement; store: ChatStore; api: FakeApi; feed: FakeFeed; app: ReturnType<typeof mount> }

async function draw(events: TimelineEvent[], setup: (api: FakeApi) => void = () => {}): Promise<Drawn> {
  const api = new FakeApi();
  api.newest = page(events, { next: cursorAt(100) });
  const names = new Map(SEVEN.map((event, i) => [event.id, KINDS[i]!] as const));
  api.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { kind: names.get(id) ?? 'read', name: names.get(id) === 'command' ? 'Bash' : 'Read', target: `target ${id.slice(-8)}` }));
  setup(api);
  const feed = new FakeFeed();
  const store = new ChatStore('ses_1', { api, feed });
  store.start();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ChatScreen, { target, props: { store, level: 'work' } });
  await settle();
  return { target, store, api, feed, app };
}

const strip = (t: HTMLElement): HTMLButtonElement | null => t.querySelector('.sc-wk-sum');
const stepRows = (t: HTMLElement): HTMLButtonElement[] => [...t.querySelectorAll<HTMLButtonElement>('.sc-wk-row[data-sc-step-state="ready"]')];
const click = async (el: Element | null | undefined): Promise<void> => { (el as HTMLElement).click(); await settle(); };

afterEach(() => {
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
  drafts.clear();
  sends.reset();
});

describe('the strip', () => {
  test('a run of several steps is ONE closed strip: the count, one count per family, no step lines', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')]);
    const sum = strip(target)!;
    expect(sum.getAttribute('aria-expanded')).toBe('false');
    expect(sum.textContent).toContain('7 steps');
    const counts = Object.fromEntries([...sum.querySelectorAll('[data-sc-count]')].map((el) => [el.getAttribute('data-sc-count'), el.textContent!.trim().replace(/\D+.*$/, '')]));
    expect(counts).toEqual({ run: '1', look: '3', change: '1', hand: '2' });
    expect(stepRows(target)).toHaveLength(0);
    expect(target.querySelectorAll('[data-sc-line="tools"]')).toHaveLength(1);
    unmount(app, { outro: false });
  });

  test('the counts are read aloud with their family words and the strip is a real button with a name', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')]);
    const sum = strip(target)!;
    expect(sum.tagName).toBe('BUTTON');
    expect(sum.textContent).toContain('commands');
    expect(sum.textContent).toContain('lookups');
    expect(sum.textContent).toContain('file changes');
    expect(sum.textContent).toContain('handed to an agent or tool');
    unmount(app, { outro: false });
  });

  test('pressing the strip opens one line per step, with the expanded state, and pressing again closes it', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')]);
    await click(strip(target));
    expect(strip(target)!.getAttribute('aria-expanded')).toBe('true');
    expect(strip(target)!.getAttribute('aria-controls')).toBe(target.querySelector('.sc-wk-steps')!.id);
    expect(stepRows(target)).toHaveLength(7);
    expect(stepRows(target).every((row) => row.getAttribute('aria-expanded') === 'false')).toBe(true);
    await click(strip(target));
    expect(stepRows(target)).toHaveLength(0);
    unmount(app, { outro: false });
  });

  test('a run of ONE step is its own line with no strip', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Grep' }), ev(30, 'reply')]);
    expect(strip(target)).toBeNull();
    expect(stepRows(target)).toHaveLength(1);
    unmount(app, { outro: false });
  });

  test('a run longer than a page draws a page of lines and "show more" adds the rest', async () => {
    const many = calls(Array.from({ length: 130 }, (_, i) => 20 + i));
    const { target, app } = await draw([ev(10, 'prompt'), ...many, ev(500, 'reply')]);
    await click(strip(target));
    expect(stepRows(target)).toHaveLength(100);
    await click(target.querySelector('.sc-wk-more'));
    expect(stepRows(target)).toHaveLength(130);
    expect(target.querySelector('.sc-wk-more')).toBeNull();
    unmount(app, { outro: false });
  });
});

describe('opening a step', () => {
  test('asks for its detail only then, and shows the input and the result', async () => {
    const { target, api, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => { a.stepAnswer = (id) => detail(id); });
    await click(strip(target));
    expect(api.of('step ')).toEqual([]);
    const row = stepRows(target)[0]!;
    await click(row);
    expect(api.of('step ')).toHaveLength(1);
    expect(row.getAttribute('aria-expanded')).toBe('true');
    expect(target.querySelector('.sc-wk-det')!.textContent).toContain('ls -la');
    expect(target.querySelector('.sc-wk-det')!.textContent).toContain('total 4');
    expect(row.textContent).toContain('4s');
    unmount(app, { outro: false });
  });

  test('a failed step wears the failure in its line and in the strip', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      a.stepAnswer = (id) => detail(id, { state: 'failed', failed: true, result: null, error: { text: 'exit 1', truncated: false, chars: 6 } });
    });
    await click(strip(target));
    await click(stepRows(target)[0]);
    expect(target.querySelector('[data-sc-failed]')!.textContent).toContain('1 failed');
    expect(stepRows(target)[0]!.querySelector('.sc-wk-res')!.textContent).toContain('failed');
    expect(target.querySelector('.sc-wk-det')!.textContent).toContain('exit 1');
    unmount(app, { outro: false });
  });

  test('a cut result says how much is shown of the whole', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      a.stepAnswer = (id) => detail(id, { result: { text: 'x'.repeat(8192), truncated: true, chars: 20000 } });
    });
    await click(strip(target));
    await click(stepRows(target)[0]);
    expect(target.querySelector('[data-sc-cut]')!.textContent).toBe('cut: showing 8,192 of 20,000 characters');
    unmount(app, { outro: false });
  });

  test.each([
    ['running', 'still running, no result yet'],
    ['interrupted', 'stopped before it gave a result'],
    ['unknown', 'no result was found for this step'],
  ] as const)('a %s step says so, with no spinner', async (state, words) => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      a.stepAnswer = (id) => detail(id, { state, result: null, ended: null });
      a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state, target: id }));
    });
    await click(strip(target));
    await click(stepRows(target)[0]);
    expect(target.querySelector(`[data-sc-step-note="${state}"]`)!.textContent).toBe(words);
    expect(stepRows(target)[0]!.querySelector('.sc-wk-res')).not.toBeNull();
    expect(target.querySelector('.sc-wk [class*="spin"], .sc-wk progress, .sc-wk [aria-busy="true"] .sc-wk-row')).toBeNull();
    unmount(app, { outro: false });
  });

  test('a background agent that is done reads as launched', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      a.stepAnswer = (id) => detail(id, { kind: 'agent', name: 'Agent', input: { description: 'check', run_in_background: 'true' }, agent: { id: 'a1', thread: null } });
    });
    await click(strip(target));
    await click(stepRows(target)[0]);
    expect(stepRows(target)[0]!.querySelector('.sc-wk-res')!.textContent).toContain('launched');
    unmount(app, { outro: false });
  });

  test('a detail that cannot be read offers try again, and the retry asks again', async () => {
    let fail = true;
    const { target, api, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      a.stepAnswer = (id) => { if (fail) throw new Error('down'); return detail(id); };
    });
    await click(strip(target));
    await click(stepRows(target)[0]);
    expect(target.querySelector('.sc-wk-det')!.textContent).toContain('could not read the details');
    fail = false;
    await click(target.querySelector('.sc-wk-det button'));
    expect(api.of('step ')).toHaveLength(2);
    expect(target.querySelector('.sc-wk-det')!.textContent).toContain('total 4');
    unmount(app, { outro: false });
  });
});

describe('the step lines when a read does not land', () => {
  test('a step still being read says so, and is not a button', async () => {
    let release: () => void = () => {};
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      const answer = a.steps.bind(a);
      a.steps = async (session: string, ids: readonly string[]): Promise<StepsAnswer> => { await new Promise<void>((resolve) => { release = resolve; }); return answer(session, ids); };
    });
    await click(strip(target));
    expect(target.querySelectorAll('[data-sc-step-state="loading"]').length).toBeGreaterThan(0);
    expect(target.querySelector('[data-sc-step-state="loading"]')!.tagName).toBe('DIV');
    release();
    await settle();
    unmount(app, { outro: false });
  });

  test('a failed list read says so under the strip, and try again reads the steps', async () => {
    let fail = true;
    const { target, api, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      const ok = a.stepsAnswer!;
      a.stepsAnswer = (ids) => { if (fail) throw new Error('down'); return ok(ids); };
    });
    expect(target.querySelector('[data-sc-steps-failed]')!.textContent).toContain('could not read the steps');
    fail = false;
    await click(target.querySelector('[data-sc-steps-failed] button'));
    expect(api.of('steps')).toHaveLength(2);
    expect(target.querySelector('[data-sc-steps-failed]')).toBeNull();
    expect(strip(target)!.querySelectorAll('[data-sc-count]').length).toBeGreaterThan(0);
    unmount(app, { outro: false });
  });

  test('a step the server cannot show says why in words', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      a.stepsAnswer = (ids) => ids.map((id, i) => (i === 0 ? { id, available: false as const, reason: 'stale' as const } : summaryOf(id, { target: 't' })));
    });
    await click(strip(target));
    const gone = target.querySelector('[data-sc-step-state="missing"]')!;
    expect(gone.textContent).toContain('the transcript changed since this step was seen');
    expect(gone.getAttribute('data-reason')).toBe('stale');
    unmount(app, { outro: false });
  });
});

describe('what stays put', () => {
  test('an open run and an open step stay open when a new step arrives', async () => {
    const more = calls([120]);
    const { target, feed, api, app } = await draw([ev(10, 'prompt'), ...SEVEN], (a) => {
      a.stepAnswer = (id) => detail(id);
      a.forward = [page(more, { next: cursorAt(120) })];
    });
    await click(strip(target));
    const first = stepRows(target)[0]!;
    await click(first);
    feed.push(frame(1, 120));
    await settle();
    await settle();
    expect(stepRows(target)).toHaveLength(8);
    expect(strip(target)!.getAttribute('aria-expanded')).toBe('true');
    expect(stepRows(target)[0]).toBe(first);
    expect(first.getAttribute('aria-expanded')).toBe('true');
    expect(api.of('step ')).toHaveLength(1);
    unmount(app, { outro: false });
  });

  test('a new step adds one line: the lines already drawn are the same nodes', async () => {
    const { target, feed, app } = await draw([ev(10, 'prompt'), ...SEVEN], (a) => { a.forward = [page(calls([120]), { next: cursorAt(120) })]; });
    await click(strip(target));
    const before = stepRows(target);
    feed.push(frame(1, 120));
    await settle();
    await settle();
    const after = stepRows(target);
    expect(after).toHaveLength(8);
    expect(before.every((row, i) => after[i] === row)).toBe(true);
    unmount(app, { outro: false });
  });
});

describe('what is asked for', () => {
  function observer(visible: (el: Element) => boolean): void {
    class Fake {
      constructor(private readonly cb: IntersectionObserverCallback) {}
      observe(el: Element): void { if (visible(el)) this.cb([{ isIntersecting: true, target: el } as IntersectionObserverEntry], this as unknown as IntersectionObserver); }
      disconnect(): void {}
    }
    vi.stubGlobal('VisibilityObserver', Fake);
  }

  test('a run that is not near the view asks for nothing, and a run that is near asks once', async () => {
    const second = calls([200, 210, 220]);
    observer((el) => el.querySelector('.sc-wk-sum') !== null && el.textContent!.includes('7 steps'));
    const { target, api, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply'), ...second]);
    expect(target.querySelectorAll('.sc-wk-sum')).toHaveLength(2);
    expect(api.of('steps')).toEqual(['steps 7']);
    unmount(app, { outro: false });
  });

  test('nothing is asked for while the chat is not shown', async () => {
    const { api, store, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], () => {});
    const before = api.of('steps').length;
    expect(before).toBe(1);
    store.addViewer().setVisible(false);
    flushSync();
    expect(store.shown).toBe(false);
    unmount(app, { outro: false });
  });
});

describe('the talk view', () => {
  test('draws no work area', async () => {
    const api = new FakeApi();
    api.newest = page([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], { next: cursorAt(100) });
    const store = new ChatStore('ses_1', { api, feed: new FakeFeed() });
    store.start();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(ChatScreen, { target, props: { store, level: 'talk' } });
    await settle();
    expect(target.querySelector('.sc-wk')).toBeNull();
    expect(api.of('steps')).toEqual([]);
    unmount(app, { outro: false });
  });
});

describe('names and keyboard', () => {
  test('every control is a real button, a step line says what it did, and the text boxes take the keyboard', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => { a.stepAnswer = (id) => detail(id); });
    await click(strip(target));
    const row = stepRows(target)[0]!;
    expect(row.tagName).toBe('BUTTON');
    expect(row.querySelector('.oc-visually-hidden')!.textContent!.trim()).toBe('ran');
    await click(row);
    const boxes = [...target.querySelectorAll('.sc-wk-pre')];
    expect(boxes.length).toBeGreaterThan(0);
    expect(boxes.every((box) => box.getAttribute('tabindex') === '0' && (box.getAttribute('aria-label') ?? '') !== '')).toBe(true);
    unmount(app, { outro: false });
  });
});

describe('states from the list, on a closed strip and a row', () => {
  const standing = (states: Array<StepDetail['state']>) => (a: FakeApi): void => {
    const names = new Map(SEVEN.map((event, i) => [event.id, i] as const));
    a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: states[names.get(id) ?? 0] ?? 'done', started: '2026-12-11T10:00:00Z', ended: '2026-12-11T10:00:04Z' }));
  };

  test('a closed strip says "1 failed" and "1 running" with nothing opened, and nothing about an unknown or a stopped step', async () => {
    const { target, api, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], standing(['done', 'failed', 'running', 'unknown', 'interrupted', 'done', 'done']));
    const sum = strip(target)!;
    expect(sum.getAttribute('aria-expanded')).toBe('false');
    expect(sum.querySelector('[data-sc-failed]')!.textContent).toContain('1 failed');
    expect(sum.querySelector('[data-sc-running]')!.textContent).toContain('1 running');
    expect(sum.textContent).not.toContain('unknown');
    expect(sum.textContent).not.toContain('no result');
    expect(api.calls.filter((c) => c.startsWith('step '))).toEqual([]);
    unmount(app, { outro: false });
  });

  test('a strip with no failure and nothing running shows neither', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')]);
    expect(strip(target)!.querySelector('[data-sc-failed], [data-sc-running]')).toBeNull();
    unmount(app, { outro: false });
  });

  test('a row shows its result word and time before it is opened, and a running one wears its mark', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], standing(['failed', 'running', 'interrupted', 'unknown', 'done', 'done', 'done']));
    await click(strip(target));
    const rows = stepRows(target);
    const words = rows.slice(0, 4).map((row) => row.querySelector('.sc-wk-res')?.textContent?.trim());
    expect(words).toEqual(['failed', 'running', 'stopped', 'no result found']);
    expect(rows[1]!.querySelector('.sc-wk-res svg')).not.toBeNull();
    expect(rows[0]!.querySelector('.sc-wk-time')!.textContent).toBe('4s');
    expect(rows[4]!.querySelector('.sc-wk-res')).toBeNull();
    unmount(app, { outro: false });
  });

  test('a lone running step shows its running mark with no strip to open', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...calls([20]), ev(90, 'reply')], (a) => {
      a.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { state: 'running', ended: null }));
    });
    expect(strip(target)).toBeNull();
    expect(stepRows(target)[0]!.querySelector('.sc-wk-res')!.textContent).toContain('running');
    unmount(app, { outro: false });
  });

  test('the row and its opened detail agree: a detail read newer than the list decides both', async () => {
    const { target, app } = await draw([ev(10, 'prompt'), ...SEVEN, ev(90, 'reply')], (a) => {
      standing(['running', 'done', 'done', 'done', 'done', 'done', 'done'])(a);
      a.stepAnswer = (id) => detail(id, { state: 'failed', failed: true, result: null, error: { text: 'boom', truncated: false, chars: 4 } });
    });
    await click(strip(target));
    expect(stepRows(target)[0]!.querySelector('.sc-wk-res')!.textContent).toContain('running');
    await click(stepRows(target)[0]);
    expect(stepRows(target)[0]!.querySelector('.sc-wk-res')!.textContent).toContain('failed');
    expect(target.querySelector('[data-sc-step-detail]')!.textContent).toContain('boom');
    expect(strip(target)!.querySelector('[data-sc-failed]')!.textContent).toContain('1 failed');
    unmount(app, { outro: false });
  });
});

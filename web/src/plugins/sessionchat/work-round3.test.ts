/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { mount, unmount } from 'svelte';
import { det, draw, push, rows, settle, strip } from './fixtures/work-draw.test-helpers';
import ChatScreen from './ChatScreen.svelte';
import { OpenState } from './open-state';
import { ev, page, summaryOf } from './fixtures/chat';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';

afterEach(() => {
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  drafts.clear();
  sends.reset();
});

describe('A: refocusing a lone step that became a strip never scrolls the page', () => {
  test('the focus call carries preventScroll', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' })], (a) => { a.stepAnswer = (id) => det(id); });
    const first = d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!;
    first.focus();
    first.click();
    await settle();
    const spy = vi.spyOn(HTMLElement.prototype, 'focus');
    await push(d, 1, [ev(110, 'tool_call', { name: 'Bash' })], 110);
    expect(strip(d.target)!.getAttribute('aria-expanded')).toBe('true');
    expect(spy).toHaveBeenCalled();
    for (const call of spy.mock.calls) expect(call[0]).toEqual({ preventScroll: true });
    unmount(d.app);
  });
});

const details = (root: HTMLElement): Element[] => [...root.querySelectorAll('[data-sc-step-detail]')];

describe('E: what is open stays open when the run changes shape', () => {
  test('an opened lone step joined by older history opens its strip', async () => {
    const d = await draw([ev(50, 'tool_call', { name: 'Bash' }), ev(70, 'reply')], (a) => {
      a.stepAnswer = (id) => det(id);
      a.newest.next_before = 50;
      a.older = [page([ev(10, 'prompt'), ev(30, 'tool_call', { name: 'Bash' })])];
    });
    const first = d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!;
    first.click();
    await settle();
    expect(details(d.target)).toHaveLength(1);
    await d.store.loadOlder();
    await settle();
    expect(strip(d.target)!.getAttribute('aria-expanded')).toBe('true');
    expect(details(d.target)).toHaveLength(1);
    unmount(d.app);
  });

  test('an opened lone step joined by a second step while no work area was drawn (talk view) opens its strip', async () => {
    const opened = new OpenState();
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' })], (a) => { a.stepAnswer = (id) => det(id); }, 100, undefined, opened);
    d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!.click();
    await settle();
    unmount(d.app);
    document.body.innerHTML = '';
    d.api.forward = [page([ev(110, 'tool_call', { name: 'Bash' })], { next: `${110}` as never })];
    const again = document.createElement('div');
    document.body.appendChild(again);
    d.store.win.events = [...d.store.events, ev(110, 'tool_call', { name: 'Bash' })];
    const app = mount(ChatScreen, { target: again, props: { store: d.store, level: 'work', opened } });
    await settle();
    expect(strip(again)!.getAttribute('aria-expanded')).toBe('true');
    unmount(app);
  });

  test('a strip stays open when its first step leaves the window', () => {
    const state = new OpenState();
    state.setStrip(['a', 'b', 'c'], true);
    expect(state.stripOpen(['b', 'c'])).toBe(true);
    state.setStrip(['b', 'c'], false);
    expect(state.stripOpen(['b', 'c'])).toBe(false);
    expect(state.shouldOpen(['b', 'c'])).toBe(false);
  });

  test('an opened row past the first hundred stays drawn when older steps land on top', async () => {
    const run = Array.from({ length: 150 }, (_, i) => ev(200 + i, 'tool_call', { name: 'Bash' }));
    const older = Array.from({ length: 120 }, (_, i) => ev(20 + i, 'tool_call', { name: 'Bash' }));
    const d = await draw([...run, ev(900, 'reply')], (a) => {
      a.stepAnswer = (id) => det(id);
      a.newest.next_before = 200;
      a.older = [page([ev(10, 'prompt'), ...older])];
    });
    strip(d.target)!.click();
    await settle();
    d.target.querySelector<HTMLButtonElement>('.sc-wk-more')!.click();
    await settle();
    const target = run[120]!.id;
    const row = [...d.target.querySelectorAll<HTMLElement>('[data-sc-step-id]')].find((el) => el.dataset['scStepId'] === target)!;
    row.querySelector<HTMLButtonElement>('.sc-wk-row')!.click();
    await settle();
    await d.store.loadOlder();
    await settle();
    const drawnIds = [...d.target.querySelectorAll<HTMLElement>('[data-sc-step-id]')].map((el) => el.dataset['scStepId']);
    expect(drawnIds).toContain(target);
    unmount(d.app);
  });
});

describe('F: after show more, focus lands on a line that can take it', () => {
  test('a first new line that is gone hands focus to the next one that loaded', async () => {
    const steps = Array.from({ length: 250 }, (_, i) => ev(20 + i, 'tool_call', { name: 'Bash' }));
    const gone = steps[100]!.id;
    const d = await draw([ev(10, 'prompt'), ...steps, ev(500, 'reply')], (a) => {
      a.stepsAnswer = (ids) => ids.map((id) => (id === gone ? { id, available: false as const, reason: 'stale' as const } : summaryOf(id, { target: id })));
    });
    strip(d.target)!.click();
    await settle();
    d.target.querySelector<HTMLButtonElement>('.sc-wk-more')!.click();
    await settle();
    expect(document.activeElement).toBe(rows(d.target)[100]);
    unmount(d.app);
  });
});

describe('G: two views of one chat keep separate open state', () => {
  test('a step opened in one view is closed in the other, and closing in one leaves the other open', async () => {
    const a = new OpenState();
    const b = new OpenState();
    const d = await draw([ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' })], (api) => { api.stepAnswer = (id) => det(id); }, 100, undefined, a);
    d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!.click();
    await settle();
    const other = document.createElement('div');
    document.body.appendChild(other);
    const second = mount(ChatScreen, { target: other, props: { store: d.store, level: 'work', opened: b } });
    await settle();
    expect(details(other)).toHaveLength(0);
    other.querySelector<HTMLButtonElement>('.sc-wk-row')!.click();
    await settle();
    d.target.querySelector<HTMLButtonElement>('.sc-wk-row')!.click();
    await settle();
    expect(b.steps.size).toBe(1);
    expect(a.steps.size).toBe(0);
    expect(details(other)).toHaveLength(1);
    unmount(second);
    unmount(d.app);
  });
});

/** @vitest-environment jsdom */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import ChatScreen from './ChatScreen.svelte';
import { ChatStore } from './store.svelte';
import { ItemTitles, MAX_OPEN_READS, MAX_TITLES, itemTitles } from './item-titles.svelte';
import { centerTop } from './scroll';
import { FakeApi, FakeFeed, cursorAt, ev, page, row, summaryOf } from './fixtures/chat';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { markdownKit } from '../sdk/markdown';
import { taskManagerPopout } from '../taskmanager/popout';
import Markdown from '../sdk/Markdown.svelte';

const tm = vi.hoisted(() => ({ on: false }));
vi.mock('../sdk', async (original) => ({ ...(await original<typeof import('../sdk')>()), cplugRow: (id: string) => (id === 'taskmanager' ? { enabled: tm.on } : undefined) }));
vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), fetchItemWords: vi.fn() }));
import { fetchItemWords } from './api';

const css = (file: string): string => fs.readFileSync(path.join(__dirname, file), 'utf8');
const ruleOf = (sheet: string, selector: string): string => {
  const at = sheet.indexOf(`\n  ${selector} {`);
  return at < 0 ? '' : sheet.slice(at, sheet.indexOf('}', at));
};

/* the Task Manager */
const taskManagerIs = (on: boolean): void => { tm.on = on; };
const taskManagerOff = (): void => taskManagerIs(false);

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
};

async function draw(setup: (api: FakeApi) => void = () => {}, level: 'talk' | 'work' = 'work') {
  const api = new FakeApi();
  api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100) });
  setup(api);
  const store = new ChatStore('ses_1', { api, feed: new FakeFeed() });
  store.start();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ChatScreen, { target, props: { store, level } });
  await settle();
  return { target, store, api, app };
}

afterEach(() => {
  document.body.innerHTML = '';
  drafts.clear();
  sends.reset();
  vi.unstubAllGlobals();
  itemTitles.reset();
  taskManagerOff();
  vi.mocked(fetchItemWords).mockReset();
});

describe('2: the read-aloud labels stay inside the log, and go to answer scrolls only the log', () => {
  test('the log is the containing block of absolutely placed children', () => {
    expect(ruleOf(css('chat.css'), '.sc-log')).toMatch(/position:\s*relative/);
  });

  test('centerTop puts a line in the middle of the view and never goes below 0', () => {
    expect(centerTop(100, 500, 40, 400)).toBe(420);
    expect(centerTop(0, 10, 40, 400)).toBe(0);
    expect(centerTop(100, 500, 900, 400)).toBe(600);
  });

  test('go to answer never calls scrollIntoView (it moves every scrolling ancestor, the phone pane too)', async () => {
    const spy = vi.fn();
    Element.prototype.scrollIntoView = spy;
    vi.stubGlobal('CSS', { escape: (value: string) => value }); // jsdom has no CSS.escape
    const events = [ev(10, 'prompt'), ev(20, 'reply')];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.rowsAnswer = [row('r1', 'answered', { body: 'hello there', bound_event: events[0]!.id })];
    });
    (target.querySelector('button[aria-label="go to answer"]') as HTMLButtonElement).click();
    await settle();
    expect(spy).not.toHaveBeenCalled();
    unmount(app, { outro: false });
  });
});

describe('3: a long sender name shrinks, the time and the keys stay', () => {
  test('the title can shrink and ends in an ellipsis; the time and the keys never shrink', () => {
    const title = ruleOf(css('delivery-line.css'), '.sc-dlv-title');
    expect(title).toMatch(/min-width:\s*0/);
    expect(title).toMatch(/text-overflow:\s*ellipsis/);
    expect(title).not.toMatch(/flex:\s*none/);
    expect(ruleOf(css('delivery-line.css'), '.sc-dlv-time')).toMatch(/flex:\s*none/);
    expect(ruleOf(css('chat.css'), '.sc-keys')).toMatch(/flex:\s*none/);
  });
});

describe('3b: a narrow line with no text of its own keeps its title', () => {
  test('the title leaves a narrow line only when the line has text (a loaded skill is its name alone, so it must not draw blank)', () => {
    const narrow = css('chat.css').split('@container (max-width: 480px)')[1] ?? '';
    expect(narrow).toMatch(/\[data-kind='skill'\][^{]*:has\(\.sc-dlv-text:not\(:empty\)\)\s+\.sc-dlv-title/);
  });
});

describe('4: the strip\'s counts never overlap "failed"', () => {
  test('the strip and its counts wrap instead of overlapping (measured in a real browser at 320 to 390 px)', () => {
    expect(ruleOf(css('work.css'), '.sc-wk-sum')).toMatch(/flex-wrap:\s*wrap/);
    expect(ruleOf(css('work.css'), '.sc-wk-cnts')).toMatch(/flex-wrap:\s*wrap/);
  });
});

describe('5: the pop-out draws Claude\'s replies as markdown', () => {
  test('the pop-out part of the Task Manager registers the one safe renderer when it starts', () => {
    taskManagerPopout.start?.();
    expect(markdownKit()).not.toBeNull();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Markdown, { target, props: { text: 'a **bold** word and `code`' } });
    flushSync();
    expect(target.querySelector('strong')?.textContent).toBe('bold');
    expect(target.textContent).not.toContain('**');
    unmount(app, { outro: false });
  });
});

describe('6: a Task Manager line shows the item\'s title from the read route when the held groups lack it', () => {
  const CHANNEL = '<channel source="carnivore" source_kind="huddle" list="7">\nthe Task Manager list for X changed (item ids 91): read it (list 7) and answer there.\n</channel>';
  const drawChange = (on = true) => (taskManagerIs(on), draw((api) => {
    api.newest = page([ev(10, 'prompt', { origin: 'channel', origin_source: 'harness' })], { next: cursorAt(100) });
    api.body = async () => ({ body: CHANNEL, truncated: false, withheld: null });
  }));

  test('the title read lands in the line, and the item is read once', async () => {
    vi.mocked(fetchItemWords).mockResolvedValue({ title: 'fix the footer', text: 'long text' });
    const { target, app } = await drawChange();
    await settle();
    expect(target.querySelector('[data-sc-dlv-what]')?.textContent).toBe('fix the footer changed');
    expect(fetchItemWords).toHaveBeenCalledTimes(1);
    expect(vi.mocked(fetchItemWords).mock.calls[0]![0]).toBe(91);
    unmount(app, { outro: false });
  });

  test('the Task Manager feature off: nothing is read and the line keeps its words', async () => {
    vi.mocked(fetchItemWords).mockResolvedValue({ title: 'fix the footer' });
    const { target, app } = await drawChange(false);
    await settle();
    expect(fetchItemWords).not.toHaveBeenCalled();
    expect(target.querySelector('[data-sc-dlv-what]')?.textContent).toBe('an item changed');
    unmount(app, { outro: false });
  });

  test('a title with markup is drawn as plain text', async () => {
    vi.mocked(fetchItemWords).mockResolvedValue({ title: '<b>bold</b> **x**' });
    const { target, app } = await drawChange();
    await settle();
    expect(target.querySelector('[data-sc-dlv-what] b, [data-sc-dlv-what] strong')).toBeNull();
    expect(target.querySelector('[data-sc-dlv-what]')?.textContent).toBe('<b>bold</b> **x** changed');
    unmount(app, { outro: false });
  });

  test('a failed read keeps today\'s words and is not asked again', async () => {
    vi.mocked(fetchItemWords).mockRejectedValue(new Error('gone'));
    const { target, app } = await drawChange();
    await settle();
    expect(target.querySelector('[data-sc-dlv-what]')?.textContent).toBe('an item changed');
    itemTitles.want(91);
    await settle();
    expect(fetchItemWords).toHaveBeenCalledTimes(1);
    unmount(app, { outro: false });
  });

  test('the cache is bounded and reads run a few at a time', async () => {
    let open = 0;
    let most = 0;
    const gates: Array<() => void> = [];
    const titles = new ItemTitles(() => new Promise((resolve) => {
      open += 1; most = Math.max(most, open);
      gates.push(() => { open -= 1; resolve({ title: 't' }); });
    }));
    for (let id = 1; id <= 8; id += 1) titles.want(id);
    expect(most).toBe(MAX_OPEN_READS);
    while (gates.length) { gates.shift()!(); await settle(); }
    for (let id = 9; id <= MAX_TITLES + 20; id += 1) { titles.want(id); while (gates.length) { gates.shift()!(); await settle(); } }
    expect(titles.title(1)).toBeNull();
    expect(titles.title(MAX_TITLES + 20)).toBe('t');
  });
});

describe('7: an MCP step says its name once', () => {
  test('a step whose target is its own name is drawn once', async () => {
    const name = 'mcp__carnivore__task_manager_changes';
    const { target, app } = await draw((api) => {
      api.newest = page([ev(10, 'prompt'), ev(20, 'tool_call', { name })], { next: cursorAt(100) });
      api.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { kind: 'other', name, target: 'carnivore: task manager changes' }));
    });
    const line = target.querySelector('.sc-wk-row[data-sc-step-state="ready"]')!.textContent!;
    expect(line.split('task manager changes')).toHaveLength(2);
    unmount(app, { outro: false });
  });
});

const stubObserver = (): void => { vi.stubGlobal('ResizeObserver', class { observe(): void {} disconnect(): void {} }); };

describe('1: the view stays on the newest line through a clamp no hand made, and the phone has a latest key', () => {
  function geometry(log: HTMLElement, view: number) {
    const state = { height: 1000, top: 0 };
    Object.defineProperty(log, 'scrollHeight', { get: () => state.height, configurable: true });
    Object.defineProperty(log, 'clientHeight', { get: () => view, configurable: true });
    Object.defineProperty(log, 'scrollTop', { get: () => state.top, set: (v: number) => { state.top = Math.max(0, Math.min(v, state.height - view)); }, configurable: true });
    return state;
  }
  const addLine = async (log: HTMLElement): Promise<void> => {
    const line = document.createElement('div');
    line.setAttribute('data-sc-hint', 'x');
    log.querySelector('.sc-flow')!.appendChild(line);
    await settle();
  };

  test('an upward scroll the browser made by itself does not stop following; the next growth is followed to the end', async () => {
    stubObserver();
    const { target, app } = await draw();
    const log = target.querySelector<HTMLElement>('[data-sc-log]')!;
    const geo = geometry(log, 400);
    await addLine(log);
    expect(geo.top).toBe(600);
    geo.top = 574;
    log.dispatchEvent(new Event('scroll'));
    geo.height = 1500;
    await addLine(log);
    expect(geo.top).toBe(1100);
    unmount(app, { outro: false });
  });

  test('his own scroll up (a wheel, then the scroll) is held where he reads, never pulled down', async () => {
    stubObserver();
    const { target, app } = await draw();
    const log = target.querySelector<HTMLElement>('[data-sc-log]')!;
    const geo = geometry(log, 400);
    await addLine(log);
    log.dispatchEvent(new Event('wheel'));
    geo.top = 300;
    log.dispatchEvent(new Event('scroll'));
    geo.height = 1500;
    await addLine(log);
    expect(geo.top).not.toBe(1100);
    unmount(app, { outro: false });
  });

  test('a slow drag that starts inside the end slack is his whole gesture: the second event is his too, and the next line never pulls him back', async () => {
    stubObserver();
    const { target, app } = await draw();
    const log = target.querySelector<HTMLElement>('[data-sc-log]')!;
    const geo = geometry(log, 400);
    await addLine(log);
    expect(geo.top).toBe(600);
    log.dispatchEvent(new Event('scroll'));
    log.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    geo.top = 599;
    log.dispatchEvent(new Event('scroll'));
    geo.top = 595;
    log.dispatchEvent(new Event('scroll'));
    geo.height = 1500;
    await addLine(log);
    expect(geo.top).toBe(595);
    unmount(app, { outro: false });
  });
});

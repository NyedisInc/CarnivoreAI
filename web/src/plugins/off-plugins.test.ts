/** @vitest-environment jsdom */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { getContext, mount, unmount, type Component } from 'svelte';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { AUTO_RELOAD_STORAGE_KEY } from '../lib/version-watch/auto-reload';
import { bannerKind, dismissVersionBanner, versionWatch } from '../lib/version-watch/version-watch.svelte';
import { reach } from '../test-support/import-graph';
import { cplugEnablement } from './host/enablement.svelte';
import { preloadEnabled } from './host/readers';
import type { CplugWeb } from './sdk';
import { lazyComponent, lazyModule, openLazy, preloadLazy } from './sdk/lazy.svelte';
import { DRAFT_KEY_PREFIX, DRAFTS_KEY } from './sessionchat/stored-drafts';

const reload = vi.hoisted(() => vi.fn());
vi.mock('../lib/version-watch/auto-reload', async (original) => {
  const real = await original<typeof import('../lib/version-watch/auto-reload')>();
  return { ...real, browserDeps: () => ({ ...real.browserDeps(), reload }) };
});

const PLUGINS = dirname(fileURLToPath(import.meta.url));
const SRC = resolve(PLUGINS, '..');
const MANIFESTS = resolve(SRC, '../../src/plugins');

const STILL_LOADED = 'taskmanager';

function offByDefault(): string[] {
  const web = new Set(readdirSync(PLUGINS));
  return readdirSync(MANIFESTS).filter((id) => {
    if (!web.has(id) || id === STILL_LOADED) return false;
    try {
      return /^default_enabled = false$/m.test(readFileSync(join(MANIFESTS, id, 'carnivore.toml'), 'utf8'));
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code === 'ENOENT') return false;
      throw err;
    }
  });
}

function offFiles(entry: string): Array<[string, string]> {
  const found = reach(join(SRC, entry), { atOnce: true });
  const off = offByDefault();
  expect(off.length).toBeGreaterThan(5);
  // the Task Manager
  for (const id of off) expect(found.has(join(PLUGINS, id, 'index.ts')), `${entry} reaches ${id}`).toBe(true);
  expect(found.has(join(PLUGINS, STILL_LOADED, 'peek/TaskPeek.svelte')), `${entry} reaches a Task Manager screen`).toBe(true);
  return [...found].filter(([file]) => off.some((id) => file.startsWith(join(PLUGINS, id) + '/')))
    .map(([file, from]) => [file, `${relative(SRC, file)} <- ${relative(SRC, from ?? '')}`]);
}

test.each(['main.ts', 'popout/main.ts'])('%s loads no screen of a plugin that is off by default', (entry) => {
  expect(offFiles(entry).filter(([file]) => file.endsWith('.svelte')).map(([, line]) => line)).toEqual([]);
});

test('no boot file of a plugin that is off by default listens on the window or runs a timer, but the one that wipes stored drafts at sign-out', () => {
  const busy = /\b(?:window|document|globalThis)\.addEventListener\(|\bset(?:Interval|Timeout)\(/;
  expect(offFiles('main.ts').filter(([file]) => busy.test(readFileSync(file, 'utf8'))).map(([, line]) => line))
    .toEqual(['plugins/sessionchat/stored-drafts.ts <- plugins/sessionchat/cells.ts']);
});

test('signing out wipes unsent chat text from the browser while the session chat is off and its files were never loaded', async () => {
  await import('./sessionchat/cells');
  localStorage.setItem(`${DRAFT_KEY_PREFIX}ses_1`, '{"text":"secret","sent":null,"touched":1}');
  localStorage.setItem(DRAFTS_KEY, '[]');
  localStorage.setItem('carnivore.other', 'stays');
  window.dispatchEvent(new CustomEvent('logged-out'));
  expect(Object.keys(localStorage).filter((name) => name.startsWith('carnivore.'))).toEqual(['carnivore.other']);
  localStorage.clear();
});

const Words = ((anchor: ChildNode, props: { word: string }) => {
  anchor.before(document.createTextNode(`${props.word}:${getContext<string>('from') ?? 'none'}`));
  return {};
}) as unknown as Component<{ word: string }>;

let target: HTMLElement;
let ids = 0;
const freshId = (): string => `probe-${(ids += 1)}`;

beforeEach(() => {
  target = document.body.appendChild(document.createElement('div'));
});

afterEach(() => {
  target.remove();
  cplugEnablement.enabled = {};
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test('a screen fetched ahead is drawn in the same pass as its parent, never an empty moment later', async () => {
  const id = freshId();
  const Lazy = lazyComponent(async () => ({ default: Words }), id);
  await preloadLazy(id);
  const shown = mount(Lazy, { target, props: { word: 'now' }, context: new Map([['from', 'parent']]) });
  expect(target.textContent).toBe('now:parent');
  await unmount(shown);
});

test('a screen shown before its file is here is drawn when it lands, with its props and its parent\'s contexts', async () => {
  let land: (mod: { default: typeof Words }) => void = () => {};
  const Lazy = lazyComponent(() => new Promise<{ default: typeof Words }>((done) => { land = done; }), freshId());
  const shown = mount(Lazy, { target, props: { word: 'late' }, context: new Map([['from', 'parent']]) });
  await vi.waitFor(() => { land({ default: Words }); expect(target.textContent).toBe('late:parent'); });
  await unmount(shown);
});

test('a file that could not be fetched, ahead or at a showing, is offered as a reload; the window does it by itself once the server answers, one time', async () => {
  vi.useFakeTimers();
  sessionStorage.removeItem(AUTO_RELOAD_STORAGE_KEY);
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  const said = vi.spyOn(console, 'error').mockImplementation(() => {});
  let away = true;
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => {
    if (away) throw new TypeError('Failed to fetch');
    return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  const id = freshId();
  const Lazy = lazyComponent<{ word: string }>(() => Promise.reject(new TypeError('Failed to fetch dynamically imported module')), id);
  await preloadLazy(id);
  await vi.advanceTimersByTimeAsync(60_000);
  expect([bannerKind(versionWatch), reload.mock.calls.length]).toEqual(['file', 0]);
  away = false;
  await vi.advanceTimersByTimeAsync(60_000);
  expect(reload).toHaveBeenCalledTimes(1);
  dismissVersionBanner();
  expect(bannerKind(versionWatch)).toBeNull();
  const shown = mount(Lazy, { target, props: { word: 'one' } });
  await vi.advanceTimersByTimeAsync(60_000);
  expect(said).toHaveBeenCalled();
  expect([bannerKind(versionWatch), reload.mock.calls.length]).toEqual(['file', 1]);
  dismissVersionBanner();
  await unmount(shown);
});

test('two presses while a window\'s file is on its way open one window, for the second press', async () => {
  let land = (_mod: string): void => {};
  const file = lazyModule(() => new Promise<string>((resolve) => { land = resolve; }), 'two-presses');
  const opened: string[] = [];
  const presses = ['first agent', 'second agent'].map((who) => openLazy(file, () => opened.push(who)));
  land('the file');
  await Promise.all(presses);
  expect(opened).toEqual(['second agent']);
});

test('the files of a plugin that is on are fetched once the window is idle, those of one that is off never, until it is switched on', async () => {
  vi.useFakeTimers();
  const [on, off] = [freshId(), freshId()];
  const [onFile, offFile] = [vi.fn(async () => ({})), vi.fn(async () => ({}))];
  lazyModule(onFile, on);
  lazyModule(offFile, off);
  const ship = [on, off].map((id) => ({ id, manifest: { id, tier: 'builtin', default_enabled: id === on } }) as unknown as CplugWeb);
  preloadEnabled(ship);
  expect(onFile).not.toHaveBeenCalled();
  await vi.runAllTimersAsync();
  expect([onFile.mock.calls.length, offFile.mock.calls.length]).toEqual([1, 0]);
  cplugEnablement.enabled = { [on]: true, [off]: true };
  preloadEnabled(ship);
  await vi.runAllTimersAsync();
  expect([onFile.mock.calls.length, offFile.mock.calls.length]).toEqual([1, 1]);
});

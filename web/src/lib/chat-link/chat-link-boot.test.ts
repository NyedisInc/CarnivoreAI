/** @vitest-environment jsdom */
import { beforeEach, expect, test, vi } from 'vitest';
import { isHeld } from '../launchpad/home-boot-restore';

const page = vi.hoisted(() => ({ auth: { state: 'signed-in' }, sessions: { data: null as unknown }, opened: [] as string[][] }));
vi.mock('../../opscenter/api/auth.svelte', async (real) => ({ ...(await real<object>()), auth: page.auth }));
vi.mock('../../opscenter/api/sessions.svelte', async (real) => ({ ...(await real<object>()), sessions: page.sessions }));
vi.mock('../../opscenter/cells/terminal-group/open-session-chat', () => ({ openSessionChat: (...args: string[]) => { page.opened.push(args); return null; } }));
import { openChatFromHash } from './chat-link.svelte';
import { resetChatLinkTaken } from './link-taken';

beforeEach(() => {
  resetChatLinkTaken();
  page.opened.length = 0;
  page.sessions.data = null;
  window.history.replaceState(null, '', '/#chat/u1');
});

test('the link holds the screen from the address while the list is read, and by itself once it is followed', () => {
  openChatFromHash();
  expect([window.location.hash, isHeld(window, () => false)]).toEqual(['#chat/u1', true]);
  page.sessions.data = [{ session_uuid: 'u1', tmux_session: 'carnivore_a', session: { id: 'ses_a' } }];
  openChatFromHash();
  expect(page.opened).toEqual([['ses_a', 'carnivore_a']]);
  expect(window.location.hash).toBe('');
  expect(isHeld(window, () => false)).toBe(true);
  openChatFromHash();
  expect(page.opened).toHaveLength(1);
});

test('an asleep session opens its panel and nothing is opened or woken', () => {
  page.sessions.data = [{ session_uuid: 'u1', tmux_session: 'carnivore_a', asleep: true, session: { id: 'ses_a' } }];
  openChatFromHash();
  expect(page.opened).toEqual([]);
  expect(window.location.hash).toBe('#sessions/u1');
});

test('an asleep session\'s panel waits for the first paint, whose reset would close it', () => {
  let painted = false;
  vi.stubGlobal('AppBootComplete', { isComplete: () => painted });
  page.sessions.data = [];
  openChatFromHash();
  expect(window.location.hash).toBe('#chat/u1');
  painted = true;
  openChatFromHash();
  expect(window.location.hash).toBe('#sessions/u1');
  vi.unstubAllGlobals();
});

test('a plain home load is not held, so the last session still comes back beside home', () => {
  window.history.replaceState(null, '', '/');
  openChatFromHash();
  expect(isHeld(window, () => false)).toBe(false);
});

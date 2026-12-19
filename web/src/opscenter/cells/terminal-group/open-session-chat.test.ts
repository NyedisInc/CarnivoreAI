/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { terminalLayout } from '../../engine/layout.svelte';
import { takenSlots } from '../../engine/components-actions';
import { PRIMARY_SLOT } from '../../engine/model';
import { activeTabFor, resetTabCache, setGroups, tabsFor } from '../../engine/tab-groups.svelte';
import { widgetTabId } from '../../engine/widget-tabs';
import { viewport } from '../../engine/viewport.svelte';
import { PRIMARY_BIND_EVENT, watchPrimaryBind } from '../../engine/primary-bind';
import { MENU_PAGES } from '../../../lib/menu-page/menu-pages';
import { terminalScreenShowing } from '../../../lib/sidebar-shell/screen-showing';
import type { SlotId } from '../../engine/types';
import { phoneFace, setPhoneFace } from '../../phone/session-face.svelte';

let offered = true;
vi.mock('../../lib/widget-offer', () => ({ isWidgetOffered: () => offered }));
import { CHAT_WIDGET, chatOfferable, openSessionChat, type OpenChatDeps } from './open-session-chat';

const CHAT = widgetTabId(CHAT_WIDGET);
const SESSION_TAB = 'terminal:ses_b';
const live = { hostKey: 'local', agentFamily: 'claude', asleep: false, archived: false, closed: false };

afterEach(() => {
  landed.length = 0;
  setPhoneFace('terminal');
  delete (globalThis as { App?: unknown }).App;
  offered = true;
  viewport.wide = true;
  terminalLayout.restore(terminalLayout.snapshot());
  resetTabCache();
  localStorage.clear();
});

function resetGrid(): void {
  for (const slot of takenSlots(terminalLayout)) if (slot !== PRIMARY_SLOT) terminalLayout.remove(slot as SlotId);
}

let generation = 0;
const deps = (navigated: string[] = []): OpenChatDeps => ({
  navigate: (id) => { navigated.push(id); generation += 1; },
  rows: () => [],
  store: terminalLayout,
  screenShowing: terminalScreenShowing,
  navigationToken: () => generation,
  isCurrent: (token) => token === generation,
  target: window,
  landKeyboard: (tab) => { landed.push(tab); return () => undefined; },
});
const landed: string[] = [];

function boundTo(tmuxName: string): void {
  window.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: `ses_${tmuxName}`, tmuxName, tmuxEpoch: null } }));
}

describe('who is offered "open chat"', () => {
  test('a live local claude session, with the feature on, on a wide surface', () => {
    expect(chatOfferable(live)).toBe(true);
    expect(chatOfferable({ ...live, agentFamily: '' })).toBe(true);
  });

  test('not a codex or other family, a remote computer, a sleeping or closed one, or a browser or layout row', () => {
    expect(chatOfferable({ ...live, agentFamily: 'codex' })).toBe(false);
    expect(chatOfferable({ ...live, hostKey: 'peer-1' })).toBe(false);
    expect(chatOfferable({ ...live, asleep: true })).toBe(false);
    expect(chatOfferable({ ...live, archived: true })).toBe(false);
    expect(chatOfferable({ ...live, closed: true })).toBe(false);
    expect(chatOfferable({ ...live, kind: 'browser' })).toBe(false);
  });

  test('not while the feature is off; below 1024 it IS offered (it opens as the phone\'s chat face)', () => {
    offered = false;
    expect(chatOfferable(live)).toBe(false);
    offered = true;
    viewport.wide = false;
    expect(chatOfferable(live)).toBe(true);
  });
});

describe('opening the chat on a phone', () => {
  test('chooses the chat face for this device and brings the session to the strip\'s pane, placing no widget tab', () => {
    viewport.wide = false;
    setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, SESSION_TAB] } });
    const navigated: string[] = [];
    expect(openSessionChat('ses_b', 'cloude_ses_b', { ...deps(navigated), screenShowing: () => true, rows: () => [{ session: { id: 'ses_b' } } as never] })).toBe(PRIMARY_SLOT);
    expect(phoneFace.id).toBe('chat');
    expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
    expect(navigated).toEqual([]);
  });

  test('navigates to a session that is not on screen, and still chooses the chat', () => {
    viewport.wide = false;
    const navigated: string[] = [];
    expect(openSessionChat('ses_z', 'cloude_ses_z', { ...deps(navigated), screenShowing: () => false })).toBeNull();
    expect(phoneFace.id).toBe('chat');
    expect(navigated).toEqual(['ses_z']);
  });
});

describe('opening the chat', () => {
  test('lands the chat tab in the group that shows the session, selected, without navigating', () => {
    resetGrid();
    setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, SESSION_TAB] } });
    const navigated: string[] = [];
    expect(openSessionChat('ses_b', 'carnivore_b', deps(navigated))).toBe(PRIMARY_SLOT);
    expect(navigated).toEqual([]);
    expect(tabsFor(terminalLayout, PRIMARY_SLOT)).toEqual([PRIMARY_SLOT, SESSION_TAB, CHAT]);
    expect(activeTabFor(terminalLayout, PRIMARY_SLOT)).toBe(CHAT);
  });

  test('asks for the keyboard in the chat box once the tab is placed, and not for a session that is only being navigated to (#3515)', () => {
    resetGrid();
    setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, SESSION_TAB] } });
    openSessionChat('ses_b', 'carnivore_b', deps());
    expect(landed).toEqual([CHAT]);
    landed.length = 0;
    openSessionChat('ses_z', 'carnivore_z', { ...deps(), screenShowing: () => false });
    expect(landed).toEqual([]);
  });

  test('an existing chat tab is selected, never duplicated', () => {
    resetGrid();
    setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, SESSION_TAB, CHAT] } });
    openSessionChat('ses_b', 'carnivore_b', deps());
    openSessionChat('ses_b', 'carnivore_b', deps());
    expect(tabsFor(terminalLayout, PRIMARY_SLOT).filter((tab) => tab === CHAT)).toHaveLength(1);
    expect(activeTabFor(terminalLayout, PRIMARY_SLOT)).toBe(CHAT);
  });

  test('a session that is the page\'s own pane gets the chat beside it, without navigating', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_new', null);
    const navigated: string[] = [];
    expect(openSessionChat('ses_new', 'carnivore_new', deps(navigated))).toBe(PRIMARY_SLOT);
    expect(navigated).toEqual([]);
    expect(tabsFor(terminalLayout, PRIMARY_SLOT)).toContain(CHAT);
  });
});

describe('opening the chat of a session that is not on screen (the real layout store)', () => {
  test('the chat tab goes into THAT session\'s layout, never the one on screen', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_a', null);
    const stop = watchPrimaryBind(terminalLayout, window);
    const navigated: string[] = [];
    expect(openSessionChat('ses_b', 'carnivore_b', deps(navigated))).toBeNull();
    expect(navigated).toEqual(['ses_b']);
    expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
    boundTo('carnivore_b');
    return Promise.resolve().then(() => {
      expect(terminalLayout.session).toBe('carnivore_b');
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).toContain(CHAT);
      terminalLayout.bindSession('carnivore_a', null);
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
      stop();
    });
  });

  test('gives up cleanly when the owner goes somewhere else before the bind', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_a', null);
    const stop = watchPrimaryBind(terminalLayout, window);
    openSessionChat('ses_b', 'carnivore_b', deps());
    generation += 1;
    boundTo('carnivore_c');
    return Promise.resolve().then(() => {
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
      boundTo('carnivore_b');
      return Promise.resolve();
    }).then(() => {
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
      stop();
    });
  });
});

describe('opening the chat from Home or under a page that covers the terminal', () => {
  const screen = (name: string): void => { (globalThis as { App?: unknown }).App = { currentScreen: name }; };

  test('from Home the session is navigated to even though the layout store still names it', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_b', null);
    screen('launchpad');
    const navigated: string[] = [];
    openSessionChat('ses_b', 'carnivore_b', deps(navigated));
    expect(navigated).toEqual(['ses_b']);
  });

  test('on the terminal screen the same call does not navigate', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_b', null);
    screen('terminal');
    const navigated: string[] = [];
    openSessionChat('ses_b', 'carnivore_b', deps(navigated));
    expect(navigated).toEqual([]);
  });

  test('a menu page over the terminal counts as covering it', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_b', null);
    screen('terminal');
    const host = document.createElement('div');
    host.id = MENU_PAGES[0]!.containerId;
    host.appendChild(document.createElement('div'));
    document.body.appendChild(host);
    const navigated: string[] = [];
    openSessionChat('ses_b', 'carnivore_b', deps(navigated));
    host.remove();
    expect(navigated).toEqual(['ses_b']);
  });

  test('when the store already names the session the tab still waits for the bind, and lands after it', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_b', null);
    screen('launchpad');
    const stop = watchPrimaryBind(terminalLayout, window);
    expect(openSessionChat('ses_b', 'carnivore_b', deps())).toBeNull();
    expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
    boundTo('carnivore_b');
    return Promise.resolve().then(() => {
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).toContain(CHAT);
      stop();
    });
  });

  test('a session recreated under the same tmux name gets the chat in its NEW layout, not the old one', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_b', 1);
    const oldKey = terminalLayout.session;
    screen('launchpad');
    const stop = watchPrimaryBind(terminalLayout, window);
    openSessionChat('ses_b', 'carnivore_b', deps());
    window.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: 'ses_b', tmuxName: 'carnivore_b', tmuxEpoch: 2 } }));
    return Promise.resolve().then(() => {
      expect(terminalLayout.session).not.toBe(oldKey);
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).toContain(CHAT);
      stop();
    });
  });

  test('a newer press replaces the wait: the older one never places its tab and leaves no listener', () => {
    resetGrid();
    terminalLayout.bindSession('carnivore_a', null);
    const stop = watchPrimaryBind(terminalLayout, window);
    const added = vi.spyOn(window, 'addEventListener');
    const removed = vi.spyOn(window, 'removeEventListener');
    openSessionChat('ses_b', 'carnivore_b', deps());
    openSessionChat('ses_c', 'carnivore_c', deps());
    const bindListeners = (spy: typeof added): number => spy.mock.calls.filter((call) => call[0] === PRIMARY_BIND_EVENT).length;
    expect(bindListeners(added) - bindListeners(removed)).toBe(1);
    boundTo('carnivore_b');
    return Promise.resolve().then(() => {
      expect(tabsFor(terminalLayout, PRIMARY_SLOT)).not.toContain(CHAT);
      added.mockRestore(); removed.mockRestore();
      stop();
    });
  });
});

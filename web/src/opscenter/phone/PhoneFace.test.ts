/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

import PhoneTabs from './PhoneTabs.svelte';
import PhoneTabPane from './PhoneTabPane.svelte';
import { terminalLayout } from '../engine/layout.svelte';
import { resetTabCache, selectTab, setGroups } from '../engine/tab-groups.svelte';
import { PRIMARY_SLOT } from '../engine/model';
import { installPopoverPolyfill } from '../../lib/popover-jsdom-polyfill';
import { FACE_KEY, paneCoveredByFace, phoneFace, registerFaceCover, setPhoneFace } from './session-face.svelte';
import { keysState } from './face-keys';
import { coveredSessions } from '../api/covered-sessions.svelte';
import { attachedSessionIds } from '../api/master-all.svelte';
import { barLift, keyboardLift, keyboardOverlap, watchKeyboardOverlap } from './keyboard-overlap';
import { cplugEnablement } from '../../plugins/host/enablement.svelte';
import { LEVEL_KEY, setPhoneChatLevel } from '../../plugins/sessionchat/phone/level.svelte';
import { resetSessionFaces, registerSessionFace, TERMINAL_FACE } from '../../lib/session-faces/registry.svelte';
import PhoneChatFace from '../../plugins/sessionchat/phone/PhoneChatFace.svelte';
import PhoneLevelSwitch from '../../plugins/sessionchat/phone/PhoneLevelSwitch.svelte';
import { setChatDeps } from '../../plugins/sessionchat/registry.svelte';
import { FakeApi, FakeFeed } from '../../plugins/sessionchat/fixtures/chat';
import { approvals } from '../../lib/approvals/approvals.svelte';
import type { ApprovalItem } from '../../lib/approvals/approvals-model';
import { NOTE_HOLD_MS } from '../../plugins/sessionchat/phone/note-hold';

installPopoverPolyfill();

let featureOn = true;
vi.mock('../lib/widget-offer', () => ({ isWidgetOffered: () => featureOn }));
const crown = { role: 'none' as 'none' | 'master' | 'watcher', released: [] as string[], claimed: [] as string[], hold: null as Promise<void> | null, log: null as string[] | null };
vi.mock('../api/size-master.svelte', () => ({
  sizeMasterRole: () => crown.role,
  sizeMasterRefused: () => false,
  releaseSizeMaster: async (id: string) => { crown.released.push(id); crown.log?.push('release'); if (crown.hold) await crown.hold; crown.role = 'none'; crown.log?.push('release-answered'); },
  claimSizeMaster: async (id: string) => { crown.claimed.push(id); crown.log?.push('claim'); crown.role = 'master'; },
}));
const started: Array<{ slot: string; disposed: boolean }> = [];
vi.mock('../cells/terminal-live/client', () => ({
  startLiveTerminal: (_host: HTMLElement, slot: string) => {
    const handle = { slot, disposed: false };
    started.push(handle);
    return { client: {}, dispose: () => (handle.disposed = true) };
  },
}));
const failures: string[] = [];
const cards: Array<Record<string, string | undefined>> = [];
vi.mock('../../lib/sidebar-shell/interaction-globals', () => ({
  announceFailure: (text: string, opts: Record<string, string | undefined> = {}) => {
    failures.push(text);
    cards.push(opts);
  },
}));
vi.mock('../cells/terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));
vi.mock('../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../api/host')>()), primarySessionId: () => 'ses_a' }));
let rows: Array<Record<string, unknown>> = [];
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return { ...actual, sessions: { get data() { return rows; }, status: 'ok', refresh: vi.fn(), fetchedAt: 1, error: null, stop() {} } };
});

const mk = (id: string, status = 'idle', extra: Record<string, unknown> = {}) => ({
  session: { id }, label: id, agent_family: 'claude', tmux_session: `cloude_${id}`, activity_status: status, startup_gate: null, unread: false, pinned_theme: null, host_key: 'local', ...extra,
});
const votes: Array<{ client: unknown; hidden: boolean }> = [];
const PAGE = { page: true };
const apps: Array<ReturnType<typeof mount>> = [];

function draw(component: any): HTMLElement {
  const target = document.createElement('div');
  document.body.appendChild(target);
  apps.push(mount(component, { target, props: {} }));
  flushSync();
  return target;
}
const settle = async (): Promise<void> => { for (let i = 0; i < 24; i += 1) await Promise.resolve(); flushSync(); };

beforeEach(() => {
  featureOn = true;
  rows = [mk('ses_a'), mk('ses_b')];
  crown.role = 'none'; crown.released = []; crown.claimed = [];
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe(): void {} unobserve(): void {} disconnect(): void {} };
  (globalThis as Record<string, unknown>).TerminalController = PAGE;
  (globalThis as Record<string, unknown>).TerminalSizeVote = { setTabHidden: (client: unknown, hidden: boolean) => votes.push({ client, hidden }) };
  setChatDeps({ api: new FakeApi(), feed: new FakeFeed() });
  resetSessionFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'cplug.sessionchat.phone.chat', component: PhoneChatFace, controls: PhoneLevelSwitch });
  localStorage.clear();
  setPhoneFace(TERMINAL_FACE);
  setPhoneChatLevel('work');
  localStorage.clear();
  terminalLayout.bindSession('cloude_ses_a', 1);
  setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, 'terminal:ses_b'] } });
});

afterEach(async () => {
  for (const app of apps.splice(0)) await unmount(app);
  setChatDeps(null);
  terminalLayout.bindSession('');
  resetTabCache();
  document.body.replaceChildren();
  started.length = 0;
  votes.length = 0;
  delete (globalThis as Record<string, unknown>).TerminalKeyBar;
});

describe('the switch', () => {
  test('is offered with the feature on, defaults to the terminal and draws no chat until chosen', async () => {
    const strip = draw(PhoneTabs);
    const pane = draw(PhoneTabPane);
    await settle();
    expect(strip.querySelector('[data-phone-face-bar]')).not.toBeNull();
    const picked = strip.querySelector('[data-face][aria-checked="true"]');
    expect(picked?.getAttribute('data-face')).toBe('terminal');
    expect(pane.querySelector('[data-phone-face-pane]')).toBeNull();
    expect(localStorage.getItem(FACE_KEY)).toBeNull();
  });

  test('is not offered while the feature is off, for a codex session or one on another computer', async () => {
    featureOn = false;
    expect(draw(PhoneTabs).querySelector('[data-phone-face-bar]')).toBeNull();
    featureOn = true;
    rows = [mk('ses_a', 'idle', { agent_family: 'codex' })];
    expect(draw(PhoneTabs).querySelectorAll('[data-phone-face-bar]')).toHaveLength(0);
    rows = [mk('ses_a', 'idle', { host_key: 'peer-1' })];
    expect(draw(PhoneTabs).querySelectorAll('[data-phone-face-bar]')).toHaveLength(0);
  });

  test('a tap chooses the chat, remembers it on this device and the pane draws it with no live terminal', async () => {
    const strip = draw(PhoneTabs);
    const pane = draw(PhoneTabPane);
    (strip.querySelector('[data-face="chat"]') as HTMLElement).click();
    await settle();
    expect(localStorage.getItem(FACE_KEY)).toBe('chat');
    expect(pane.querySelector('[data-phone-face-pane="chat"] [data-phone-chat-face]')).not.toBeNull();
    expect(started).toHaveLength(0);
    (strip.querySelector('[data-face="terminal"]') as HTMLElement).click();
    await settle();
    expect(pane.querySelector('[data-phone-face-pane]')).toBeNull();
    expect(phoneFace.id).toBe(TERMINAL_FACE);
  });

  test('a chosen chat falls back to the terminal where it cannot be drawn, and the choice is kept', async () => {
    setPhoneFace('chat');
    rows = [mk('ses_a', 'idle', { agent_family: 'codex' })];
    const pane = draw(PhoneTabPane);
    await settle();
    expect(pane.querySelector('[data-phone-face-pane]')).toBeNull();
    expect(phoneFace.id).toBe('chat');
  });
});

describe('the terminal under the chat', () => {
  test('the page pane withdraws its vote while the chat shows and rejoins when the terminal returns', async () => {
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    expect(votes.at(-1)).toEqual({ client: PAGE, hidden: true });
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(votes.at(-1)).toEqual({ client: PAGE, hidden: false });
  });

  test('reading the chat reports the page pane focused (unread clears), and only while the chat shows', async () => {
    const reads: boolean[] = [];
    (globalThis as Record<string, unknown>).TerminalViewerFocus = { setReading: (_c: unknown, on: boolean) => reads.push(on) };
    draw(PhoneTabPane);
    await settle();
    expect(reads).toEqual([]);
    setPhoneFace('chat');
    await settle();
    expect(reads).toEqual([true]);
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(reads).toEqual([true, false]);
    delete (globalThis as Record<string, unknown>).TerminalViewerFocus;
  });

  test('a size crown this tab holds is given back, and taken again only when nobody holds it', async () => {
    crown.role = 'master';
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    expect(crown.released).toEqual(['ses_a']);
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
  });

  test('a crown another window took meanwhile is left with it', async () => {
    crown.role = 'master';
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    crown.role = 'watcher';
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(crown.claimed).toEqual([]);
  });

  test('a tab for another session shows its chat with no live client either', async () => {
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, 'terminal:ses_b'] } });
    selectTab(terminalLayout, PRIMARY_SLOT, 'terminal:ses_b');
    await settle();
    expect(pane.querySelector('[data-phone-face-pane="chat"]')).not.toBeNull();
    expect(started).toHaveLength(0);
  });
});

describe('the keys under the chat', () => {
  function installBar(): HTMLElement {
    const bar = document.createElement('div');
    bar.id = 'terminal-key-bar';
    document.body.appendChild(bar);
    (globalThis as Record<string, unknown>).TerminalKeyBar = { element: () => bar };
    return bar;
  }

  test('are on for a session at rest on the page pane: the bar takes the touch size and no note shows', async () => {
    const bar = installBar();
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    await settle();
    expect(bar.dataset.face).toBe('chat');
    expect(bar.dataset.keys).toBe('on');
    expect(pane.querySelector('[data-sc-keys-note]')).toBeNull();
  });

  test('are off, with one line and a button to the terminal, while a question may be open', async () => {
    const bar = installBar();
    rows = [mk('ses_a', 'question')];
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    await settle();
    expect(bar.dataset.keys).toBe('off');
    expect(pane.querySelector('[data-sc-keys-note="question"]')).not.toBeNull();
    expect(pane.querySelector('[data-sc-keys-note] span')?.textContent).toBe('claude is waiting in the terminal');
    (pane.querySelector('[data-sc-open-terminal]') as HTMLElement).click();
    await settle();
    expect(phoneFace.id).toBe(TERMINAL_FACE);
    expect(bar.dataset.face).toBeUndefined();
  });

  test('while a question waits the conversation ends with its card, which carries the terminal key, and the keys note is not drawn a second time', async () => {
    const bar = installBar();
    rows = [mk('ses_a', 'question')];
    approvals.items = [{ id: 'dlg:ses_a:q', source: 'dialog', host: 'local', session_id: 'ses_a', kind: 'ask_user_question', question: 'Which color?', fingerprint: 'f',
      rows: [{ label: 'Red', role: 'option' }, { label: 'Blue', role: 'option' }], questions_state: 'no_transcript' }];
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    await settle();
    expect(bar.dataset.keys).toBe('off');
    expect(pane.querySelector('[data-sc-ask]')).not.toBeNull();
    expect(pane.querySelector('[data-sc-keys-note]')).toBeNull();
    expect(pane.querySelector('[data-sc-wait]')).toBeNull();
    (pane.querySelector('[data-sc-ask-terminal]') as HTMLElement).click();
    await settle();
    expect(phoneFace.id).toBe(TERMINAL_FACE);
    approvals.items = [];
  });

  test('a wait with nothing to answer here shows ONE message, the keys note, not the yellow chip as well', async () => {
    installBar();
    rows = [mk('ses_a', 'question')];
    approvals.items = [];
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    await settle();
    expect(pane.querySelector('[data-sc-keys-note="question"]')).not.toBeNull();
    expect(pane.querySelector('[data-sc-wait]')).toBeNull();
    expect(pane.querySelector('[data-sc-ask]')).toBeNull();
  });

  test('no keys note while a card shows, nor for one watcher cycle after a card is replaced, even when the status reads unknown', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      installBar();
      rows = [mk('ses_a', 'unknown')];
      const ask = (id: string): ApprovalItem => ({ id: `dlg:ses_a:${id}`, source: 'dialog', host: 'local', session_id: 'ses_a', kind: 'ask_user_question', question: 'Which?', fingerprint: id,
        rows: [{ label: 'Red', role: 'option' }], questions_state: 'no_transcript' });
      approvals.items = [ask('2')];
      setPhoneFace('chat');
      const pane = draw(PhoneTabPane);
      await settle();
      expect(pane.querySelector('[data-sc-ask]')).not.toBeNull();
      expect(pane.querySelector('[data-sc-keys-note]')).toBeNull();
      approvals.items = [];
      await settle();
      expect(pane.querySelector('[data-sc-ask]')).toBeNull();
      expect(pane.querySelector('[data-sc-keys-note]')).toBeNull();
      approvals.items = [ask('3')];
      await settle();
      expect(pane.querySelector('[data-sc-keys-note]')).toBeNull();
      approvals.items = [];
      await settle();
      vi.advanceTimersByTime(NOTE_HOLD_MS + 50);
      await settle();
      expect(pane.querySelector('[data-sc-keys-note="unknown"]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
      approvals.items = [];
    }
  });

  test('the note for an unknown status says so in its own words, and the button is one short word that fits a 360px row', async () => {
    installBar();
    rows = [mk('ses_a', 'unknown')];
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    await settle();
    expect(pane.querySelector('[data-sc-keys-note="unknown"] span')?.textContent).toBe('status unknown, check the terminal');
    const button = pane.querySelector('[data-sc-open-terminal]') as HTMLElement;
    expect(button.textContent?.trim()).toBe('terminal');
    expect(button.getAttribute('aria-label')).toBe('open the terminal');
  });

  test('keysState: only a known quiet or working session, on the pane the bar types into, takes keys', () => {
    const r = (activity_status: string | null, startup_gate: string | null = null) => ({ activity_status, startup_gate }) as never;
    expect(keysState(r('idle'), true)).toBe('on');
    expect(keysState(r('working'), true)).toBe('on');
    expect(keysState(r('question'), true)).toBe('question');
    expect(keysState(r('notice'), true)).toBe('question');
    expect(keysState(r('unknown'), true)).toBe('unknown');
    expect(keysState(r(null), true)).toBe('unknown');
    expect(keysState(r('idle', 'awaiting_startup_prompt'), true)).toBe('question');
    expect(keysState(null, true)).toBe('unknown');
    expect(keysState(r('idle'), false)).toBe('elsewhere');
  });
});

describe('the keyboard', () => {
  test('lifts the face by what the keyboard covers, and not for a collapsing URL bar', () => {
    expect(keyboardOverlap(700, 740, { height: 440, offsetTop: 0 })).toBe(260);
    expect(keyboardOverlap(700, 740, { height: 700, offsetTop: 0 })).toBe(0);
    expect(keyboardOverlap(400, 740, { height: 440, offsetTop: 0 })).toBe(0);
    expect(keyboardOverlap(700, 740, null)).toBe(0);
  });

  test('a page zoom (a pinch, or iOS zooming to a small field) is not a keyboard: no lift for the face or the bar (review 2026-12-10, finding 9)', () => {
    const zoomed = { height: 400, offsetTop: 0, scale: 1.85 };
    expect(keyboardOverlap(700, 740, zoomed)).toBe(0);
    expect(barLift(774, 740, zoomed)).toBe(0);
    expect(keyboardOverlap(700, 740, { height: 440, offsetTop: 0, scale: 1 })).toBe(260);
    expect(barLift(774, 740, { height: 440, offsetTop: 0, scale: 1.004 })).toBe(334);
  });
});

describe('the keyboard lifts the key bar with the face', () => {
  test('keyboardLift adds the bar own height to what the keyboard covers, and nothing without a keyboard', () => {
    expect(keyboardLift(260, 51)).toBe(311);
    expect(keyboardLift(260, 0)).toBe(260);
    expect(keyboardLift(0, 51)).toBe(0);
  });

  test('barLift puts the bar bottom on the keyboard, measured on the bar itself (a strip between pane and bar is allowed)', () => {
    expect(barLift(774, 740, { height: 440, offsetTop: 0 })).toBe(334);
    expect(barLift(774, 740, { height: 700, offsetTop: 0 })).toBe(0);
    expect(barLift(774, 740, null)).toBe(0);
  });

  test('watchKeyboardOverlap sets the face lift and the bar lift, and clears both when stopped', () => {
    const vv = new EventTarget() as EventTarget & { height: number; offsetTop: number };
    vv.height = 440; vv.offsetTop = 0;
    Object.defineProperty(globalThis, 'visualViewport', { configurable: true, value: vv });
    Object.defineProperty(globalThis, 'innerHeight', { configurable: true, value: 740 });
    const face = document.createElement('div');
    const box = document.createElement('div');
    box.getBoundingClientRect = () => ({ bottom: 700 }) as DOMRect;
    const bar = document.createElement('div');
    Object.defineProperty(bar, 'offsetHeight', { configurable: true, value: 51 });
    bar.getBoundingClientRect = () => ({ bottom: 774 - Number.parseInt(bar.style.getPropertyValue('--phone-face-kb') || '0', 10) }) as DOMRect;
    const stop = watchKeyboardOverlap(face, box, '--phone-face-kb', bar);
    expect(face.style.getPropertyValue('--phone-face-kb')).toBe('311px');
    expect(bar.style.getPropertyValue('--phone-face-kb')).toBe('334px');
    vv.dispatchEvent(new Event('resize'));
    expect(bar.style.getPropertyValue('--phone-face-kb')).toBe('334px');
    vv.height = 700;
    vv.dispatchEvent(new Event('resize'));
    expect(bar.style.getPropertyValue('--phone-face-kb')).toBe('0px');
    stop();
    expect(face.style.getPropertyValue('--phone-face-kb')).toBe('');
    expect(bar.style.getPropertyValue('--phone-face-kb')).toBe('');
    Reflect.deleteProperty(globalThis, 'visualViewport');
  });
});

describe('the switch row', () => {
  test('carries no session name (the tab above names it) and draws the switch in the quiet small form', async () => {
    const strip = draw(PhoneTabs);
    await settle();
    expect(strip.querySelector('[data-phone-face-name]')).toBeNull();
    expect(strip.querySelector('[data-phone-face-bar] .oc-segmented[data-quiet]')).not.toBeNull();
  });

  test('draws the chat talk | work switch only while the chat shows, and the choice is kept on this device', async () => {
    localStorage.removeItem(LEVEL_KEY);
    const strip = draw(PhoneTabs);
    await settle();
    expect(strip.querySelector('[data-phone-face-controls]')).toBeNull();
    setPhoneFace('chat');
    await settle();
    const controls = strip.querySelector('[data-phone-face-controls]') as HTMLElement;
    expect(controls.querySelector('[data-level][aria-checked="true"]')?.getAttribute('data-level')).toBe('work');
    (controls.querySelector('[data-level="talk"]') as HTMLElement).click();
    await settle();
    expect(localStorage.getItem(LEVEL_KEY)).toBe('talk');
    expect(controls.querySelector('[data-level][aria-checked="true"]')?.getAttribute('data-level')).toBe('talk');
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(strip.querySelector('[data-phone-face-controls]')).toBeNull();
    localStorage.removeItem(LEVEL_KEY);
  });

  test('the chosen level reaches the chat face drawn in the pane', async () => {
    setPhoneFace('chat');
    const pane = draw(PhoneTabPane);
    const strip = draw(PhoneTabs);
    await settle();
    expect(pane.querySelector('[data-phone-chat-face]')?.getAttribute('data-sc-level')).toBe('work');
    (strip.querySelector('[data-level="talk"]') as HTMLElement).click();
    await settle();
    expect(pane.querySelector('[data-phone-chat-face]')?.getAttribute('data-sc-level')).toBe('talk');
    localStorage.removeItem(LEVEL_KEY);
  });
});

describe('a chat that will cover the pane sends no grid (review 2026-12-10, finding 1)', () => {
  const phoneWidth = (matches: boolean): void => {
    (globalThis as Record<string, unknown>).matchMedia = () => ({ matches });
  };
  afterEach(() => { delete (globalThis as Record<string, unknown>).matchMedia; });

  test('covered with the chat chosen on a phone, even before the listing row is here; not on the terminal face or a wide window', () => {
    phoneWidth(true);
    expect(paneCoveredByFace()).toBe(false);
    setPhoneFace('chat');
    expect(paneCoveredByFace()).toBe(true);
    rows = [];
    expect(paneCoveredByFace()).toBe(true);
    phoneWidth(false);
    expect(paneCoveredByFace()).toBe(false);
  });

  test('a reload: the feature switch has not answered and the row is not listed yet, and the chosen chat still counts as covering', () => {
    phoneWidth(true);
    setPhoneFace('chat');
    featureOn = false;
    rows = [];
    expect(paneCoveredByFace()).toBe(true);
    cplugEnablement.read = true;
    rows = [mk('ses_a')];
    expect(paneCoveredByFace()).toBe(false);
    cplugEnablement.read = false;
  });

  test('a reload with the row cached and the feature switch not answered yet still counts as covered, for the page and for a target (measured: 124x47 became 80x24)', () => {
    phoneWidth(true);
    setPhoneFace('chat');
    featureOn = false;
    cplugEnablement.read = false;
    rows = [mk('ses_a'), mk('ses_b', 'idle', { agent_family: 'shell' })];
    expect(paneCoveredByFace()).toBe(true);
    expect(paneCoveredByFace('ses_a')).toBe(true);
    expect(paneCoveredByFace('ses_b')).toBe(false);
    cplugEnablement.read = true;
    expect(paneCoveredByFace('ses_a')).toBe(false);
  });

  test('a session the chat cannot draw is not covered, so its terminal still sends its grid', () => {
    phoneWidth(true);
    setPhoneFace('chat');
    rows = [mk('ses_a', 'idle', { agent_family: 'codex' })];
    expect(paneCoveredByFace()).toBe(false);
    expect(paneCoveredByFace('ses_a')).toBe(false);
  });

  test('the TARGET decides, not the page: a shell page opening a claude session is covered, and a chat page opening a shell is not', () => {
    phoneWidth(true);
    setPhoneFace('chat');
    rows = [mk('ses_a', 'idle', { agent_family: 'shell' }), mk('ses_b')];
    expect(paneCoveredByFace()).toBe(false);
    expect(paneCoveredByFace('ses_b')).toBe(true);
    expect(paneCoveredByFace('cloude_ses_b')).toBe(true);
    rows = [mk('ses_a'), mk('ses_b', 'idle', { agent_family: 'shell' })];
    expect(paneCoveredByFace()).toBe(true);
    expect(paneCoveredByFace('ses_b')).toBe(false);
    expect(paneCoveredByFace('cloude_ses_b')).toBe(false);
  });

  test('an adopted plain shell (empty family, no conversation id) is not covered and votes; an empty family with a conversation id, or a claude row without one yet, is', () => {
    phoneWidth(true);
    setPhoneFace('chat');
    featureOn = true;
    cplugEnablement.read = true;
    const adopted = mk('ses_sh', 'idle', { agent_family: null, claude_session_uuid: null });
    const emptyWithUuid = mk('ses_u', 'idle', { agent_family: null, claude_session_uuid: 'c1' });
    const claudeNoUuid = mk('ses_c', 'idle', { claude_session_uuid: null });
    rows = [adopted, emptyWithUuid, claudeNoUuid];
    expect(paneCoveredByFace('ses_sh')).toBe(false);
    expect(paneCoveredByFace('ses_u')).toBe(true);
    expect(paneCoveredByFace('ses_c')).toBe(true);
  });

  test('an unknown or new target counts as covered while a face is chosen, and never on a wide window or the terminal face', () => {
    phoneWidth(true);
    setPhoneFace('chat');
    rows = [mk('ses_a', 'idle', { agent_family: 'shell' })];
    expect(paneCoveredByFace(null)).toBe(true);
    expect(paneCoveredByFace('cloude_not_listed_yet')).toBe(true);
    phoneWidth(false);
    expect(paneCoveredByFace(null)).toBe(false);
    phoneWidth(true);
    setPhoneFace(TERMINAL_FACE);
    expect(paneCoveredByFace(null)).toBe(false);
  });

  test('registerFaceCover hands the question to the classic size-vote module', () => {
    const seen: Array<() => boolean> = [];
    (globalThis as Record<string, unknown>).TerminalSizeVote = { setFaceCover: (probe: () => boolean) => seen.push(probe) };
    registerFaceCover();
    expect(seen).toHaveLength(1);
    expect(seen[0]).toBe(paneCoveredByFace);
  });
});

describe('a covered terminal takes no keyboard input (review 2026-12-10, finding 2)', () => {
  test('the page terminal is inert and unfocused while the chat shows, and live again on the terminal face', async () => {
    const host = document.createElement('div');
    host.id = 'terminal';
    const input = document.createElement('textarea');
    host.appendChild(input);
    document.body.appendChild(host);
    input.focus();
    expect(document.activeElement).toBe(input);
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    expect(host.hasAttribute('inert')).toBe(true);
    expect(document.activeElement).not.toBe(input);
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(host.hasAttribute('inert')).toBe(false);
  });
});

describe('the key bar under a chat sends through the server, bound to the session shown (review 2026-12-10, finding 3)', () => {
  const pressed: Array<[string, string]> = [];
  let refusal: Error | null = null;
  let sender: ((name: string) => void) | null = null;
  beforeEach(() => {
    pressed.length = 0; refusal = null; sender = null; failures.length = 0; cards.length = 0;
    (globalThis as Record<string, unknown>).DPad = { setFaceSender: (fn: ((name: string) => void) | null) => { sender = fn; } };
    resetSessionFaces();
    registerSessionFace({
      id: 'chat', widgetId: 'core.sessionchat', labelKey: 'cplug.sessionchat.phone.chat', component: PhoneChatFace, controls: PhoneLevelSwitch,
      pressKey: async (id: string, name: string) => { pressed.push([id, name]); if (refusal) throw refusal; },
    });
  });
  afterEach(() => { delete (globalThis as Record<string, unknown>).DPad; });

  test('a key tapped under the chat goes to the shown session through the face, and the terminal face installs no sender', async () => {
    draw(PhoneTabPane);
    await settle();
    expect(sender).toBeNull();
    setPhoneFace('chat');
    await settle();
    expect(sender).not.toBeNull();
    sender!('ENTER');
    expect(pressed).toEqual([['ses_a', 'ENTER']]);
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(sender).toBeNull();
  });

  test('a refusal is said in one plain sentence and nothing else happens', async () => {
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    refusal = new Error('a question is open in the terminal. open the terminal to answer it.');
    sender!('DOWN');
    await settle();
    expect(failures).toEqual(['a question is open in the terminal. open the terminal to answer it.']);
  });

  test('the refusal card puts the sentence in its heading, because a phone shows only the heading until the card is opened', async () => {
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    refusal = new Error('a question is open in the terminal. open the terminal to answer it.');
    sender!('DOWN');
    await settle();
    expect(cards).toEqual([{
      title: 'a question is open in the terminal. open the terminal to answer it.',
      surface: 'session chat',
      body: 'the key was not sent.',
    }]);
  });
});

describe('text for the covered terminal goes to the chat box (review 2026-12-10, finding 4)', () => {
  test('paste, slash and mic text reach the face for the session shown, and the terminal gets it back with the terminal face', async () => {
    const inserted: Array<[string, string]> = [];
    let sink: ((text: string) => boolean) | null = null;
    (globalThis as Record<string, unknown>).TerminalSizeVote = {
      setTabHidden: () => {}, setFaceText: (fn: ((text: string) => boolean) | null) => { sink = fn; },
    };
    resetSessionFaces();
    registerSessionFace({
      id: 'chat', widgetId: 'core.sessionchat', labelKey: 'cplug.sessionchat.phone.chat', component: PhoneChatFace, controls: PhoneLevelSwitch,
      insertText: (id: string, text: string) => { inserted.push([id, text]); },
    });
    draw(PhoneTabPane);
    await settle();
    expect(sink).toBeNull();
    setPhoneFace('chat');
    await settle();
    expect(sink!('pasted words')).toBe(true);
    expect(inserted).toEqual([['ses_a', 'pasted words']]);
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(sink).toBeNull();
  });
});

describe('the crown and the vote around a chat (review 2026-12-10, findings 5 to 7)', () => {
  test('5: while the chat covers a session master all does not attach it; the terminal returning attaches it again', async () => {
    crown.role = 'master';
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    expect(coveredSessions.has('ses_a')).toBe(true);
    expect(attachedSessionIds()).not.toContain('ses_a');
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(coveredSessions.has('ses_a')).toBe(false);
    expect(attachedSessionIds()).toContain('ses_a');
  });

  test('6: the page going away under a chat sends no vote and claims no crown; the terminal face then rejoins on the next visit', async () => {
    crown.role = 'master';
    setPhoneFace('chat');
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(PhoneTabPane, { target, props: {} });
    flushSync();
    await settle();
    const before = votes.length;
    await unmount(app);
    await settle();
    expect(votes.slice(before)).toEqual([]);
    expect(crown.claimed).toEqual([]);
    expect(coveredSessions.has('ses_a')).toBe(false);
    setPhoneFace(TERMINAL_FACE);
    draw(PhoneTabPane);
    await settle();
    expect(votes.at(-1)).toEqual({ client: PAGE, hidden: false });
  });

  test('7: moving the chat to another session never takes the crown back on the one left', async () => {
    crown.role = 'master';
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    expect(crown.released).toEqual(['ses_a']);
    crown.role = 'none';
    selectTab(terminalLayout, PRIMARY_SLOT, 'terminal:ses_b');
    await settle();
    expect(crown.claimed).toEqual([]);
    expect(coveredSessions.has('ses_a')).toBe(false);
    expect(coveredSessions.has('ses_b')).toBe(true);
  });

  test('7: chat then terminal before the release answered claims only after the release, so the crown is not lost', async () => {
    crown.role = 'master';
    const order: string[] = [];
    let answer: () => void = () => {};
    crown.hold = new Promise<void>((resolve) => { answer = resolve; });
    crown.log = order;
    setPhoneFace('chat');
    draw(PhoneTabPane);
    await settle();
    setPhoneFace(TERMINAL_FACE);
    await settle();
    expect(order).toEqual(['release']);
    answer();
    await settle();
    expect(order).toEqual(['release', 'release-answered', 'claim']);
    crown.hold = null; crown.log = null;
  });
});

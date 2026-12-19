/** @vitest-environment jsdom */
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { SessionInfo } from '../../opscenter/api';
import { MAX_CHOICES, PANE_FACE_KEY, activePaneFace, choosePaneFace, offeredPaneFace, onOwnerFlip, paneFaceChoice, resetPaneFaces, setPaneFace } from './pane-face.svelte';
import { registerSessionFace, resetSessionFaces, TERMINAL_FACE } from './registry.svelte';
import { drawable, offeredFaces } from './offer';

let featureOn = true;
vi.mock('../../opscenter/lib/widget-offer', () => ({ isWidgetOffered: () => featureOn }));

const row = (extra: Record<string, unknown> = {}): SessionInfo =>
  ({ session: { id: 'ses_a' }, session_row_id: 7, agent_family: 'claude', host_key: 'local', activity_status: 'idle', ...extra }) as unknown as SessionInfo;

beforeEach(() => {
  featureOn = true;
  localStorage.clear();
  resetPaneFaces();
  resetSessionFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: (() => {}) as never });
});

describe('the offer rule, shared with the phone', () => {
  test('a live local claude session is offered the chat; a shell, codex, a paired computer and a dead pane are not', () => {
    expect(offeredFaces(row()).map((f) => f.id)).toEqual(['chat']);
    expect(offeredFaces(row({ agent_family: 'shell' }))).toEqual([]);
    expect(offeredFaces(row({ agent_family: '', claude_session_uuid: null }))).toEqual([]);
    expect(offeredFaces(row({ agent_family: 'codex' }))).toEqual([]);
    expect(offeredFaces(row({ host_key: 'remote:peer-1' }))).toEqual([]);
    expect(drawable(row({ activity_status: 'dead' }))).toBe(false);
    expect(offeredFaces(null)).toEqual([]);
  });
  test('nothing is offered while the feature is off', () => {
    featureOn = false;
    expect(offeredPaneFace(row())).toBeNull();
  });
});

describe('the per-pane choice', () => {
  test('every pane starts on the terminal, and a new session row starts on it too', () => {
    expect(paneFaceChoice(7)).toBe(TERMINAL_FACE);
    expect(activePaneFace(row())).toBeNull();
    setPaneFace(7, 'chat');
    expect(paneFaceChoice(8)).toBe(TERMINAL_FACE);
  });
  test('the chat shows for the row it was chosen for, keyed by the row id and not by the ses_ id', () => {
    setPaneFace(7, 'chat');
    expect(activePaneFace(row())?.id).toBe('chat');
    expect(activePaneFace(row({ session: { id: 'ses_after_wake' } }))?.id).toBe('chat');
    expect(activePaneFace(row({ session_row_id: 8 }))).toBeNull();
    expect(activePaneFace(row({ session_row_id: null }))).toBeNull();
  });
  test('the choice is kept for a session that cannot draw it now and comes back when it can', () => {
    setPaneFace(7, 'chat');
    expect(activePaneFace(row({ agent_family: 'shell' }))).toBeNull();
    expect(paneFaceChoice(7)).toBe('chat');
    expect(activePaneFace(row())?.id).toBe('chat');
  });
  test('going back to the terminal stores nothing for the pane', () => {
    setPaneFace(7, 'chat');
    setPaneFace(7, TERMINAL_FACE);
    expect(JSON.parse(localStorage.getItem(PANE_FACE_KEY) ?? '[]')).toEqual([]);
  });
  test('the store is bounded: the oldest choices are forgotten first', () => {
    for (let id = 1; id <= MAX_CHOICES + 5; id += 1) setPaneFace(id, 'chat');
    expect(JSON.parse(localStorage.getItem(PANE_FACE_KEY) ?? '[]')).toHaveLength(MAX_CHOICES);
    expect(paneFaceChoice(1)).toBe(TERMINAL_FACE);
    expect(paneFaceChoice(MAX_CHOICES + 5)).toBe('chat');
  });
  test('it is this computer only: nothing is sent anywhere, and a refused or garbled store starts every pane on the terminal', () => {
    localStorage.setItem(PANE_FACE_KEY, '{not json');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    resetPaneFaces();
    expect(paneFaceChoice(7)).toBe(TERMINAL_FACE);
    warn.mockRestore();
  });
});

describe('the store keeps its order, and one window never revives what another cleared', () => {
  const stored = (): Array<[string, string]> => JSON.parse(localStorage.getItem(PANE_FACE_KEY) ?? '[]');
  test('a choice just made for a LOW row id is not the first thing dropped when the store is full (numeric keys sorted by number)', () => {
    for (let id = 1000; id < 1000 + MAX_CHOICES; id += 1) setPaneFace(id, 'chat');
    setPaneFace(5, 'chat');
    expect(paneFaceChoice(5)).toBe('chat');
    expect(paneFaceChoice(1000)).toBe(TERMINAL_FACE);
    expect(stored()).toHaveLength(MAX_CHOICES);
    expect(stored().at(-1)).toEqual(['5', 'chat']);
  });
  test('choosing a pane again makes it the newest, so the longest-ago choice is the one dropped', () => {
    for (let id = 1; id <= MAX_CHOICES; id += 1) setPaneFace(id, 'chat');
    setPaneFace(1, 'chat');
    setPaneFace(MAX_CHOICES + 1, 'chat');
    expect(paneFaceChoice(1)).toBe('chat');
    expect(paneFaceChoice(2)).toBe(TERMINAL_FACE);
  });
  test('a choice another window cleared is not revived by this window\'s next write', () => {
    setPaneFace(7, 'chat');
    localStorage.setItem(PANE_FACE_KEY, '[]');
    setPaneFace(9, 'chat');
    expect(stored()).toEqual([['9', 'chat']]);
    expect(paneFaceChoice(7)).toBe('chat');
  });
  test('EACH WINDOW KEEPS ITS OWN CHOICE: another window\'s change, told through the storage event, is never applied to this one live', () => {
    localStorage.setItem(PANE_FACE_KEY, JSON.stringify([['7', 'chat']]));
    window.dispatchEvent(new StorageEvent('storage', { key: PANE_FACE_KEY }));
    expect(paneFaceChoice(7)).toBe(TERMINAL_FACE);
    setPaneFace(9, 'chat');
    expect(stored()).toEqual([['7', 'chat'], ['9', 'chat']]);
    expect(paneFaceChoice(7)).toBe(TERMINAL_FACE);
  });
  test('storage is read at load: a window opened after a choice starts with it', async () => {
    localStorage.setItem(PANE_FACE_KEY, JSON.stringify([['7', 'chat']]));
    vi.resetModules();
    const fresh = await import('./pane-face.svelte');
    expect(fresh.paneFaceChoice(7)).toBe('chat');
  });
  test('the old object format is still read and is rewritten as ordered pairs on the next write', () => {
    localStorage.setItem(PANE_FACE_KEY, JSON.stringify({ '7': 'chat' }));
    setPaneFace(8, 'chat');
    expect(stored()).toEqual([['7', 'chat'], ['8', 'chat']]);
  });
  test('with storage unreadable this window\'s own copy stands in, and nothing throws', () => {
    setPaneFace(7, 'chat');
    localStorage.setItem(PANE_FACE_KEY, '{{{');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    setPaneFace(9, 'chat');
    expect(paneFaceChoice(7)).toBe('chat');
    expect(paneFaceChoice(9)).toBe('chat');
    warn.mockRestore();
  });
});

describe('the owner\'s flips are told apart from every other change', () => {
  test('choosePaneFace tells that pane\'s listeners first and waits for them; a plain state change tells nobody', async () => {
    const seen: string[] = [];
    const stop = onOwnerFlip(7, async (face) => { seen.push(`${face}:${paneFaceChoice(7)}`); });
    const other = onOwnerFlip(8, () => { seen.push('other'); });
    setPaneFace(7, 'chat');
    expect(seen).toEqual([]);
    await choosePaneFace(7, TERMINAL_FACE);
    expect(seen).toEqual(['terminal:chat']);
    stop();
    other();
    await choosePaneFace(7, 'chat');
    expect(seen).toEqual(['terminal:chat']);
  });
});

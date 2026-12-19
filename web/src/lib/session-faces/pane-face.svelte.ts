import type { SessionInfo } from '../../opscenter/api';
import { NAVIGATION_BEGIN_EVENT } from './focus-claim';
import { offeredFaces } from './offer';
import { TERMINAL_FACE, type SessionFace } from './registry.svelte';
import { muteHeldKeys } from './held-key';

export const PANE_FACE_KEY = 'carnivore.pane.session_face';

export const MAX_CHOICES = 200;

function readStored(): Array<[string, string]> | null {
  try {
    const parsed: unknown = JSON.parse(globalThis.localStorage?.getItem(PANE_FACE_KEY) ?? '[]');
    const pairs = Array.isArray(parsed) ? parsed : typeof parsed === 'object' && parsed !== null ? Object.entries(parsed) : null;
    if (pairs === null) return null;
    return pairs.filter((pair): pair is [string, string] => Array.isArray(pair) && typeof pair[0] === 'string' && typeof pair[1] === 'string');
  } catch (err) {
    console.warn('[pane face] stored choices unreadable, starting on the terminal', err);
    return null;
  }
}

const choices = $state<{ map: Record<string, string>; order: string[] }>({ map: {}, order: [] });

function heldPairs(): Array<[string, string]> {
  const pairs: Array<[string, string]> = [];
  for (const key of choices.order) {
    const face = choices.map[key];
    if (face !== undefined) pairs.push([key, face]);
  }
  return pairs;
}

function adopt(pairs: Array<[string, string]>): void {
  choices.order = pairs.map(([key]) => key);
  choices.map = Object.fromEntries(pairs);
}
adopt(readStored() ?? []);


export function paneFaceChoice(rowId: number | null | undefined): string {
  return rowId == null ? TERMINAL_FACE : (choices.map[String(rowId)] ?? TERMINAL_FACE);
}

export function setPaneFace(rowId: number, id: string): void {
  // cannot be read
  const key = String(rowId);
  const withChoice = (base: Array<[string, string]>): Array<[string, string]> => {
    const next = base.filter(([one]) => one !== key);
    if (id !== TERMINAL_FACE) next.push([key, id]);
    return next.slice(-MAX_CHOICES);
  };
  const next = withChoice(readStored() ?? heldPairs());
  adopt(withChoice(heldPairs()));
  try {
    globalThis.localStorage?.setItem(PANE_FACE_KEY, JSON.stringify(next.slice(-MAX_CHOICES)));
  } catch (err) {
    console.warn('[pane face] storage refused, the choice is not kept', err);
  }
}

export type OwnerFlipListener = (face: string) => void | Promise<void>;

const flipListeners = new Map<string, Set<OwnerFlipListener>>();

export function onOwnerFlip(rowId: number, listener: OwnerFlipListener): () => void {
  const key = String(rowId);
  const set = flipListeners.get(key) ?? new Set<OwnerFlipListener>();
  set.add(listener);
  flipListeners.set(key, set);
  return () => {
    set.delete(listener);
    if (set.size === 0 && flipListeners.get(key) === set) flipListeners.delete(key);
  };
}

export function announceKeyboardRequest(): void {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(NAVIGATION_BEGIN_EVENT, { detail: { gesture: true } }));
}

export async function choosePaneFace(rowId: number, id: string): Promise<void> {
  announceKeyboardRequest();
  muteHeldKeys();
  const heard = [...(flipListeners.get(String(rowId)) ?? [])].map((listener) => listener(id));
  setPaneFace(rowId, id);
  await Promise.all(heard);
}

export function arriveAtPane(row: SessionInfo | null): boolean {
  const rowId = row?.session_row_id;
  if (rowId == null || activePaneFace(row) === null) return false;
  const face = paneFaceChoice(rowId);
  for (const listener of [...(flipListeners.get(String(rowId)) ?? [])]) void listener(face);
  return true;
}

export const PAGE_ARRIVAL_EVENT = 'carnivore:page-terminal-arrival';

export function offeredPaneFace(row: SessionInfo | null): SessionFace | null {
  return offeredFaces(row).find((face) => face.paneComponent !== undefined) ?? null;
}

export function activePaneFace(row: SessionInfo | null): SessionFace | null {
  const id = paneFaceChoice(row?.session_row_id);
  return id === TERMINAL_FACE ? null : (offeredFaces(row).find((face) => face.id === id && face.paneComponent !== undefined) ?? null);
}

export function resetPaneFaces(): void {
  adopt([]);
  try {
    globalThis.localStorage?.removeItem(PANE_FACE_KEY);
  } catch (err) {
    console.warn('[pane face] storage refused on reset', err);
  }
}

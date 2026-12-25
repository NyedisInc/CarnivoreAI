import type { SessionInfo } from '../api';
import { shownRows } from '../api/confirmed-rows.svelte';
import { primarySessionId } from '../api/host';
import { rowFor } from '../cells/terminal-viewer/meta';
import { isWidgetOffered } from '../lib/widget-offer';
import { cplugEnablement } from '../../plugins/host/enablement.svelte';
import { sessionFaces, TERMINAL_FACE, type SessionFace } from '../../lib/session-faces/registry.svelte';
import { drawable, offeredFaces } from '../../lib/session-faces/offer';

export { offeredFaces };

export const FACE_KEY = 'carnivore.phone.session_face';

function readChoice(): string {
  try {
    return globalThis.localStorage?.getItem(FACE_KEY) || TERMINAL_FACE;
  } catch (err) {
    console.warn('[phone face] storage refused, starting on the terminal', err);
    return TERMINAL_FACE;
  }
}

export const phoneFace = $state<{ id: string }>({ id: readChoice() });

export function setPhoneFace(id: string): void {
  phoneFace.id = id;
  try {
    globalThis.localStorage?.setItem(FACE_KEY, id);
  } catch (err) {
    console.warn('[phone face] storage refused, the choice is not kept', err);
  }
}

export function activeFace(row: SessionInfo | null): SessionFace | null {
  if (phoneFace.id === TERMINAL_FACE) return null;
  return offeredFaces(row).find((face) => face.id === phoneFace.id) ?? null;
}

const PHONE_QUERY = '(max-width: 1023.98px)';

export function paneCoveredByFace(target?: string | null): boolean {
  if (!globalThis.matchMedia?.(PHONE_QUERY).matches) return false;
  const key = target === undefined ? primarySessionId() : target;
  const row = key ? rowForTarget(key) : null;
  return row ? willCover(row) : faceChosen();
}

function willCover(row: SessionInfo): boolean {
  const face = sessionFaces().find((f) => f.id === phoneFace.id);
  if (!face || phoneFace.id === TERMINAL_FACE || !drawable(row)) return false;
  return !cplugEnablement.read || isWidgetOffered(face.widgetId);
}

function rowForTarget(key: string): SessionInfo | null {
  return rowFor(shownRows(), key) ?? (shownRows() ?? []).find((row) => row.tmux_session === key) ?? null;
}

export function faceChosen(): boolean {
  return phoneFace.id !== TERMINAL_FACE && sessionFaces().some((face) => face.id === phoneFace.id);
}

export function registerFaceCover(): void {
  (globalThis as { TerminalSizeVote?: { setFaceCover?: (probe: (target?: string | null) => boolean) => void } }).TerminalSizeVote?.setFaceCover?.(paneCoveredByFace);
}

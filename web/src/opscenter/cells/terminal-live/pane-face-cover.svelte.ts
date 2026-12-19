import { tick, untrack } from 'svelte';
import type { SessionInfo } from '../../api';
import { activePaneFace, choosePaneFace, offeredPaneFace, onOwnerFlip } from '../../../lib/session-faces/pane-face.svelte';
import { TERMINAL_FACE, type SessionFace } from '../../../lib/session-faces/registry.svelte';
import { inputFocus } from '../../lib/input-focus.svelte';
import { coverCrown } from '../../lib/face-vote';

export interface PaneFaceCoverInput {
  row: () => SessionInfo | null;
  sessionId: () => string;
  slot: () => string;
  client: () => unknown;
  body: () => HTMLElement | null;
  drawn: () => boolean;
  tabActive: () => boolean;
  zoomCovered: () => boolean;
}

export interface PaneFaceCover {
  readonly covers: boolean;
  readonly visible: boolean;
  readonly mounted: boolean;
  readonly offered: SessionFace | null;
  readonly focusRequest: number;
  showTerminal(): Promise<void>;
  engage(): void;
}

interface RedrawableClient {
  term?: { rows: number; refresh(from: number, to: number): void; focus(): void };
  _faceText?: ((text: string) => boolean) | null;
}

interface ViewerFocus {
  setReading(client: unknown, on: boolean): void;
}

export function usePaneFaceCover(input: PaneFaceCoverInput): PaneFaceCover {
  const paneFace = $derived(activePaneFace(input.row()));
  const offered = $derived(offeredPaneFace(input.row()));
  const covers = $derived(paneFace !== null && input.drawn());
  const visible = $derived(covers && input.tabActive() && !input.zoomCovered());
  let shownOnce = $state({ id: '', on: false });
  let flips = $state({ id: '', n: 0 });
  $effect(() => {
    const id = input.sessionId();
    if (covers) shownOnce = { id, on: true };
    else if (untrack(() => shownOnce.id !== id) || offered === null) {
      shownOnce = { id, on: false };
      untrack(() => { if (flips.n !== 0) flips = { id, n: 0 }; });
    }
  });
  let leaving = false;
  $effect(() => () => { leaving = true; });
  let lastCovers = false;
  $effect(() => { lastCovers = covers; });
  $effect(() => {
    if (!covers) return;
    const slot = input.slot();
    inputFocus.block(slot);
    return () => inputFocus.unblock(slot);
  });
  $effect(() => {
    const body = input.body();
    if (!covers || !body) return;
    const active = document.activeElement;
    if (active instanceof HTMLElement && body.contains(active)) active.blur();
    body.setAttribute('inert', '');
    return () => body.removeAttribute('inert');
  });
  $effect(() => {
    const id = input.sessionId();
    if (!covers || !id) return;
    const cover = untrack(() => coverCrown(id, input.slot()));
    return () => (leaving ? cover.suspend() : untrack(input.sessionId) !== id ? cover.abandon() : cover.restore());
  });
  $effect(() => {
    const client = input.client();
    if (!client || !visible) return;
    const focus = (globalThis as { TerminalViewerFocus?: ViewerFocus }).TerminalViewerFocus;
    focus?.setReading(client, true);
    return () => focus?.setReading(client, false);
  });
  let wasCovered = false;
  $effect(() => {
    if (covers) { wasCovered = true; return; }
    if (!wasCovered) return;
    wasCovered = false;
    const client = untrack(input.client) as RedrawableClient | null;
    void tick().then(() => client?.term?.refresh(0, Math.max(0, client.term.rows - 1)));
  });
  async function ownerFlipped(face: string): Promise<void> {
    if (face !== TERMINAL_FACE) { const id = untrack(input.sessionId); flips = { id, n: (flips.id === id ? flips.n : 0) + 1 }; return; }
    if (!lastCovers) return;
    await tick();
    if (covers || !input.tabActive() || input.zoomCovered()) return;
    const client = untrack(input.client) as RedrawableClient | null;
    inputFocus.claim(untrack(input.slot));
    client?.term?.focus();
  }
  $effect(() => {
    const rowId = input.row()?.session_row_id;
    if (rowId == null) return;
    return onOwnerFlip(rowId, ownerFlipped);
  });
  $effect(() => {
    const client = input.client() as RedrawableClient | null;
    const insert = offered?.insertText;
    const id = input.sessionId();
    if (!covers || !client || !insert || !id) return;
    const sink = (text: string): boolean => { insert(id, text); return true; };
    client._faceText = sink;
    return () => { if (client._faceText === sink) client._faceText = null; };
  });

  return {
    get covers() { return covers; },
    get visible() { return visible; },
    get mounted() { return shownOnce.on && shownOnce.id === input.sessionId(); },
    get offered() { return offered; },
    get focusRequest() { return flips.id === input.sessionId() ? flips.n : 0; },
    showTerminal(): Promise<void> {
      const rowId = input.row()?.session_row_id;
      return rowId == null ? Promise.resolve() : choosePaneFace(rowId, TERMINAL_FACE);
    },
    engage(): void {
      if (!visible) return;
      inputFocus.select(untrack(input.slot));
      const client = untrack(input.client);
      if (client) (globalThis as { TerminalViewerFocus?: ViewerFocus }).TerminalViewerFocus?.setReading(client, true);
    },
  };
}

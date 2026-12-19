/* a session switch */
import { announceFailure } from '../../lib/sidebar-shell/interaction-globals';
import { t } from '../../lib/i18n/index.svelte';
import type { SessionFace } from '../../lib/session-faces/registry.svelte';

interface KeyCarrier {
  setFaceSender?: (sender: ((name: string) => void) | null) => void;
}

export const KEY_TIMEOUT_MS = 8000;

export const KEY_QUEUE_MAX = 24;

function timeoutAfter(ms: number): { promise: Promise<never>; cancel: () => void } {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const promise = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error(t('opscenter.phone.keys.timeout'))), ms);
  });
  return { promise, cancel: () => clearTimeout(timer) };
}

function sayKeyFailure(err: unknown): void {
  // a network failure
  const sentence = err instanceof Error && err.message ? err.message : String(err);
  announceFailure(sentence, { title: sentence, surface: t('opscenter.phone.keys.surface'), body: t('opscenter.phone.keys.not_sent') });
}

export function routeFaceKeys(face: SessionFace, sessionId: string): () => void {
  const carrier = (globalThis as { DPad?: KeyCarrier }).DPad;
  const press = face.pressKey;
  if (!carrier?.setFaceSender || !press) return () => {};
  let alive = true;
  let busy = false;
  let waiting: string[] = [];
  let inFlight: AbortController | null = null;
  const run = async (name: string): Promise<void> => {
    busy = true;
    const limit = timeoutAfter(KEY_TIMEOUT_MS);
    const abort = new AbortController();
    inFlight = abort;
    try {
      await Promise.race([press(sessionId, name, abort.signal), limit.promise]);
    } catch (err: unknown) {
      abort.abort();
      waiting = [];
      if (alive) sayKeyFailure(err);
    } finally {
      limit.cancel();
      inFlight = null;
      busy = false;
    }
    const next = waiting.shift();
    if (alive && next !== undefined) await run(next);
  };
  carrier.setFaceSender((name) => {
    if (!alive) return;
    if (busy) {
      if (waiting.length < KEY_QUEUE_MAX) waiting.push(name);
      return;
    }
    void run(name);
  });
  return () => {
    alive = false;
    waiting = [];
    inFlight?.abort();
    carrier.setFaceSender?.(null);
  };
}

interface TextCarrier {
  setFaceText?: (sink: ((text: string) => boolean) | null) => void;
}

export function routeFaceText(face: SessionFace, sessionId: string): () => void {
  const carrier = (globalThis as { TerminalSizeVote?: TextCarrier }).TerminalSizeVote;
  const insert = face.insertText;
  if (!carrier?.setFaceText || !insert) return () => {};
  carrier.setFaceText((text) => {
    insert(sessionId, text);
    return true;
  });
  return () => carrier.setFaceText?.(null);
}

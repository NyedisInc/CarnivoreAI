
export const MAX_DRAFTS = 20;

const drafts = new Map<number, string>();
const watchers = new Map<number, Set<(text: string) => void>>();
const clearWatchers = new Map<number, Set<() => void>>();

export function readDraft(id: number): string {
  return drafts.get(id) ?? '';
}

export function saveDraft(id: number, text: string): void {
  drafts.delete(id);
  if (text === '') return;
  drafts.set(id, text);
  while (drafts.size > MAX_DRAFTS) drafts.delete(drafts.keys().next().value as number);
}

export type RestoreResult = 'none' | 'restored' | 'merged';

export function restoreDraft(id: number, text: string): RestoreResult {
  if (text === '') return 'none';
  const newer = readDraft(id);
  if (newer.startsWith(text)) return 'none';
  saveDraft(id, newer === '' ? text : `${text}\n${newer}`);
  watchers.get(id)?.forEach((hear) => hear(text));
  return newer === '' ? 'restored' : 'merged';
}

const QUOTE_CHARS = 60;

export function refusedWords(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  return flat.length > QUOTE_CHARS ? `${flat.slice(0, QUOTE_CHARS)}...` : flat;
}

export function watchDraft(id: number, hear: (text: string) => void): () => void {
  const set = watchers.get(id) ?? new Set<(text: string) => void>();
  set.add(hear);
  watchers.set(id, set);
  return () => { set.delete(hear); if (set.size === 0) watchers.delete(id); };
}

export function forgetDraft(id: number): void {
  drafts.delete(id);
  clearWatchers.get(id)?.forEach((clear) => clear());
}

export function watchCleared(id: number, clear: () => void): () => void {
  const set = clearWatchers.get(id) ?? new Set<() => void>();
  set.add(clear);
  clearWatchers.set(id, set);
  return () => { set.delete(clear); if (set.size === 0) clearWatchers.delete(id); };
}

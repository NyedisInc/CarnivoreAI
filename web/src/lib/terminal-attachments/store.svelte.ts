
export interface StagedTerminalAttachment {
  id: string;
  sessionId: string;
  filename: string;
  thumbLabel: string;
  thumbUrl: string | null;
  fullBlob: Blob | null;
}

const bySession = $state<Record<string, StagedTerminalAttachment[]>>({});

const mountedTrays = new Map<string, number>();

export function registerTraySession(sessionId: string): () => void {
  const key = (sessionId ?? '').trim();
  if (!key) return () => {};
  mountedTrays.set(key, (mountedTrays.get(key) ?? 0) + 1);
  return () => {
    const next = (mountedTrays.get(key) ?? 0) - 1;
    if (next <= 0) mountedTrays.delete(key);
    else mountedTrays.set(key, next);
  };
}

export function hasTrayForSession(sessionId: string | null | undefined): boolean {
  const key = (sessionId ?? '').trim();
  return key.length > 0 && (mountedTrays.get(key) ?? 0) > 0;
}

export function addStagedAttachment(item: StagedTerminalAttachment): void {
  const key = (item.sessionId ?? '').trim();
  if (!key || !item.id) return;
  const list = bySession[key] ?? [];
  if (list.some((existing) => existing.id === item.id)) return;
  bySession[key] = [...list, item];
}

export function updateStagedAttachmentThumb(id: string, thumbUrl: string): void {
  if (!id || !thumbUrl) return;
  for (const key of Object.keys(bySession)) {
    const list = bySession[key];
    if (!list) continue;
    const idx = list.findIndex((item) => item.id === id);
    if (idx === -1) continue;
    const next = list.slice();
    next[idx] = { ...next[idx]!, thumbUrl };
    bySession[key] = next;
    return;
  }
}

export function dismissStagedAttachment(id: string): boolean {
  if (!id) return false;
  for (const key of Object.keys(bySession)) {
    const list = bySession[key];
    if (!list) continue;
    const next = list.filter((item) => item.id !== id);
    if (next.length === list.length) continue;
    if (next.length === 0) delete bySession[key];
    else bySession[key] = next;
    return true;
  }
  return false;
}

export function clearStagedAttachmentsForSession(sessionId: string | null | undefined): number {
  const key = (sessionId ?? '').trim();
  if (!key) return 0;
  const count = bySession[key]?.length ?? 0;
  if (count > 0) delete bySession[key];
  return count;
}

export function stagedAttachmentsForSession(sessionId: string | null | undefined): readonly StagedTerminalAttachment[] {
  const key = (sessionId ?? '').trim();
  if (!key) return [];
  return bySession[key] ?? [];
}

export function resetStagedAttachments(): void {
  for (const key of Object.keys(bySession)) delete bySession[key];
  mountedTrays.clear();
}

export const terminalAttachmentsBridge = {
  hasTrayForSession,
  add: addStagedAttachment,
  updateThumb: updateStagedAttachmentThumb,
  dismiss: dismissStagedAttachment,
  clearForSession: clearStagedAttachmentsForSession,
};

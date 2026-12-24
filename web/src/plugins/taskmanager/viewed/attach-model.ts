export interface AttachedCounts {
  boards: number;
  boards_new: number;
  files: number;
  files_new: number;
}

export interface AttachItem {
  id: number;
  list: string;
  attached?: AttachedCounts;
}

export type AttachKind = 'boards' | 'files';
export type AttachLook = 'lit' | 'quiet' | 'none';

export interface AttachState {
  total: number;
  fresh: number;
  look: AttachLook;
}

export function attachState(item: Pick<AttachItem, 'attached'>, kind: AttachKind): AttachState {
  const a = item.attached;
  const total = a?.[kind] ?? 0;
  const fresh = Math.min(total, a?.[kind === 'boards' ? 'boards_new' : 'files_new'] ?? 0);
  return { total, fresh, look: total === 0 ? 'none' : fresh > 0 ? 'lit' : 'quiet' };
}

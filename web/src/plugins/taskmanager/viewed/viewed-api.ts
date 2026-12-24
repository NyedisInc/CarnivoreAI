import { authFetch } from '../../sdk';

export interface AttachEntry {
  kind: 'board' | 'file';
  ref: string;
  name: string;
  message_id: number;
  at: number;
  author: string;
  viewed: boolean;
  viewed_at: number | null;
  slug?: string;
  revision?: string;
  file_id?: string;
  mime?: string;
  image?: boolean;
  artifact?: boolean;
}

export interface AttachmentsAnswer {
  item: number;
  attached: { boards: number; boards_new: number; files: number; files_new: number } | null;
  entries: AttachEntry[];
}

export function markViewed(kind: 'board' | 'file', ref: string): void {
  authFetch('/cplugs/huddle/viewed', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, ref }) }).catch(() => {
  });
}

export function fetchAttachments(itemId: number): Promise<AttachmentsAnswer> {
  return authFetch<AttachmentsAnswer>(`/cplugs/huddle/items/${itemId}/attachments`);
}

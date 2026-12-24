/* the Task Manager */

export type ViewedMarker = (kind: 'board' | 'file', ref: string) => void;

let marker: ViewedMarker | null = null;

export function registerViewedMarker(next: ViewedMarker): void {
  marker = next;
}

export function noteBoardViewed(slug: string, revision: string): void {
  marker?.('board', `${slug}@${revision}`);
}

export function noteFileViewed(fileId: string): void {
  marker?.('file', fileId);
}

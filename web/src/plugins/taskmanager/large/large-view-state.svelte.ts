
export const READER_TABS = ['discussion', 'progress', 'attach', 'proof', 'blockers', 'sessions', 'crosstalk', 'history', 'links'] as const;
export type ReaderTab = (typeof READER_TABS)[number];

export function isReaderTab(tab: string | undefined): tab is ReaderTab {
  return tab !== undefined && (READER_TABS as readonly string[]).includes(tab);
}

export const largeView: { list: string; id: number; tab: ReaderTab; message: number | null } = $state({ list: '', id: 0, tab: 'discussion', message: null });

export function selectTask(list: string, id: number, tab?: string, message?: number): void {
  largeView.list = list;
  largeView.id = id;
  largeView.message = message ?? null;
  largeView.tab = message !== undefined ? 'discussion' : isReaderTab(tab) ? tab : 'discussion';
}

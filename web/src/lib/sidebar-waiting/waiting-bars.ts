import type { AttentionRow } from '../attention-kinds/rows';

export const MAX_BARS = 3;

export type BarKind = 'approval' | 'question' | 'failure';

export interface WaitingBar {
  key: string;
  kind: BarKind;
  icon: string;
  title: string;
  row: AttentionRow;
}

export const BAR_ICONS: Readonly<Record<BarKind, string>> = { approval: 'check-circle', question: 'help', failure: 'alert-triangle' };

export const NEUTRAL_ICON = 'bell';

export function barKindOf(row: AttentionRow): BarKind {
  if (row.severity === 'error') return 'failure';
  if (row.source === 'alert' && row.severity === 'warn') return 'failure';
  if (row.question) return 'question';
  if (row.source === 'approval') return 'approval';
  return 'question';
}

export function waitingBars(rows: readonly AttentionRow[], max: number = MAX_BARS): { bars: WaitingBar[]; more: number } {
  const sorted = [...rows].sort((a, b) => (a.atMs ?? Infinity) - (b.atMs ?? Infinity));
  const bars = sorted.slice(0, max).map((row): WaitingBar => {
    const kind = barKindOf(row);
    return { key: row.key, kind, icon: kind === 'question' && !row.question ? NEUTRAL_ICON : BAR_ICONS[kind], title: (row.what || row.where || row.sender).trim(), row };
  });
  return { bars, more: Math.max(0, sorted.length - max) };
}

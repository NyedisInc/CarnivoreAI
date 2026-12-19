
const MAX_MARKS = 64;

const closed = new Set<string>();

export function markTabClosed(tab: string): void {
  closed.delete(tab);
  closed.add(tab);
  if (closed.size > MAX_MARKS) closed.delete(closed.values().next().value as string);
}

export function markTabOpen(tab: string): void {
  closed.delete(tab);
}

export function wasTabClosed(tab: string): boolean {
  return closed.has(tab);
}

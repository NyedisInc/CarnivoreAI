import { isNonSessionTab } from './widget-tabs';

export function ownTerminalTab(tabs: readonly string[], active: string, lastShown: string | null): string | null {
  if (tabs.includes(active) && !isNonSessionTab(active)) return active;
  if (lastShown !== null && tabs.includes(lastShown) && !isNonSessionTab(lastShown)) return lastShown;
  return tabs.find((tab) => !isNonSessionTab(tab)) ?? null;
}

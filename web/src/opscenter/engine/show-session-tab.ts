import { sessions } from '../api';
import { primarySessionId } from '../api/host';
import { inputFocus } from '../lib/input-focus.svelte';
import { terminalLayout } from './layout.svelte';
import { takenSlots } from './components-actions';
import { PRIMARY_SLOT } from './model';
import { slotForSession } from './slot-identity';
import { openTab, tabsFor } from './tab-groups.svelte';

export function tabOfSession(sessionId: string, primaryId: string | null = primarySessionId()): string {
  return sessionId === primaryId ? PRIMARY_SLOT : slotForSession(sessionId, sessions.data);
}

export function showSessionTab(sessionId: string, slot?: string, primaryId: string | null = primarySessionId()): string | null {
  const tab = tabOfSession(sessionId, primaryId);
  const holder = takenSlots(terminalLayout).find((one) => tabsFor(terminalLayout, one).includes(tab)) ?? slot;
  if (holder === undefined) return null;
  inputFocus.claim(tab);
  return openTab(terminalLayout, holder, tab);
}

import { claimSizeMaster, releaseSizeMaster, sizeMasterRole } from '../api/size-master.svelte';
import { coveredSessions } from '../api/covered-sessions.svelte';
import { PRIMARY_SLOT } from '../engine/model';
import { followTab, rejoinTab } from '../cells/terminal-group/tab-vote';
import { markTabOpen, wasTabClosed } from './closed-tabs';

async function logged(call: Promise<unknown>, what: string, sessionId: string): Promise<void> {
  try {
    await call;
  } catch (err) {
    console.warn(`[phone face] size crown ${what} failed`, { sessionId }, err);
  }
}

export interface PaneWithdrawal {
  follow(sessionId: string): void;
  restore(): void;
  abandon(): void;
  suspend(): void;
}

export type CrownCover = PaneWithdrawal;

interface Account {
  covers: number;
  owed: boolean;
  releasing: Promise<void>;
}

const debts = new Set<string>();

const MAX_DEBTS = 64;

const ledger = new Map<string, Account>();

function acquire(id: string): void {
  const account = ledger.get(id) ?? { covers: 0, owed: false, releasing: Promise.resolve() };
  account.covers += 1;
  ledger.set(id, account);
  coveredSessions.add(id);
  if (debts.delete(id) && !account.owed && sizeMasterRole(id) === 'none') account.owed = true;
  if (!account.owed && sizeMasterRole(id) === 'master') {
    account.owed = true;
    account.releasing = logged(releaseSizeMaster(id), 'release', id);
  }
}

function drop(id: string, restore: boolean, keepDebt = false): void {
  const account = ledger.get(id);
  if (!account) return;
  account.covers -= 1;
  if (account.covers > 0) return;
  const forget = (): void => {
    ledger.delete(id);
    coveredSessions.delete(id);
  };
  if (!restore) {
    if (keepDebt && account.owed) {
      debts.add(id);
      if (debts.size > MAX_DEBTS) debts.delete(debts.values().next().value as string);
    }
    forget();
    return;
  }
  // after the release
  void account.releasing.then(() => {
    if (account.covers > 0 || ledger.get(id) !== account) return undefined;
    forget();
    if (account.owed && sizeMasterRole(id) === 'none') return logged(claimSizeMaster(id), 'claim', id);
    return undefined;
  });
}

export function coverCrown(sessionId: string, tab = ''): CrownCover {
  let current = sessionId;
  if (tab) markTabOpen(tab);
  if (current) acquire(current);
  return {
    follow(id: string): void {
      if (id === current) return;
      if (current) drop(current, false);
      current = id;
      if (current) acquire(current);
    },
    restore(): void {
      if (current) drop(current, true);
      current = '';
    },
    abandon(): void {
      if (current) drop(current, false);
      current = '';
    },
    suspend(): void {
      if (current) drop(current, false, !(tab && wasTabClosed(tab)));
      current = '';
    },
  };
}

export function withdrawPagePane(page: unknown, sessionId: string): PaneWithdrawal {
  followTab(page, PRIMARY_SLOT, { active: false });
  const crownCover = coverCrown(sessionId);
  return {
    follow: crownCover.follow,
    restore(): void {
      rejoinTab(page);
      crownCover.restore();
    },
    abandon: crownCover.abandon,
    suspend: crownCover.suspend,
  };
}

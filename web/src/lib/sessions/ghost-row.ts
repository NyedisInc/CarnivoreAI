
export interface GhostFacts {
  agent_managed?: boolean | null;
  notifications_muted?: boolean | null;
  activity_status?: string | null;
  status?: string | null;
  startup_gate?: string | null;
  login_expired?: unknown;
}

const WAITING_STATUSES: ReadonlySet<string> = new Set(['question', 'notice']);

const AWAITING_GATE = 'awaiting_startup_prompt';

/* waiting on the owner */
export function waitingOnOwner(row: object): boolean {
  const facts = row as GhostFacts;
  const status = facts.activity_status ?? facts.status ?? null;
  return (status !== null && WAITING_STATUSES.has(status)) || facts.startup_gate === AWAITING_GATE
    || (typeof facts.login_expired === 'object' && facts.login_expired !== null);
}

/* waiting on the owner */
export function isFoldedGhost(row: object): boolean {
  const facts = row as GhostFacts;
  if (facts.agent_managed !== true) return false;
  return facts.notifications_muted === true || !waitingOnOwner(row);
}


export interface CardTask {
  deleted?: boolean;
  state: string;
}

export interface CardHold {
  inStore: boolean;
  wasOpen: boolean;
}

export const NO_HOLD: CardHold = { inStore: false, wasOpen: false };

export function holdAfter(prev: CardHold, now: CardTask | null): CardHold {
  if (!now) return prev;
  return { inStore: true, wasOpen: prev.wasOpen || (!now.deleted && now.state !== 'done') };
}

export function cardTaskEnded(now: CardTask | null, hold: CardHold, mode: string): boolean {
  if (!now) return hold.inStore;
  if (now.deleted) return true;
  return mode !== 'delete' && now.state === 'done' && hold.wasOpen;
}

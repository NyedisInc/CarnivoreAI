
export interface ChatOfferFacts {
  kind?: string;
  hostKey: string;
  agentFamily: string;
  asleep: boolean;
  archived: boolean;
  closed: boolean;
}

export function chatReadable(facts: ChatOfferFacts): boolean {
  if ((facts.kind ?? 'session') !== 'session' || facts.asleep || facts.archived || facts.closed) return false;
  const local = !facts.hostKey || facts.hostKey === 'local';
  return local && (facts.agentFamily === '' || facts.agentFamily === 'claude');
}

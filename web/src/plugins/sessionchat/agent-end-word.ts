
const AGENT_END_WORDS: ReadonlySet<string> = new Set(['completed', 'done', 'failed', 'killed', 'cancelled', 'canceled', 'error', 'timeout', 'stopped', 'abandoned']);

export function agentEndWordKey(status: string | null): string | null {
  return status !== null && AGENT_END_WORDS.has(status) ? `cplug.sessionchat.agent.word.${status}` : null;
}

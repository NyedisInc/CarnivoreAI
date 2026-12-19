import type { ChatApi } from './api';
import type { FirstWindow, OlderWindow, WindowSource } from './window-source';
import { isAgentLine } from './events';
import type { EventsPage } from './types';

const SAME_RANK = (): number => 0;

export function agentSource(api: ChatApi, key: () => string, thread: string, agentId: string): WindowSource<string> {
  return {
    rank: SAME_RANK,
    keep: isAgentLine(agentId),
    newest: async (signal): Promise<FirstWindow<string>> => {
      const page = await api.events(key(), { thread, fromEnd: true }, signal);
      return { page, cursor: page.next, older: page.older ?? null };
    },
    forward: (cursor, limit, signal): Promise<EventsPage> => api.events(key(), { after: cursor, limit }, signal),
    older: async (cursor, signal): Promise<OlderWindow<string>> => {
      const page = await api.events(key(), { thread, before: cursor }, signal);
      return { page, next: page.older ?? null };
    },
    verdict: (frame, offset) => {
      if (frame.reset?.includes(agentId)) return 'reload';
      return (frame.moved[agentId]?.[0] ?? 0) > offset ? 'forward' : 'none';
    },
  };
}

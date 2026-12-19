import { TURNS_FIRST_PAGE, TURNS_OLDER_PAGE, type ChatApi } from './api';
import type { ConvRank } from './events';
import type { OlderPlace } from './store-parts';
import type { ChatRow, EventsPage } from './types';
import type { FirstWindow, OlderWindow, WindowSource } from './window-source';

export interface MainFirst extends FirstWindow<OlderPlace> {
  rows: ChatRow[];
  rowsAt: number;
}

export interface MainSourceHost {
  key(): string;
  conv(): string | null;
  rank: ConvRank;
  beginRows(): number;
}

export function mainSource(api: ChatApi, host: MainSourceHost): WindowSource<OlderPlace, MainFirst> {
  return {
    rank: host.rank,
    newest: async (signal, state): Promise<MainFirst> => {
      const rowsAt = host.beginRows();
      const [page, rows] = await Promise.all([api.events(host.key(), { limit: TURNS_FIRST_PAGE }, signal), api.rows(host.key(), signal)]);
      const older = page.next_before === null ? null : { conv: page.conv, before: page.next_before };
      return { page, cursor: page.next ?? state.pos.cursor, older, rows, rowsAt };
    },
    forward: (cursor, limit, signal): Promise<EventsPage> => api.events(host.key(), { after: cursor, limit }, signal),
    older: async (place, signal): Promise<OlderWindow<OlderPlace>> => {
      const conv = place.conv === host.conv() ? undefined : place.conv;
      const page = await api.events(host.key(), { beforeTurn: place.before, limit: TURNS_OLDER_PAGE, conv }, signal);
      return { page, next: page.next_before === null ? null : { conv: place.conv, before: page.next_before } };
    },
    verdict: (frame, offset) => {
      if (frame.conv !== host.conv() || frame.reset?.includes('main')) return 'reload';
      return frame.moved['main'] && frame.moved['main'][0] > offset ? 'forward' : 'none';
    },
  };
}

import { authFetch } from '../../opscenter/api/auth.svelte';
import type { SessionStuck } from '../../opscenter/api/types';

export interface StuckApi {
    read(sessionId: string): Promise<SessionStuck>;
    mark(sessionId: string, itemId: string): Promise<SessionStuck>;
    undo(sessionId: string, itemId: string): Promise<SessionStuck>;
}

const expectedPath = (sessionId: string): string => `/sessions/${encodeURIComponent(sessionId)}/stuck/expected`;

export const stuckApi: StuckApi = {
    read: (sessionId) => authFetch<SessionStuck>(`/sessions/${encodeURIComponent(sessionId)}/stuck`),
    mark: (sessionId, itemId) =>
        authFetch<SessionStuck>(expectedPath(sessionId), { method: 'POST', body: JSON.stringify({ item_id: itemId }) }),
    undo: (sessionId, itemId) =>
        authFetch<SessionStuck>(`${expectedPath(sessionId)}/${encodeURIComponent(itemId)}`, { method: 'DELETE' }),
};

import { readKey, writeKey } from './storage';

export const RECENT_SESSIONS_KEY = 'carnivore.session.recentViewed';

export const RECENT_SESSIONS_CAP = 8;

export interface ViewedSession { sessionId: string; tmuxName: string }

interface RowLike { name?: string; session_id?: string | null; asleep?: boolean; status?: string }

export function readRecentSessions(): ViewedSession[] {
    try {
        const parsed = JSON.parse(readKey(RECENT_SESSIONS_KEY) || '[]') as unknown;
        if (!Array.isArray(parsed)) return [];
        return parsed
            .filter((v): v is ViewedSession => !!v && typeof v === 'object'
                && typeof (v as ViewedSession).sessionId === 'string' && typeof (v as ViewedSession).tmuxName === 'string'
                && !!((v as ViewedSession).sessionId || (v as ViewedSession).tmuxName))
            .slice(0, RECENT_SESSIONS_CAP);
    } catch {
        return [];
    }
}

export function noteViewedSession(sessionId: string, tmuxName: string): void {
    if (!sessionId && !tmuxName) return;
    const same = (v: ViewedSession): boolean => (sessionId ? v.sessionId === sessionId : v.tmuxName === tmuxName);
    try {
        const next = [{ sessionId, tmuxName }, ...readRecentSessions().filter((v) => !same(v))].slice(0, RECENT_SESSIONS_CAP);
        writeKey(RECENT_SESSIONS_KEY, JSON.stringify(next));
    } catch {
    }
}

export function previousLiveSession(leaving: string, rows: readonly RowLike[]): ViewedSession | null {
    for (const seen of readRecentSessions()) {
        const row = rows.find((r) => !r.asleep && r.status !== 'dead' && r.status !== 'closed'
            && (seen.sessionId ? r.session_id === seen.sessionId : r.name === seen.tmuxName));
        if (row && row.name && row.name !== leaving) {
            return { sessionId: row.session_id ?? seen.sessionId, tmuxName: row.name };
        }
    }
    return null;
}

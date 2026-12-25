import type {
    AttachableSession,
    ProjectAuthority,
    ProjectPresencePayload,
    ProjectRow,
    SessionListItem,
    SessionRecord,
} from './types';
import { legacyApi } from '../legacy-globals';

export interface SessionHost {
    getProjects(includeArchived: boolean): Promise<ProjectRow[]>;
    getProjectsPresence(): Promise<ProjectPresencePayload>;
    getProjectsAuthority(): Promise<ProjectAuthority>;
    listAttachableSessions(): Promise<AttachableSession[]>;
    listSessions?(): Promise<SessionListItem[]>;
    getCurrentSession(): Promise<SessionListItem | null>;
    listSessionRecords(): Promise<SessionRecord[]>;
}

interface LegacyApi {
    getProjects(includeArchived: boolean): Promise<ProjectRow[]>;
    getProjectsPresence(): Promise<ProjectPresencePayload>;
    getProjectsAuthority(): Promise<ProjectAuthority>;
    listAttachableSessions(options?: { afterList: true }): Promise<AttachableSession[]>;
    listSessions?(): Promise<SessionListItem[]>;
    getCurrentSession(): Promise<SessionListItem | null>;
    listSessionRecords(options?: { afterList: true }): Promise<SessionRecord[]>;
}

export function browserSessionHost(): SessionHost {
    const api = (): LegacyApi =>
        legacyApi<LegacyApi>();
    const host: SessionHost = {
        getProjects: (includeArchived) => api().getProjects(includeArchived),
        getProjectsPresence: () => api().getProjectsPresence(),
        getProjectsAuthority: () => api().getProjectsAuthority(),
        listAttachableSessions: () => api().listAttachableSessions({ afterList: true }),
        getCurrentSession: () => api().getCurrentSession(),
        listSessionRecords: () => api().listSessionRecords({ afterList: true }),
    };
    Object.defineProperty(host, 'listSessions', {
        enumerable: true,
        get() {
            const live = api();
            if (live && typeof live.listSessions === 'function') {
                return () => live.listSessions!();
            }
            return undefined;
        },
    });
    return host;
}

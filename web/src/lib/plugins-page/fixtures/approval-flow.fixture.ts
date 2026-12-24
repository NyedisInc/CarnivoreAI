import { INDEX_KIND_CPLUG } from '../../catalog/kind-display';

export class FakeApiError extends Error {
    payload: unknown;
    constructor(message: string, payload: unknown) {
        super(message);
        this.payload = payload;
    }
}

export const PERMS = ['notify', 'sessions.read', 'sessions.message', 'sessions.create'];
export const RISKS: Record<string, string> = { notify: 'low', 'sessions.read': 'medium', 'sessions.message': 'high', 'sessions.create': 'medium' };

export const server = {
    calls: [] as { path: string; method: string; body: unknown }[],
    items: [] as unknown[],
    afterApprove: [] as unknown[],
    approveAnswer: {} as Record<string, unknown>,
    putRefusal: null as unknown,
    rows: {} as Record<string, Record<string, unknown>>,
    sheetDigest: 'tree-digest',
    sheetExtra: {} as Record<string, unknown>,
    sideloads: [] as Record<string, unknown>[],
};

export function reset(): void {
    server.calls.length = 0;
    server.items = [];
    server.afterApprove = [];
    server.approveAnswer = loadedAnswer('handoffs');
    server.putRefusal = null;
    server.rows = {};
    server.sheetDigest = 'tree-digest';
    server.sheetExtra = {};
    server.sideloads = [];
}

export function loadedAnswer(id: string, kind: string = INDEX_KIND_CPLUG): Record<string, unknown> {
    const body = { id, item_id: `local/${id}`, kind, tier: 'local', unverified: true, needs_approval: false, warning: 'unreviewed code' };
    return { id: 'act_1', status: 'approved', result: { content: [{ type: 'text', text: JSON.stringify(body) }] } };
}

export function row(id: string, extra: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        id, name: id, version: '1.3.7', tier: 'local', runtime: 'sidecar', surfaces: {}, enabled: true, state: 'needs_approval',
        consent_required: true, unverified: true, permissions: { app: PERMS }, grants: { app: [] }, needs: PERMS, risks: RISKS,
        ...extra,
    };
}

export function sheetFor(id: string): Record<string, unknown> {
    const granted = new Set(((server.rows[id]?.grants as { app?: string[] } | undefined)?.app) ?? []);
    return {
        digest: `${server.sheetDigest}-${id}`, body_sha: 'b', grants_sha: 'g',
        permissions: PERMS.map((name) => ({ name, risk: RISKS[name], granted: granted.has(name) })),
        ...server.sheetExtra,
    };
}

export async function fakeFetch(path: string, init?: { method?: string; body?: string }): Promise<unknown> {
    const method = init?.method ?? 'GET';
    server.calls.push({ path, method, body: init?.body ? JSON.parse(init.body) : null });
    if (path.startsWith('/agent-actions/')) {
        server.items = server.afterApprove;
        return server.approveAnswer;
    }
    if (path === '/approvals') return { items: server.items };
    if (path === '/cplug-owner/sideload') return { enabled: true, expires_at: null, items: server.sideloads };
    const m = /^\/cplugs\/([^/]+)(\/sheet)?$/.exec(path);
    const id = m?.[1];
    if (id && server.rows[id]) {
        if (m[2]) return sheetFor(id);
        if (method === 'PUT') {
            const refusal = server.putRefusal;
            server.putRefusal = null;
            if (refusal) throw refusal;
            const sent: unknown = init?.body ? JSON.parse(init.body) : null;
            const on = server.rows[id]!.enabled === true || (sent !== null && typeof sent === 'object' && 'enabled' in sent && sent.enabled === true);
            server.rows[id] = { ...server.rows[id], enabled: on, state: on ? 'active' : 'disabled', needs: [], consent_owed: false, grants: { app: PERMS } };
            server.items = [];
            return server.rows[id];
        }
        return server.rows[id];
    }
    if (path.startsWith('/cplugs/')) throw new FakeApiError('404', { detail: 'cplug_unknown' });
    return {};
}

export function authModule(): Record<string, unknown> {
    return { auth: { state: 'signed-in' }, initAuth: async () => {}, ApiError: FakeApiError, authFetch: fakeFetch };
}

import { pushedRows } from '../../opscenter/api/poll.svelte';

interface Row {
    session_id?: string;
    session?: { id?: string };
    stuck?: Array<{ id?: string }> | null;
    stuck_expected?: number | null;
}

interface PushSource {
    onChange?(fn: (names: string[]) => void): () => void;
}

export function stuckSignature(sessionId: string): string {
    const row = (pushedRows<Row>('list') ?? []).find((r) => (r.session_id ?? r.session?.id) === sessionId);
    if (!row) return '';
    const ids = Array.isArray(row.stuck) ? row.stuck.map((item) => item.id ?? '').join(',') : '';
    return `${ids}|${row.stuck_expected ?? ''}`;
}

export function followStuck(sessionId: string, onChange: () => void): () => void {
    const source = (globalThis as { ListingPush?: PushSource }).ListingPush;
    if (!source || typeof source.onChange !== 'function') return () => {};
    let last = stuckSignature(sessionId);
    return source.onChange(() => {
        const next = stuckSignature(sessionId);
        if (next === last) return;
        last = next;
        onChange();
    });
}

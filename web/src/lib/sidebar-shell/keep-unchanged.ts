
function isPlain(v: unknown): v is Record<string, unknown> {
    if (typeof v !== 'object' || v === null) return false;
    const proto = Object.getPrototypeOf(v);
    return proto === Object.prototype || proto === null;
}

export function keepUnchanged<T>(prev: unknown, next: T): T {
    if (Object.is(prev, next)) return next;
    if (Array.isArray(prev) && Array.isArray(next)) {
        let same = prev.length === next.length;
        let out: unknown[] = next;
        for (let i = 0; i < next.length; i += 1) {
            const kept = keepUnchanged(prev[i], next[i]);
            if (kept !== prev[i]) same = false;
            if (kept !== next[i]) (out = out === next ? next.slice() : out)[i] = kept;
        }
        return (same ? prev : out) as T;
    }
    if (!isPlain(prev) || !isPlain(next)) return next;
    let same = true;
    let out: Record<string, unknown> = next;
    for (const key in prev) if (!(key in next)) same = false;
    for (const key in next) {
        const kept = keepUnchanged(prev[key], next[key]);
        if (!Object.is(kept, prev[key]) || !(key in prev)) same = false;
        if (!Object.is(kept, next[key])) (out = out === next ? { ...next } : out)[key] = kept;
    }
    return (same ? prev : out) as T;
}

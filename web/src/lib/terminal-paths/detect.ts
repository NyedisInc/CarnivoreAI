
export interface PathCandidate {
    text: string;
    start: number;
    end: number;
}

export const MAX_PER_ROW = 32;

const URL_SPAN = /[a-z][a-z0-9+.-]*:\/\/\S+/gi;

const TOKEN = /[\w.~/+@%-]+(?::\d+(?::\d+)?)?/g;

const BARE_NAME = /^[\w@+-][\w.@+-]*\.[A-Za-z][A-Za-z0-9]{0,9}(?::\d+(?::\d+)?)?$/;

const TRAILING = /\.+$/;

const HAS_EXT = /\.[A-Za-z][A-Za-z0-9]{0,9}(?::\d+(?::\d+)?)?$/;

const QUOTED_SPAN = /(["'`])([^"'`\r\n]+)\1/g;

const SPACED_ROOT = /(?:^|[\s([{:])((?:\/|~\/)[\w.~/+@%()-]+(?: [\w.~/+@%()-]+)+)/g;

const EXT_BOUNDARY = /\.[A-Za-z][A-Za-z0-9]{0,9}(?::\d+(?::\d+)?)?(?=\s|$)/g;

export function looksLikePath(token: string): boolean {
    const name = token.replace(/:\d+(?::\d+)?$/, '');
    if (name.length < 2 || !/[A-Za-z]/.test(name)) return false;
    if (name.startsWith('/') || name.startsWith('~/')) return name.length > 2;
    if (name.includes('/')) return !name.startsWith('//') && /[\w]/.test(name.replace(/[/.~]/g, ''));
    return BARE_NAME.test(token);
}

export function pickNonOverlapping(items: readonly PathCandidate[]): PathCandidate[] {
    const ordered = [...items].sort((a, b) => (b.end - b.start) - (a.end - a.start) || a.start - b.start);
    const kept: PathCandidate[] = [];
    for (const c of ordered) {
        if (kept.some((k) => c.start < k.end && k.start < c.end)) continue;
        kept.push(c);
    }
    return kept.sort((a, b) => a.start - b.start);
}

export function findPathCandidates(line: string): PathCandidate[] {
    const masked = line.replace(URL_SPAN, (url) => ' '.repeat(url.length));
    const out: PathCandidate[] = [];
    const seen = new Set<string>();
    const push = (text: string, start: number): void => {
        if (out.length >= MAX_PER_ROW) return;
        const cleaned = text.replace(TRAILING, '');
        if (!cleaned || !looksLikePath(cleaned)) return;
        const end = start + cleaned.length;
        const key = `${start}:${end}`;
        if (seen.has(key)) return;
        seen.add(key);
        out.push({ text: cleaned, start, end });
    };

    for (const m of masked.matchAll(QUOTED_SPAN)) {
        const inner = m[2] ?? '';
        if (!inner.includes(' ') || !inner.includes('/')) continue;
        const start = (m.index ?? 0) + 1;
        push(inner, start);
    }

    for (const m of masked.matchAll(SPACED_ROOT)) {
        const raw = m[1] ?? '';
        if (!raw) continue;
        const firstSpace = raw.indexOf(' ');
        if (firstSpace <= 0) continue;
        const firstToken = raw.slice(0, firstSpace);
        if (HAS_EXT.test(firstToken)) continue;
        const fullMatch = m[0] ?? '';
        const start = (m.index ?? 0) + (fullMatch.length - raw.length);
        let foundExt = false;
        for (const ext of raw.matchAll(EXT_BOUNDARY)) {
            const endOffset = (ext.index ?? 0) + ext[0].length;
            if (endOffset > firstSpace) {
                foundExt = true;
                push(raw.slice(0, endOffset), start);
            }
        }
        if (!foundExt || !raw.endsWith(out[out.length - 1]?.text ?? '')) {
            push(raw, start);
        }
    }

    for (const match of masked.matchAll(TOKEN)) {
        const start = match.index ?? 0;
        push(match[0], start);
    }

    return out.sort((a, b) => a.start - b.start || (b.end - b.start) - (a.end - a.start));
}

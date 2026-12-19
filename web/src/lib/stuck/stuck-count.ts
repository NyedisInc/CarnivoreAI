
export function stuckCount(row: { stuck?: unknown; stuck_expected?: unknown } | null | undefined): number {
    const shown = Array.isArray(row?.stuck) ? row.stuck.length : 0;
    const marked = typeof row?.stuck_expected === 'number' && Number.isInteger(row.stuck_expected) && row.stuck_expected > 0 ? row.stuck_expected : 0;
    return shown + marked;
}

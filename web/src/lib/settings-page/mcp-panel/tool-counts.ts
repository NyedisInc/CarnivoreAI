import type { ToolGroup, ToolSwitches, ToolTotals } from './api';

const offered = (tool: ToolGroup['tools'][number]): boolean => tool.enabled && !tool.family_hidden;

export function groupCount(group: ToolGroup): { on: number; total: number } {
    return { on: group.on ?? group.tools.filter((tool) => tool.enabled).length, total: group.total ?? group.tools.length };
}

export function headline(held: ToolSwitches): ToolTotals {
    if (held.totals) return held.totals;
    const rows = held.groups.flatMap((group) => group.tools);
    return {
        registered: rows.length,
        on: rows.filter((tool) => tool.enabled).length,
        tokens: rows.filter(offered).reduce((sum, tool) => sum + (tool.tokens ?? 0), 0),
        tokens_approximate: true,
    };
}

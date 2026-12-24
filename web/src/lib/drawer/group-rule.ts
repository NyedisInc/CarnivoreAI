import { isListedSession, type BucketRow } from './bucketing';
import { hostOffline } from '../led';

export const STATUS_RULE_FLAGS = ['active', 'waiting', 'error', 'unread', 'idle', 'running', 'sleeping'] as const;

export const ATTR_RULE_FLAGS = ['coffee', 'sharing', 'pinned', 'remote', 'swarm'] as const;

export const RULE_FLAGS = [...STATUS_RULE_FLAGS, ...ATTR_RULE_FLAGS] as const;
export type RuleFlag = (typeof RULE_FLAGS)[number];

export interface GroupRule {
    flags: RuleFlag[];
    prefix: string;
    suffix: string;
}

export interface RuleContext {
    keptAwake(name: string): boolean;
    isPinned(name: string): boolean;
    isSwarm(row: Record<string, unknown>): boolean;
}

export const EMPTY_CONTEXT: RuleContext = { keptAwake: () => false, isPinned: () => false, isSwarm: () => false };

export function ruleOf(raw: unknown): GroupRule | null {
    if (!raw || typeof raw !== 'object') return null;
    const r = raw as { flags?: unknown; prefix?: unknown; suffix?: unknown };
    const flags = RULE_FLAGS.filter((f) => Array.isArray(r.flags) && (r.flags as unknown[]).includes(f));
    const prefix = typeof r.prefix === 'string' ? r.prefix : '';
    const suffix = typeof r.suffix === 'string' ? r.suffix : '';
    return flags.length || prefix || suffix ? { flags, prefix, suffix } : null;
}

function hasSignal(v: unknown): boolean {
    return v != null && typeof v === 'object';
}

function hasErrorState(row: Record<string, unknown>): boolean {
    if (row.asleep === true || row.closed === true || row.status === 'asleep') return false;
    return (
        row.status === 'dead'
        || row.status === 'stopped'
        || hasSignal(row.usage_limit)
        || hasSignal(row.login_expired)
        || hostOffline(row) !== null
        || (Array.isArray(row.stuck) && row.stuck.length > 0)
    );
}

function has(flag: RuleFlag, row: Record<string, unknown>, ctx: RuleContext): boolean {
    const name = String(row.name ?? '');
    const asleep = row.asleep === true || row.status === 'asleep';
    const closed = row.closed === true;
    const dead = row.status === 'dead' || row.status === 'stopped';
    switch (flag) {
        case 'active':
            return !asleep && !closed && (row.status === 'working' || row.status === 'working_subagent' || row.status === 'running');
        case 'waiting':
            return !asleep && !closed && !dead && (
                row.status === 'question'
                || row.status === 'notice'
                || row.startup_gate === 'awaiting_startup_prompt'
            );
        case 'error':
            return hasErrorState(row);
        case 'unread':
            return row.unread === true;
        case 'idle':
            return !asleep && !closed && !dead && !hasErrorState(row)
                && (row.status === 'idle' || row.status === 'finished_unread')
                && row.startup_gate !== 'awaiting_startup_prompt';
        case 'running':
            return row.asleep !== true && row.closed !== true && row.status !== 'dead';
        case 'sleeping':
            return row.asleep === true;
        case 'coffee':
            return ctx.keptAwake(name);
        case 'sharing':
            return row.spectator_expires_at != null && row.spectator_expires_at !== '';
        case 'pinned':
            return ctx.isPinned(name) || row.is_pinned === true;
        case 'remote':
            return typeof row.host_key === 'string' && row.host_key !== '' && row.host_key !== 'local';
        case 'swarm':
            return ctx.isSwarm(row);
    }
}

export function matches(rule: GroupRule, row: Record<string, unknown>, ctx: RuleContext = EMPTY_CONTEXT): boolean {
    if (!isListedSession(row as BucketRow)) return false;
    const shown = String(row.label || row.name || '').toLowerCase();
    if (rule.prefix && !shown.startsWith(rule.prefix.toLowerCase())) return false;
    if (rule.suffix && !shown.endsWith(rule.suffix.toLowerCase())) return false;
    return rule.flags.every((f) => has(f, row, ctx));
}

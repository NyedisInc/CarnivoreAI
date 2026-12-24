import { beforeEach, describe, expect, it } from 'vitest';
import * as M from './group-membership';
import { EMPTY_CONTEXT, ruleOf } from './group-rule';

const row = (name: string, extra: Record<string, unknown> = {}) => ({ name, session_uuid: `u-${name}`, kind: 'agent', ...extra });

beforeEach(() => {
    M.clear();
    M.setRuleContext(EMPTY_CONTEXT);
});

describe('group rule membership', () => {
    it('needs EVERY lit criterion, and a prefix or suffix narrows by the shown name', () => {
        const rule = ruleOf({ flags: ['sleeping', 'sharing'], prefix: 'API', suffix: '-x' });
        M.rebuild([{ group_uuid: 'g1', rule }]);
        M.setIdentities([
            row('api-a-x', { asleep: true, spectator_expires_at: '2030-01-01' }),
            row('api-b-x', { asleep: true }),
            row('api-c', { asleep: true, spectator_expires_at: '2030-01-01' }),
            row('web-d-x', { asleep: true, spectator_expires_at: '2030-01-01' }),
        ]);
        expect(['api-a-x', 'api-b-x', 'api-c', 'web-d-x'].map(M.groupOf)).toEqual(['g1', null, null, null]);
        expect(M.countMatching(rule!)).toBe(1);
    });

    it('reads coffee from the live context and running as awake', () => {
        M.rebuild([{ group_uuid: 'g1', rule: ruleOf({ flags: ['running', 'coffee'] }) }]);
        M.setRuleContext({ ...EMPTY_CONTEXT, keptAwake: (n) => n === 'a' });
        M.setIdentities([row('a'), row('b'), row('c', { asleep: true })]);
        expect([M.groupOf('a'), M.groupOf('b'), M.groupOf('c')]).toEqual(['g1', null, null]);
    });

    it('keeps a hand-picked member in its own group even when another rule matches it', () => {
        M.rebuild([
            { group_uuid: 'g1', rule: ruleOf({ flags: ['running'] }) },
            { group_uuid: 'g2', member_session_uuids: ['u-a'], members: ['a'] },
        ]);
        M.setIdentities([row('a'), row('b')]);
        expect([M.groupOf('a'), M.groupOf('b')]).toEqual(['g2', 'g1']);
    });

    it('a group with no rule changes nothing and an empty rule is no rule', () => {
        expect(ruleOf({ flags: [], prefix: '', suffix: '' })).toBeNull();
        M.rebuild([{ group_uuid: 'g1', members: ['a'], member_session_uuids: ['u-a'] }]);
        M.setIdentities([row('a'), row('b')]);
        expect([M.groupOf('a'), M.groupOf('b')]).toEqual(['g1', null]);
    });

    it('matches status filters: active, waiting (question/notice/startup), error (dead/limit/login/offline/stuck), and idle', () => {
        const rows = [
            row('work', { status: 'working' }),
            row('sub', { status: 'working_subagent' }),
            row('q', { status: 'question' }),
            row('boot', { status: 'unknown', startup_gate: 'awaiting_startup_prompt' }),
            row('note', { status: 'notice' }),
            row('dead', { status: 'dead' }),
            row('lim', { status: 'idle', usage_limit: { resets_at: '2030-01-01T00:00:00Z' } }),
            row('auth', { status: 'idle', login_expired: { message: 'run /login' } }),
            row('off', { status: 'idle', host_key: 'peer-1', host_state: 'disconnected' }),
            row('stk', { status: 'working_subagent', stuck: [{ kind: 'sleep_loop', detail: 'loop' }] }),
            row('rest', { status: 'idle' }),
            row('slp', { status: 'asleep', asleep: true }),
        ];
        M.setIdentities(rows);

        const matchNames = (flags: string[]) => {
            const r = ruleOf({ flags })!;
            M.rebuild([{ group_uuid: 'g1', rule: r }]);
            return rows.map((x) => x.name).filter((n) => M.groupOf(n) === 'g1');
        };

        expect(matchNames(['active'])).toEqual(['work', 'sub', 'stk']);
        expect(matchNames(['waiting'])).toEqual(['q', 'boot', 'note']);
        expect(matchNames(['error'])).toEqual(['dead', 'lim', 'auth', 'off', 'stk']);
        expect(matchNames(['idle'])).toEqual(['rest']);
        expect(matchNames(['active', 'error'])).toEqual(['stk']);
    });
});

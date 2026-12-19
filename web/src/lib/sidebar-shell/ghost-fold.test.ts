import { describe, expect, it } from 'vitest';
import { cometKind } from '../comet/comet';
import { faceFacts } from '../sessions/agent-marks';
import { rowCounts } from '../drawer/agent-counts';
import { isGhostFoldOpen, resetGhostFoldBands, toggleGhostFoldBand } from '../drawer/ghost-fold.svelte';

describe('Ghost Agents radio silence and fold state (#3578)', () => {
    it('suppresses comets for agent-managed Ghost Agents in every attention state', () => {
        expect(cometKind({ status: 'finished_unread', unread: true, startupGate: null, agentManaged: false })).toBe('unread');
        expect(cometKind({ status: 'finished_unread', unread: true, startupGate: null, agentManaged: true })).toBeNull();
        expect(cometKind({ status: 'waiting_permission', unread: false, startupGate: null, agentManaged: true })).toBeNull();
        expect(cometKind({ status: 'notice', unread: false, startupGate: null, agentManaged: true })).toBeNull();
    });

    it('clears unread and downgrades finished_unread to idle in faceFacts for Ghost Agents', () => {
        const ghost = faceFacts({
            agent_family: 'claude',
            activity_status: 'finished_unread',
            unread: true,
            agent_managed: true,
        });
        expect(ghost.agentManaged).toBe(true);
        expect(ghost.unread).toBe(false);
        expect(ghost.status).toBe('idle');

        const human = faceFacts({
            agent_family: 'claude',
            activity_status: 'finished_unread',
            unread: true,
            agent_managed: false,
        });
        expect(human.agentManaged).toBe(false);
        expect(human.unread).toBe(true);
        expect(human.status).toBe('finished_unread');
    });

    it('excludes Ghost Agents from drawer stats bar counts', () => {
        expect(rowCounts({ name: 'human_1', status: 'idle', unread: true, agent_managed: false })).toEqual({
            active: true,
            working: false,
            unread: true,
        });
        expect(rowCounts({ name: 'ghost_1', status: 'working', unread: true, agent_managed: true })).toBeNull();
    });

    it('defaults Ghost Agents subfolder to collapsed per band and toggles independently', () => {
        resetGhostFoldBands();
        expect(isGhostFoldOpen('p:1')).toBe(false);
        expect(toggleGhostFoldBand('p:1')).toBe(true);
        expect(isGhostFoldOpen('p:1')).toBe(true);
        expect(isGhostFoldOpen('p:2')).toBe(false);
        expect(toggleGhostFoldBand('p:1')).toBe(false);
        expect(isGhostFoldOpen('p:1')).toBe(false);
    });
});

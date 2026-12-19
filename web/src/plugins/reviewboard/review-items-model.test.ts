import { describe, expect, test } from 'vitest';
import type { BoardListRow } from './board-model';
import {
  boardMatchesAgent,
  filterBoardsForMode,
  filterDropsForMode,
  formatBytes,
  isAgentReviewToast,
  mergeReviewToasts,
  pendingCountForAgent,
  safeExternalUrl,
  type ReviewAgentContext,
  type ReviewToastWire,
} from './review-items-model';

const board = (over: Partial<BoardListRow>): BoardListRow => ({
  slug: '20261218-demo',
  status: 'ok',
  title: 'Demo board',
  revisions: 1,
  rounds: 0,
  state: 'your_turn',
  last_activity: '2026-12-18T10:00:00Z',
  project: '10',
  live_session: null,
  ...over,
});

const toast = (over: Partial<ReviewToastWire>): ReviewToastWire => ({
  id: 't-1',
  session_id: 'ses_a',
  notify_type: 'agent.review',
  kind: 'Notification',
  title: 'for your review',
  body: 'check this mockup',
  session_label: 'Alpha',
  session_name: 'carnivore_alpha',
  created_at: '2026-12-18T10:05:00Z',
  acknowledged: false,
  ...over,
});

const agentA: ReviewAgentContext = { sessionId: 'ses_a', projectKey: '10', label: 'Alpha' };
const agentB: ReviewAgentContext = { sessionId: 'ses_b', projectKey: '20', label: 'Beta' };

describe('review-items-model', () => {
  test('filters strictly to agent.review toasts and dedupes unacked + history', () => {
    expect(isAgentReviewToast(toast({}))).toBe(true);
    expect(isAgentReviewToast(toast({ notify_type: 'agent.message' }))).toBe(false);
    expect(isAgentReviewToast(toast({ notify_type: null }))).toBe(false);

    const merged = mergeReviewToasts(
      [toast({ id: 't-2', acknowledged: false, created_at: '2026-12-18T11:00:00Z' })],
      [
        toast({ id: 't-1', acknowledged: true, created_at: '2026-12-18T09:00:00Z' }),
        toast({ id: 't-2', acknowledged: true, created_at: '2026-12-18T11:00:00Z' }),
        toast({ id: 't-noise', notify_type: 'session.permission' }),
      ],
    );
    expect(merged.map((d) => [d.id, d.acknowledged])).toEqual([
      ['t-2', false],
      ['t-1', true],
    ]);
  });

  test('matches boards by live_session or project key and sorts active boards by priority', () => {
    const bLive = board({ slug: 'live-b', state: 'live', project: '99', live_session: 'ses_a' });
    const bTurn = board({ slug: 'turn-a', state: 'your_turn', project: '10' });
    const bOther = board({ slug: 'other-b', state: 'your_turn', project: '20' });
    const bClosed = board({ slug: 'closed-a', state: 'closed', project: '10' });

    expect(boardMatchesAgent(bLive, agentA)).toBe(true);
    expect(boardMatchesAgent(bLive, agentB)).toBe(false);
    expect(boardMatchesAgent(bTurn, agentA)).toBe(true);
    expect(boardMatchesAgent(bOther, agentA)).toBe(false);

    const forA = filterBoardsForMode([bLive, bTurn, bOther, bClosed], 'agent', agentA);
    expect(forA.active.map((b) => b.slug)).toEqual(['turn-a', 'live-b']);
    expect(forA.closed.map((b) => b.slug)).toEqual(['closed-a']);

    const forAll = filterBoardsForMode([bLive, bTurn, bOther, bClosed], 'all', agentA);
    expect(forAll.active.map((b) => b.slug)).toEqual(['other-b', 'turn-a', 'live-b']);
    expect(forAll.closed.map((b) => b.slug)).toEqual(['closed-a']);
  });

  test('filters drops by mode and computes pending count for one agent', () => {
    const drops = mergeReviewToasts(
      [
        toast({ id: 'd-a1', session_id: 'ses_a', acknowledged: false }),
        toast({ id: 'd-b1', session_id: 'ses_b', acknowledged: false }),
      ],
      [toast({ id: 'd-a2', session_id: 'ses_a', acknowledged: true })],
    );
    const splitA = filterDropsForMode(drops, 'agent', agentA);
    expect(splitA.pending.map((d) => d.id)).toEqual(['d-a1']);
    expect(splitA.reviewed.map((d) => d.id)).toEqual(['d-a2']);

    const splitAll = filterDropsForMode(drops, 'all', agentA);
    expect(splitAll.pending.map((d) => d.id)).toEqual(['d-b1', 'd-a1']);

    const boards = [
      board({ slug: 'open-a', state: 'your_turn', project: '10' }),
      board({ slug: 'closed-a', state: 'closed', project: '10' }),
      board({ slug: 'open-b', state: 'your_turn', project: '20' }),
    ];
    expect(pendingCountForAgent(boards, drops, agentA)).toBe(2);
    expect(pendingCountForAgent(boards, drops, agentB)).toBe(2);
    expect(pendingCountForAgent(boards, drops, null)).toBe(0);
  });

  test('validates external URLs safely and formats byte counts', () => {
    expect(safeExternalUrl('https://example.com/demo')).toBe('https://example.com/demo');
    expect(safeExternalUrl('http://localhost:5001/a')).toBe('http://localhost:5001/a');
    expect(safeExternalUrl('javascript:alert(1)')).toBeNull();
    expect(safeExternalUrl('data:text/html,<script>x</script>')).toBeNull();
    expect(safeExternalUrl('')).toBeNull();
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2 KB');
    expect(formatBytes(2.5 * 1024 * 1024)).toBe('2.5 MB');
  });
});

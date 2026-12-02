import { describe, expect, it } from 'vitest';
import { NO_PROJECT, boardMatches, groupBoards, openBoardSlugs, projectLabel } from './board-groups';
import type { BoardListRow } from './board-model';

function row(slug: string, project: string | null, state: string | null, last: string | null, title: string | null = slug): BoardListRow {
  return { slug, status: 'ok', title, revisions: 1, rounds: 0, state, last_activity: last, project };
}

describe('groupBoards', () => {
  it('does not pull a project into the waiting tier for a board with an unreadable (null) state', () => {
    const groups = groupBoards([
      row('unreadable', '1', null, '2026-11-27T12:00:00Z'),
      row('waiting', '2', 'your_turn', '2026-11-01T12:00:00Z'),
    ]);
    expect(groups.map((g) => g.key)).toEqual(['2', '1']);
    expect(groups[1]!.open.map((r) => r.slug)).toEqual(['unreadable']);
  });

  it('puts projects with a board that is not closed first, then the rest', () => {
    const groups = groupBoards([
      row('a-closed', '1', 'closed', '2026-11-27T12:00:00Z'),
      row('b-live', '2', 'your_turn', '2026-11-01T12:00:00Z'),
      row('c-closed', '3', 'closed', '2026-11-26T12:00:00Z'),
    ]);
    expect(groups.map((g) => g.key)).toEqual(['2', '1', '3']);
  });

  it('orders boards newest first by last activity, undated last', () => {
    const [group] = groupBoards([
      row('old', '1', 'your_turn', '2026-11-01T00:00:00Z'),
      row('none', '1', 'empty', null),
      row('new', '1', 'with_claude', '2026-11-20T00:00:00Z'),
    ]);
    expect(group!.open.map((b) => b.slug)).toEqual(['new', 'old', 'none']);
  });

  it('orders the waiting projects by their newest activity', () => {
    const groups = groupBoards([row('x', '1', 'your_turn', '2026-11-01T00:00:00Z'), row('y', '2', 'your_turn', '2026-11-09T00:00:00Z')]);
    expect(groups.map((g) => g.key)).toEqual(['2', '1']);
  });

  it('moves closed boards into the closed bucket of their own project, newest first', () => {
    const [group] = groupBoards([
      row('done-old', '1', 'closed', '2026-10-01T00:00:00Z'),
      row('live', '1', 'live', '2026-11-01T00:00:00Z'),
      row('done-new', '1', 'closed', '2026-10-09T00:00:00Z'),
    ]);
    expect(group!.open.map((b) => b.slug)).toEqual(['live']);
    expect(group!.closed.map((b) => b.slug)).toEqual(['done-new', 'done-old']);
  });

  it('keeps an unknown project key as its own group and a null project under NO_PROJECT, last of its tier', () => {
    const groups = groupBoards([row('p', null, 'your_turn', '2026-11-27T00:00:00Z'), row('q', 'zzz', 'your_turn', '2026-11-01T00:00:00Z')]);
    expect(groups.map((g) => g.key)).toEqual(['zzz', NO_PROJECT]);
  });

  it('answers no groups for no boards', () => {
    expect(groupBoards([])).toEqual([]);
  });
});

describe('projectLabel', () => {
  it('names a project from the lookup, else by its key, else by the empty-key fallback', () => {
    const lookup = (key: string): string | null => (key === '18' ? 'carnivore' : null);
    expect(projectLabel('18', lookup, 'no project')).toBe('carnivore');
    expect(projectLabel('777', lookup, 'no project')).toBe('777');
    expect(projectLabel(NO_PROJECT, lookup, 'no project')).toBe('no project');
  });
});

describe('openBoardSlugs', () => {
  it('reads the boards that have a page row open from the pages keys', () => {
    const keys = [
      'app:/static/popout.html?tab=reviewboard&board=20261127-review-boards-sidebar',
      'app:/static/popout.html?tab=reviewboard&board=20261013-bottom-bar&rev=r2',
      'app:/static/popout.html?tab=flow&item=4',
      'https://example.com/?board=nope',
    ];
    expect([...openBoardSlugs(keys)].sort()).toEqual(['20261013-bottom-bar', '20261127-review-boards-sidebar']);
  });
});

describe('boardMatches', () => {
  it('matches title or slug, ignoring case, and everything for an empty query', () => {
    const b = row('20261127-sidebar', '1', 'your_turn', null, 'Review Boards');
    expect(boardMatches(b, 'boards')).toBe(true);
    expect(boardMatches(b, 'SIDEBAR')).toBe(true);
    expect(boardMatches(b, 'zzz')).toBe(false);
    expect(boardMatches(b, '  ')).toBe(true);
  });
});

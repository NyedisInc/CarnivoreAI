import { describe, expect, test, vi } from 'vitest';

const h = vi.hoisted(() => ({ peek: vi.fn(async (): Promise<string | null> => null) }));
vi.mock('../sdk/task-manager-peek', () => ({ peekTaskManagerItem: h.peek, registerTaskManagerPeek: vi.fn(), taskManagerPeekOn: () => true }));

import { taskRowMenu } from './task-manager-row-menu';

const item = { id: 9, list: '7', text: 'x', state: 'open', group: null } as unknown as Parameters<typeof taskRowMenu>[0];

describe('taskRowMenu larger view', () => {
  test('is the first node, labelled in the catalog words, and runs the pop-over on this task', () => {
    const first = taskRowMenu(item).nodes[0]!;
    expect(first.id).toBe('larger-view');
    expect(first.label).toBe('open in a larger view');
    (first as { run: () => void }).run();
    expect(h.peek).toHaveBeenCalledWith('7', 9);
  });

  test('the row keeps every action it had', () => {
    const ids = taskRowMenu(item).nodes.map((node) => node.id);
    expect(ids).toEqual(expect.arrayContaining(['back-burner', 'schedule', 'fork', 'title']));
  });
});

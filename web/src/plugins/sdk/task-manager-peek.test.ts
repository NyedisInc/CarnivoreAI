import { describe, expect, test, vi } from 'vitest';

describe('peekTaskManagerItem', () => {
  test('with the Task Manager off it says there is none and reports no pop-over', async () => {
    vi.resetModules();
    const peek = await import('./task-manager-peek');
    const { t } = await import('../../lib/i18n/index.svelte');
    expect(peek.taskManagerPeekOn()).toBe(false);
    expect(peek.taskManagerListHolds(3)).toBe(false);
    expect(await peek.peekTaskManagerItem('12', 3)).toBe(t('opscenter.cell.task_list.no_tm'));
  });

  test('once the plugin registers, the call goes to it with the list and the id and its answer comes back', async () => {
    vi.resetModules();
    const peek = await import('./task-manager-peek');
    const seen: Array<[string, number]> = [];
    peek.registerTaskManagerPeek({
      peek: async (list, id) => { seen.push([list, id]); return null; }, holds: (id) => id === 3, viewHides: () => false, viewFilterOn: () => false, clearViewFilter: () => {},
    });
    expect(peek.taskManagerPeekOn()).toBe(true);
    expect(await peek.peekTaskManagerItem('12', 3)).toBeNull();
    expect(seen).toEqual([['12', 3]]);
    expect(peek.taskManagerListHolds(3)).toBe(true);
    expect(peek.taskManagerListHolds(4)).toBe(false);
  });

  test('a plugin turned off without a reload answers as if it were not registered (RED before: the stale provider kept opening the pop-over)', async () => {
    vi.resetModules();
    const peek = await import('./task-manager-peek');
    const { t } = await import('../../lib/i18n/index.svelte');
    let on = true;
    peek.registerTaskManagerPeek({
      enabled: () => on, peek: async () => null, holds: () => true, viewHides: () => false, viewFilterOn: () => false, clearViewFilter: () => {},
    });
    expect(peek.taskManagerPeekOn()).toBe(true);
    on = false;
    expect(peek.taskManagerPeekOn()).toBe(false);
    expect(peek.taskManagerListHolds(3)).toBe(false);
    expect(await peek.peekTaskManagerItem('12', 3)).toBe(t('opscenter.cell.task_list.no_tm'));
  });
});

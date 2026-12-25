/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';

const h = vi.hoisted(() => ({
  open: vi.fn(async () => null),
  held: null as null | { state: string; placeholder?: boolean },
  filter: false,
  cleared: vi.fn(),
}));
vi.mock('../../../lib/modal', () => ({ openModal: h.open, openModalCount: () => 0 }));
vi.mock('../screens/OpenTask.svelte', () => ({
  inList: () => h.held !== null && !h.held.placeholder && h.held.state !== 'done',
  hiddenByView: () => h.held !== null && h.filter,
}));
vi.mock('../task-manager-view-filter.svelte', () => ({ viewFilterActive: () => h.filter, clearViewFilter: h.cleared }));

import { holdPeek } from './peek-active';
import { peekItem, registerPeek } from './peek';
import {
  clearTaskManagerViewFilter, peekTaskManagerItem, taskManagerListHolds, taskManagerViewFilterOn, taskManagerViewHides,
} from '../../sdk';
import { cplugEnablement } from '../../host/enablement.svelte';

cplugEnablement.enabled = { taskmanager: true }; // off on a new install (#3664); these cases are about a computer that has it on

afterEach(() => { h.open.mockClear(); h.cleared.mockClear(); h.held = null; h.filter = false; });

describe('the pop-over seam', () => {
  test('a second open closes the one that is up first', async () => {
    const closer = vi.fn();
    holdPeek(closer);
    await peekItem('7', 5);
    expect(closer).toHaveBeenCalledTimes(1);
    expect(h.open).toHaveBeenCalledTimes(1);
  });

  test('registerPeek fills the sdk seam: the pop-over opens through it', async () => {
    registerPeek();
    expect(await peekTaskManagerItem('7', 5)).toBeNull();
    expect(h.open).toHaveBeenCalledTimes(1);
  });

  test('registerPeek tells the door which tasks are rows of the list, which a filter hides, and clears the filter on request', () => {
    registerPeek();
    expect(taskManagerListHolds(5)).toBe(false);
    h.held = { state: 'done' };
    expect(taskManagerListHolds(5)).toBe(false); // an approved task is not a row
    h.held = { state: 'open', placeholder: true };
    expect(taskManagerListHolds(5)).toBe(false);
    h.held = { state: 'open' };
    expect(taskManagerListHolds(5)).toBe(true);
    expect(taskManagerViewHides(5)).toBe(false);
    h.filter = true;
    expect(taskManagerViewFilterOn()).toBe(true);
    expect(taskManagerViewHides(5)).toBe(true);
    clearTaskManagerViewFilter();
    expect(h.cleared).toHaveBeenCalledTimes(1);
  });
});

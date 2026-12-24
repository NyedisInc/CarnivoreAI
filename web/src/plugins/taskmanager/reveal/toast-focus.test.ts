/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const h = vi.hoisted(() => ({
  target: { list: '12', item: 2871, message: 9001 } as null | { list: string; item: number; message: number },
  filterOn: true,
  widget: null as HTMLElement | null,
  notice: '',
  reveal: vi.fn(),
  largeOpen: false,
  openLarge: vi.fn(),
}));
vi.mock('../../sdk', async (orig) => ({
  ...(await orig<object>()),
  authFetch: vi.fn(async () => { if (!h.target) throw new Error('404'); return h.target; }),
  mountedWidget: () => h.widget,
  revealInTaskManager: async (list: string, id: number, options: { clearFilter?: boolean }) => {
    h.reveal(list, id, options);
    if (options.clearFilter) h.filterOn = false;
    h.widget?.insertAdjacentHTML('beforeend', '<div data-task-manager-post="9001"></div>');
    return { outcome: 'shown', reason: null };
  },
}));
vi.mock('../../sdk/task-manager-peek', () => ({
  taskManagerViewFilterOn: () => h.filterOn,
  taskManagerViewHides: () => h.filterOn,
  clearTaskManagerViewFilter: () => { h.filterOn = false; },
}));
vi.mock('../../sdk/task-manager-large', () => ({ isTaskLargeViewOpen: () => h.largeOpen, openTaskLargeView: h.openLarge }));
vi.mock('../ask/ask-notice.svelte', () => ({ setNotice: (text: string) => { h.notice = text; } }));
import { openToastFocus } from './toast-focus';

const toast = { id: 't_1', session_id: 'ses_a', notify_type: 'plugin.notice' };

beforeEach(() => {
  document.body.innerHTML = '<div data-task-manager-all-cell></div>';
  h.widget = document.querySelector<HTMLElement>('[data-task-manager-all-cell]');
  h.target = { list: '12', item: 2871, message: 9001 };
  h.filterOn = true; h.notice = ''; h.largeOpen = false;
  h.reveal.mockClear(); h.openLarge.mockClear();
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => { document.body.innerHTML = ''; });

describe('openToastFocus', () => {
  test('a drawn widget whose filter hides the task: cleared, said, revealed, message scrolled to and pulsed', async () => {
    expect(await openToastFocus(toast)).toBe(true);
    expect(h.filterOn).toBe(false);
    expect(h.notice).toContain('cleared');
    expect(h.reveal).toHaveBeenCalledWith('12', 2871, { clearFilter: true });
    const post = document.querySelector<HTMLElement>('[data-task-manager-post="9001"]')!;
    expect(post.scrollIntoView).toHaveBeenCalled();
    expect(post.hasAttribute('data-task-manager-focused')).toBe(true);
  });

  test('no Task Manager on screen answers false so the session opens as today', async () => {
    h.widget = null;
    expect(await openToastFocus(toast)).toBe(false);
    expect(h.reveal).not.toHaveBeenCalled();
  });

  test('an unknown toast (the target read fails) answers false', async () => {
    h.target = null;
    expect(await openToastFocus(toast)).toBe(false);
  });

  test('the large view on screen takes the click', async () => {
    h.largeOpen = true;
    expect(await openToastFocus(toast)).toBe(true);
    expect(h.openLarge).toHaveBeenCalledWith('12', 2871, { tab: 'discussion', message: 9001 });
    expect(h.reveal).not.toHaveBeenCalled();
  });
});

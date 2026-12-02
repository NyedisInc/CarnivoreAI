import { describe, expect, it } from 'vitest';
import { reviewboardsTab } from './boards-tab';
import { reviewboardTab } from './board-tab';

describe('reviewboardsTab', () => {
  it('has a component body and no main view, rail action or pop-out', () => {
    expect('component' in reviewboardsTab.body).toBe(true);
    expect(reviewboardsTab.mainView).toBeUndefined();
    expect(reviewboardsTab.mainViewOnPhone).toBeUndefined();
    expect(reviewboardsTab.railAction).toBeUndefined();
    expect(reviewboardsTab.popout).not.toBe(true);
  });

  it('is its own tab beside the board page tab, with its own id and order, and is not remembered', () => {
    expect(reviewboardsTab.id).not.toBe(reviewboardTab.id);
    expect(reviewboardsTab.order).not.toBe(reviewboardTab.order);
    expect(reviewboardsTab.persist).toBe(false);
    expect(reviewboardsTab.focusOnAppear).toBe(false);
  });
});

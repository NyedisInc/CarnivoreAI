// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { beginArrivalHold, beginHoldForOpeningClick, endArrivalHold, holdThroughOpeningClick, HOLD_MS, PENDING_CAP_MS, SETTLE_MS } from './arrival-hold';

let row: HTMLElement;
let seen: string[];

function press(key: string, init: KeyboardEventInit = {}): boolean {
  seen.length = 0;
  row.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init }));
  return seen.includes(key);
}

beforeEach(() => {
  vi.useFakeTimers();
  document.body.innerHTML = '<div id="band"><div class="session-sidebar-row" tabindex="0" data-name="x"><input id="ed"></div></div>';
  row = document.querySelector('.session-sidebar-row') as HTMLElement;
  seen = [];
  document.addEventListener('keydown', (e) => seen.push(e.key));
});
afterEach(() => {
  endArrivalHold();
  vi.useRealTimers();
});

describe('arrival hold', () => {
  it('swallows g and p on a row while an arrival waits', () => {
    beginArrivalHold();
    expect(press('g')).toBe(false);
    expect(press('p')).toBe(false);
    expect(press('A', { shiftKey: true })).toBe(false);
  });

  it('gives the shortcuts back when the keyboard lands', () => {
    beginArrivalHold();
    endArrivalHold();
    expect(press('g')).toBe(true);
    expect(press('p')).toBe(true);
  });

  it('gives them back after the bound when no arrival follows', () => {
    beginArrivalHold();
    vi.advanceTimersByTime(HOLD_MS + 1);
    expect(press('g')).toBe(true);
  });

  it('leaves a keyboard user alone: no click, no hold', () => {
    expect(press('g')).toBe(true);
    expect(press('p')).toBe(true);
  });

  it('lets "/" through so the search box still opens during the hold', () => {
    beginArrivalHold();
    expect(press('/')).toBe(true);
  });

  it('leaves Enter, Space, Escape, arrows, F2 and modified keys alone during the hold', () => {
    beginArrivalHold();
    for (const key of ['Enter', ' ', 'Escape', 'ArrowDown', 'F2']) expect(press(key)).toBe(true);
    expect(press('p', { metaKey: true })).toBe(true);
    expect(press('p', { ctrlKey: true })).toBe(true);
    expect(press('p', { altKey: true })).toBe(true);
  });

  it('does not touch typing in a text field inside a row, or keys outside the sidebar', () => {
    beginArrivalHold();
    const input = document.getElementById('ed') as HTMLElement;
    seen.length = 0;
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', bubbles: true, cancelable: true }));
    expect(seen).toContain('g');
    seen.length = 0;
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', bubbles: true, cancelable: true }));
    expect(seen).toContain('g');
  });

  it('starts only for a click that is followed by an arrival (the open row hands its pane the keyboard, so it holds too)', () => {
    row.setAttribute('data-active', '1');
    beginHoldForOpeningClick(row);
    expect(press('g')).toBe(false);
    endArrivalHold();
    row.removeAttribute('data-active');
    row.setAttribute('data-asleep', '1');
    beginHoldForOpeningClick(row);
    expect(press('g')).toBe(true);
    row.removeAttribute('data-asleep');
    beginHoldForOpeningClick(row);
    expect(press('g')).toBe(false);
  });
});

describe('the hold ends by what happened (#3515)', () => {
  const slowSwitch = (): { work: () => Promise<void>; finish: () => void; fail: () => void } => {
    let done!: () => void;
    let broke!: (reason: Error) => void;
    const promise = new Promise<void>((resolve, reject) => { done = resolve; broke = reject; });
    return { work: () => promise, finish: done, fail: () => broke(new Error('refused')) };
  };

  it('keeps letters off the row while the click\'s own switch is pending, past the plain bound', async () => {
    const sw = slowSwitch();
    void holdThroughOpeningClick(row, sw.work);
    vi.advanceTimersByTime(HOLD_MS + 4000);
    expect(press('g')).toBe(false);
  });

  it('keeps the hold for the arrival window after the switch settles, then frees the row', async () => {
    const sw = slowSwitch();
    const done = holdThroughOpeningClick(row, sw.work);
    vi.advanceTimersByTime(HOLD_MS + 4000);
    sw.finish();
    await done;
    expect(press('g')).toBe(false);
    vi.advanceTimersByTime(SETTLE_MS + 1);
    expect(press('g')).toBe(true);
  });

  it('a switch that fails frees the row within the plain bound', async () => {
    const sw = slowSwitch();
    const done = holdThroughOpeningClick(row, sw.work);
    sw.fail();
    await done.catch(() => undefined);
    vi.advanceTimersByTime(HOLD_MS + 1);
    expect(press('g')).toBe(true);
  });

  it('a click that opens nothing frees the shortcuts within the plain bound', async () => {
    await holdThroughOpeningClick(row, async () => undefined);
    expect(press('g')).toBe(false);
    vi.advanceTimersByTime(HOLD_MS + 1);
    expect(press('g')).toBe(true);
  });

  it('the keyboard landing ends it at once, even with the switch still pending', () => {
    const sw = slowSwitch();
    void holdThroughOpeningClick(row, sw.work);
    endArrivalHold();
    expect(press('g')).toBe(true);
  });

  it('a row that is not a conversation to open starts no hold and still runs its work', async () => {
    row.setAttribute('data-asleep', '1');
    const ran = vi.fn(async () => undefined);
    await holdThroughOpeningClick(row, ran);
    expect(ran).toHaveBeenCalledOnce();
    expect(press('g')).toBe(true);
  });

  it('a switch that never answers cannot leave the row keys dead for good', () => {
    const sw = slowSwitch();
    void holdThroughOpeningClick(row, sw.work);
    vi.advanceTimersByTime(PENDING_CAP_MS + 1);
    expect(press('g')).toBe(true);
  });
});

describe('a second click and the owner moving on (#3515, review items 4 and 5)', () => {
  it('a second click on the same row while the first switch is slow does not shorten the first one\'s hold', async () => {
    let done!: () => void;
    const slow = new Promise<void>((resolve) => { done = resolve; });
    void holdThroughOpeningClick(row, () => slow);
    vi.advanceTimersByTime(500);
    await holdThroughOpeningClick(row, async () => undefined);
    vi.advanceTimersByTime(HOLD_MS + SETTLE_MS + 500);
    expect(press('g')).toBe(false);
    done();
    await slow;
    vi.advanceTimersByTime(SETTLE_MS + 1);
    expect(press('g')).toBe(true);
  });

  it('the hold covers every row, and ends once the owner focuses another row himself', () => {
    document.getElementById('band')!.insertAdjacentHTML('beforeend', '<div class="session-sidebar-row" tabindex="0" data-name="y"></div>');
    const other = document.querySelectorAll<HTMLElement>('.session-sidebar-row')[1]!;
    row.focus();
    beginHoldForOpeningClick(row);
    const pressOn = (el: HTMLElement): boolean => { seen.length = 0; el.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', bubbles: true, cancelable: true })); return seen.includes('g'); };
    expect(pressOn(other)).toBe(false);
    other.focus();
    expect(pressOn(other)).toBe(true);
  });

  it('ends once the owner clicks into a pane, but not when the clicked row itself is focused again', () => {
    const pane = document.createElement('textarea');
    document.body.append(pane);
    row.focus();
    beginHoldForOpeningClick(row);
    row.focus();
    expect(press('g')).toBe(false);
    pane.focus();
    expect(press('g')).toBe(true);
  });
});

import { afterEach, describe, expect, test } from 'vitest';
import { GLOBAL_NAME, inputFocus } from './input-focus.svelte';
import { activeTerminalSlot } from './active-terminal';
import { registerTabGroup, stepActiveTabs } from '../cells/terminal-group/tab-step';

afterEach(() => {
  inputFocus.unblock('terminal:ses_a');
  inputFocus.release(inputFocus.owner ?? '');
});

describe('block and unblock', () => {
  test('a blocked slot is refused even while nobody owns input', () => {
    inputFocus.block('terminal:ses_a');
    expect(inputFocus.owner).toBeNull();
    expect(inputFocus.permits('terminal:ses_a')).toBe(false);
    expect(inputFocus.permits('terminal:ses_b')).toBe(true);
  });

  test('blocking gives up an ownership the slot held', () => {
    inputFocus.claim('terminal:ses_a');
    inputFocus.block('terminal:ses_a');
    expect(inputFocus.owner).toBeNull();
  });

  test('a claim for a blocked slot never takes input, at the gesture', () => {
    inputFocus.claim('terminal:ses_b');
    inputFocus.block('terminal:ses_a');
    inputFocus.claim('terminal:ses_a');
    expect(inputFocus.owner).toBe('terminal:ses_b');
    expect(inputFocus.permits('terminal:ses_a')).toBe(false);
  });

  test('a claim for a blocked slot still SELECTS it: the notes, files and next-tab key follow the pane the owner is on', () => {
    inputFocus.claim('terminal:ses_b');
    inputFocus.release('terminal:ses_b');
    inputFocus.block('terminal:ses_a');
    inputFocus.claim('terminal:ses_a');
    expect(inputFocus.selected).toBe('terminal:ses_a');
    expect(inputFocus.owner).toBeNull();
    expect(inputFocus.permits('terminal:ses_a')).toBe(false);
    expect(activeTerminalSlot()).toBe('terminal:ses_a');
    const stepped: string[] = [];
    const drop = [
      registerTabGroup('terminal:ses_b', { tabs: () => ['terminal:ses_b', 'x'], active: () => 'terminal:ses_b', select: (t) => stepped.push(`b:${t}`) }),
      registerTabGroup('terminal:ses_a', { tabs: () => ['terminal:ses_a', 'y'], active: () => 'terminal:ses_a', select: (t) => stepped.push(`a:${t}`) }),
    ];
    stepActiveTabs(1);
    drop.forEach((d) => d());
    expect(stepped).toEqual(['a:y']);
    inputFocus.forget('terminal:ses_a');
  });

  test('unblocking lets the slot claim and write again', () => {
    inputFocus.block('terminal:ses_a');
    inputFocus.unblock('terminal:ses_a');
    inputFocus.claim('terminal:ses_a');
    expect(inputFocus.owner).toBe('terminal:ses_a');
    expect(inputFocus.permits('terminal:ses_a')).toBe(true);
  });

  test('the vanilla write gate reads the same answer through the window handle', () => {
    inputFocus.block('terminal:ses_a');
    const published = (globalThis as unknown as Record<string, { permits(id: string): boolean }>)[GLOBAL_NAME];
    expect(published?.permits('terminal:ses_a')).toBe(false);
  });

  test('two covers of one slot are counted: the slot stays blocked until both are gone', () => {
    inputFocus.block('terminal:ses_a');
    inputFocus.block('terminal:ses_a');
    inputFocus.unblock('terminal:ses_a');
    expect(inputFocus.permits('terminal:ses_a')).toBe(false);
    inputFocus.unblock('terminal:ses_a');
    expect(inputFocus.permits('terminal:ses_a')).toBe(true);
  });
});

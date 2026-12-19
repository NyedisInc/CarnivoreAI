import { describe, expect, it } from 'vitest';
import { runMarkName } from './marks';
import { markStatus, runStatusWord, statusWord } from './words';

describe('runStatusWord', () => {
  it('names a due slot that found both places taken as waiting, not starting', () => {
    expect(runStatusWord({ status: 'claimed', reason: 'two_runs_running' })).toBe(statusWord('waiting_for_place'));
    expect(runStatusWord({ status: 'claimed', reason: 'two_runs_running' })).not.toBe(statusWord('claimed'));
  });

  it('keeps a plain claimed run as starting and a skipped one as skipped', () => {
    expect(runStatusWord({ status: 'claimed', reason: null })).toBe(statusWord('claimed'));
    expect(runStatusWord({ status: 'skipped', reason: 'two_runs_running' })).toBe(statusWord('skipped'));
  });
});

it('a slot waiting for a place draws its own mark, not the running one and not the one that asks for the owner', () => {
  expect(runMarkName(markStatus({ status: 'claimed', reason: 'two_runs_running' }))).toBe('waiting_for_place');
  expect(markStatus({ status: 'claimed', reason: null })).toBe('claimed');
  expect(markStatus({ status: 'running', reason: null })).toBe('running');
});

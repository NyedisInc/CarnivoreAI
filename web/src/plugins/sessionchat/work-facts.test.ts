import { describe, expect, test } from 'vitest';
import { isLaunched, KIND_FAMILY, KIND_ICON, runFacts, stepSeconds } from './work-facts';
import { stepTime } from './format';
import type { StepEntry, StepProgress } from './steps.svelte';
import type { StepDetail, StepKind, StepSummary } from './step-types';

const ready = (kind: StepKind): StepEntry<StepSummary> => ({ status: 'ready', value: { id: 'x', available: true, kind, name: 'N', target: '', state: 'done', started: null, ended: null } });

describe('runFacts', () => {
  test('counts steps per family in a fixed order, and leaves empty families out', () => {
    const entries: Record<string, StepEntry<StepSummary>> = { a: ready('read'), b: ready('search'), c: ready('command'), d: ready('edit'), e: ready('write'), f: ready('skill') };
    const facts = runFacts(Object.keys(entries), (id) => entries[id], () => null);
    expect(facts.byFamily).toEqual([['run', 1], ['look', 2], ['change', 2], ['hand', 1]]);
    expect(runFacts(['a'], (id) => entries[id], () => null).byFamily).toEqual([['look', 1]]);
  });

  test('a step with no summary yet is reading; a failed read is unreadable; neither is counted', () => {
    const entries: Record<string, StepEntry<StepSummary> | undefined> = { a: undefined, b: { status: 'loading', value: null }, c: { status: 'failed', value: null }, d: ready('read') };
    const facts = runFacts(['a', 'b', 'c', 'd'], (id) => entries[id], () => null);
    expect(facts).toMatchObject({ total: 4, reading: 2, unreadable: 1, byFamily: [['look', 1]], failed: 0 });
  });

  test('failures and running steps are counted from the states known; a step with no state yet, an unknown or a stopped one is said nothing of', () => {
    const states: Record<string, StepProgress | null> = {
      a: { state: 'failed', started: null, ended: null }, b: { state: 'running', started: null, ended: null }, c: { state: 'done', started: null, ended: null },
      d: { state: 'unknown', started: null, ended: null }, e: { state: 'interrupted', started: null, ended: null }, f: null,
    };
    const facts = runFacts(Object.keys(states), () => ready('command'), (id) => states[id] ?? null);
    expect(facts).toMatchObject({ failed: 1, running: 1 });
  });

  test('every kind has a family and an icon', () => {
    const kinds = Object.keys(KIND_FAMILY) as StepKind[];
    expect(kinds).toHaveLength(13);
    expect(KIND_ICON.browser).toBe('browser');
    expect(KIND_ICON.browser).not.toBe(KIND_ICON.agent);
    expect(kinds.every((kind) => KIND_ICON[kind] !== undefined)).toBe(true);
  });
});

describe('stepSeconds and isLaunched', () => {
  test('the time of a step is its two stamps apart; missing or backwards stamps give null', () => {
    expect(stepSeconds({ started: '2026-12-11T10:00:00Z', ended: '2026-12-11T10:00:04.5Z' })).toBe(4.5);
    expect(stepSeconds({ started: '2026-12-11T10:00:00Z', ended: null })).toBeNull();
    expect(stepSeconds({ started: '2026-12-11T10:00:05Z', ended: '2026-12-11T10:00:00Z' })).toBeNull();
    expect(stepSeconds({ started: 'nope', ended: '2026-12-11T10:00:00Z' })).toBeNull();
  });

  test('only a done agent step started in the background is launched', () => {
    const agent = { id: 'a', thread: null };
    expect(isLaunched({ state: 'done', agent, input: { run_in_background: 'true' } })).toBe(true);
    expect(isLaunched({ state: 'done', agent, input: { run_in_background: 'false' } })).toBe(false);
    expect(isLaunched({ state: 'done', agent: null, input: { run_in_background: 'true' } })).toBe(false);
    expect(isLaunched({ state: 'running', agent, input: { run_in_background: 'true' } })).toBe(false);
  });
});

describe('stepTime', () => {
  test('short plain words: a decimal under ten seconds, whole seconds, then minutes', () => {
    expect([stepTime(0.4), stepTime(4.1), stepTime(52), stepTime(72), stepTime(null)]).toEqual(['0.4s', '4.1s', '52s', '1m 12s', '']);
  });
});

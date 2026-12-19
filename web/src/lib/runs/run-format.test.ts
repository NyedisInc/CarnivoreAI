/** @vitest-environment jsdom */
import { expect, test } from 'vitest';
import { isLive, outcomeTone, outcomeWord, runLength, runTitle, startedBy, TITLE_CHARS } from './run-format';
import { run } from './fixtures';

test('the title is the label, else the first non-empty command line, cut long', () => {
  expect(runTitle(run({ label: ' handoff ' }))).toBe('handoff');
  expect(runTitle(run({ label: null, command: '\n  make test  \nmake lint' }))).toBe('make test');
  const long = runTitle(run({ label: null, command: 'x'.repeat(200) }));
  expect(long.length).toBe(TITLE_CHARS);
  expect(long.endsWith('…')).toBe(true);
});

test('an exit names its code, the other outcomes name how they ended', () => {
  expect(outcomeWord(run({ outcome: 'exited', exit_code: 7 }))).toBe('exit 7');
  expect(outcomeWord(run({ outcome: 'running' }))).toBe('running');
  expect(outcomeWord(run({ outcome: 'stopped' }))).toBe('stopped');
  expect(outcomeWord(run({ outcome: 'gone' }))).toBe('lost');
  expect(outcomeWord(run({ outcome: 'failed' }))).toBe('did not start');
});

test('the tone: a clean exit ok, a bad exit or a failed start danger, a stop warn, live info', () => {
  expect(outcomeTone(run({ outcome: 'exited', exit_code: 0 }))).toBe('ok');
  expect(outcomeTone(run({ outcome: 'exited', exit_code: 2 }))).toBe('danger');
  expect(outcomeTone(run({ outcome: 'failed' }))).toBe('danger');
  expect(outcomeTone(run({ outcome: 'stopped' }))).toBe('warn');
  expect(outcomeTone(run({ outcome: 'gone' }))).toBe('warn');
  expect(outcomeTone(run({ outcome: 'running' }))).toBe('info');
});

test('who started it: you, or the plugin id', () => {
  expect(startedBy(run({ started_by: 'owner' }))).toBe('you');
  expect(startedBy(run({ started_by: 'plugin:handoff' }))).toBe('handoff');
});

test('the length of a live run runs to now, an ended one to its end', () => {
  expect(runLength(run({ started_at: 100, ended_at: null }), 165)).toBe('1m 5s');
  expect(runLength(run({ started_at: 100, ended_at: 104 }), 9999)).toBe('4s');
  expect(isLive(run({ outcome: 'running' }))).toBe(true);
  expect(isLive(run({ outcome: 'exited' }))).toBe(false);
});

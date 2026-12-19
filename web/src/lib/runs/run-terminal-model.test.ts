/** @vitest-environment jsdom */
import { expect, test } from 'vitest';
import { attachKey, plateFor, runSlot } from './run-terminal-model';
import { run } from './fixtures';

test('the slot is run:<id>, never terminal: (a hidden run must not become the files and notes scope)', () => {
  expect(runSlot('run_ab12')).toBe('run:run_ab12');
  expect(runSlot('run_ab12').startsWith('terminal:')).toBe(false);
});

test('the plate: unread, absent, live while attachable, ended once it is not', () => {
  expect(plateFor(null)).toBe('loading');
  expect(plateFor(undefined)).toBe('missing');
  expect(plateFor(run())).toBe('live');
  expect(plateFor(run({ attachable: false, outcome: 'exited', exit_code: 0 }))).toBe('ended');
  expect(plateFor(run({ attachable: true, session_id: null }))).toBe('ended');
});

test('the build key is the registration id alone, empty with nothing to attach to', () => {
  expect(attachKey(run())).toBe('ses_run00001');
  expect(attachKey(run({ outcome: 'exited', output_tail: 'new tail' }))).toBe('ses_run00001');
  expect(attachKey(run({ attachable: false }))).toBe('');
  expect(attachKey(null)).toBe('');
});

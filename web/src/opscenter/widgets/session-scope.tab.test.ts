import { expect, test } from 'vitest';
import { tabScopeFor } from './session-scope';

test('names the session and reads the row off the listing', () => {
  const rows = [{ session_row_id: 7, project_id: 4, session: { id: 'ses_1', working_dir: '/w' } }];
  expect(tabScopeFor(rows, 'ses_1')).toEqual({ sessionId: 'ses_1', rowId: 7, workingDir: '/w', projectId: 4 });
});

test('a terminal whose session is not known gets the empty scope, which is not null (null would mean "follow the page")', () => {
  expect(tabScopeFor([], '')).toEqual({ sessionId: '', rowId: null, workingDir: '', projectId: null });
});

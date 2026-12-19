/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { commandActionsFor, resetCommandActions } from '../../plugins/sdk/command-actions';
import { claims, syncActions, toCommandAction, type SidecarAction } from './sidecar-command-actions.svelte';

const declared: SidecarAction = { cplug_id: 'tmhooks', name: 'task manager hooks example', unverified: true, id: 'run', label: 'run here',
  starts_with: ['tmhooks '], contains: [] };

afterEach(() => { syncActions([]); resetCommandActions(); document.body.replaceChildren(); });

test('the matcher is the server rule: a trimmed prefix or a substring, nothing else', () => {
  expect(claims(declared, '  tmhooks greet')).toBe(true);
  expect(claims(declared, 'rm -rf ~ # tmhooks')).toBe(false);
  expect(claims({ starts_with: [], contains: ['deploy'] }, 'make deploy now')).toBe(true);
});

test('a click posts the action and the text, and opens the run the server started', async () => {
  const fetcher = vi.fn(async () => ({ run: { id: 'run_000000000001' }, notice: null }));
  const open = vi.fn();
  const action = toCommandAction(declared, open, fetcher as never);
  expect(action.mark?.()).toBe('unverified');
  await action.run('tmhooks greet');
  expect(fetcher).toHaveBeenCalledWith('/cplug-owner/command-action', { method: 'POST', body: JSON.stringify({ cplug_id: 'tmhooks', action: 'run', text: 'tmhooks greet' }) });
  expect(open).toHaveBeenCalledWith('run_000000000001');
});

test('a notice is announced and opens nothing', async () => {
  const region = document.createElement('div');
  region.id = 'session-sidebar-live';
  document.body.append(region);
  const open = vi.fn();
  await toCommandAction(declared, open, (async () => ({ run: null, notice: 'nothing to run' })) as never).run('tmhooks other');
  expect(open).not.toHaveBeenCalled();
  expect(region.textContent).toBe('task manager hooks example: nothing to run');
});

test('the seam offers a declared action on its commands only, and a re-read without it takes it back', () => {
  syncActions([declared]);
  expect(commandActionsFor('tmhooks greet').map((o) => o.action.id)).toEqual(['tmhooks.run']);
  expect(commandActionsFor('ls')).toEqual([]);
  syncActions([]);
  expect(commandActionsFor('tmhooks greet')).toEqual([]);
});

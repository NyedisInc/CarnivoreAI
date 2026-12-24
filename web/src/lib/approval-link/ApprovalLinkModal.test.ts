// @vitest-environment jsdom
import { flushSync, mount, tick, unmount } from 'svelte';
import { afterEach, expect, test, vi } from 'vitest';
import ApprovalLinkModal from './ApprovalLinkModal.svelte';
import type { LinkView } from './approval-link';

const view: LinkView = {
  approval_id: 'act_1', kind: 'delegate', agent: 'builder', target: null, project: 'app', question: 'run on "tower": make ...',
  body: '{\n  "command": "make && <img src=x onerror=alert(1)>"\n}', cut: true,
  display: { verb: 'run', object: 'job', name: 'tower', tone: 'confirm', consequences: [{ key: 'delegate_copy_setup', params: { folder: '~/app' } }], detail: [] },
  choices: [], multi_select: false, confirm_text: null,
};

vi.mock('./approval-link', () => ({ lookup: () => Promise.resolve(view), resolve: () => Promise.resolve({ resolved: true }) }));

const apps: ReturnType<typeof mount>[] = [];
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
});

test('the request is shown in full as text, with who asks and the cut mark', async () => {
  apps.push(mount(ApprovalLinkModal, { target: document.body, props: { token: 't'.repeat(24), close: () => {} } }));
  await tick();
  await Promise.resolve();
  flushSync();
  const body = document.querySelector('pre.al-body');
  expect(body?.textContent).toBe(view.body);
  expect(document.querySelector('pre.al-body img')).toBeNull();
  const text = document.body.textContent ?? '';
  expect(text).toContain('asked by builder');
  expect(text).toContain('setup steps run there first');
  expect(text).toContain('this text is cut short');
});

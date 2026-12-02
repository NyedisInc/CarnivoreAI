/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

vi.mock('../../opscenter/api/auth.svelte', () => ({
  auth: { state: 'signed-in' }, initAuth: async () => {}, ApiError: class extends Error {},
  authFetch: async (path: string) => (path === '/approvals' ? { items: [] } : []),
}));
const jump = vi.hoisted(() => vi.fn());
vi.mock('./mount-approvals.svelte', () => ({ jumpToApproval: jump }));
const close = vi.hoisted(() => vi.fn());
vi.mock('../sidebar-widgets/flyout.svelte', () => ({ activeFlyout: () => 'core.questions', closeFlyout: close }));

import ApprovalCard from './ApprovalCard.svelte';
import DrawerQuestions from '../drawer-tabs/DrawerQuestions.svelte';
import { approvals } from './approvals.svelte';
import { setLocale } from '../i18n/index.svelte';
import type { ApprovalItem } from './approvals-model';

setLocale('en');
const apps: ReturnType<typeof mount>[] = [];
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
  approvals.items = [];
  jump.mockClear();
  close.mockClear();
});

const PLUGIN: ApprovalItem = {
  id: 'plg:flow:3430', source: 'waiting', host: 'local', session_id: '', kind: 'plugin_approval', title: 'flow',
  reason: 'code_changed', target: '#plugins/flow/permissions',
};
const TRUST: ApprovalItem = {
  id: 'dlg:ses_3430:t', source: 'dialog', host: 'local', session_id: 'ses_3430', session_name: 'omega', project: 'shelving',
  family: 'claude', kind: 'folder_trust', startup_kind: 'trust', fingerprint: 'b'.repeat(64),
  question: 'Is this a project you trust?', body: 'Accessing workspace:\n/tmp/x',
  rows: [{ label: 'No, exit', role: 'option' }, { label: 'Yes, I trust this folder', role: 'option' }],
};

function draw(item: ApprovalItem, onJump: (i: ApprovalItem) => void = () => {}): HTMLElement {
  const target = document.createElement('div');
  document.body.appendChild(target);
  apps.push(mount(ApprovalCard, { target, props: { item, onJump, foldable: true } }));
  flushSync();
  return target;
}

describe('a waiting item in the questions slide-out', () => {
  test('a click on its head goes to its page', () => {
    const onJump = vi.fn();
    const card = draw(PLUGIN, onJump);
    card.querySelector<HTMLButtonElement>('[data-qc-toggle]')!.click();
    flushSync();
    expect(onJump).toHaveBeenCalledTimes(1);
    expect(onJump.mock.calls[0]![0].id).toBe(PLUGIN.id);
  });

  test('the flyout closes when its cell jumps', () => {
    approvals.items = [PLUGIN];
    const target = document.createElement('div');
    document.body.appendChild(target);
    apps.push(mount(DrawerQuestions, { target }));
    flushSync();
    target.querySelector<HTMLButtonElement>('[data-qc-toggle]')!.click();
    flushSync();
    expect(jump).toHaveBeenCalledTimes(1);
    expect(close).toHaveBeenCalledTimes(1);
  });
});

describe('a folded card that has a target', () => {
  test('shows its open button in the head row, always drawn', () => {
    const card = draw(TRUST);
    card.querySelector<HTMLButtonElement>('[data-qc-toggle]')!.click();
    flushSync();
    expect(card.querySelector('[data-qc-toggle]')?.getAttribute('aria-expanded')).toBe('false');
    const open = card.querySelector<HTMLButtonElement>('[data-qc-head-open] [data-ap-jump]');
    expect(open).not.toBeNull();
  });

  test('that button opens the card\'s place and does not unfold it', () => {
    const onJump = vi.fn();
    const card = draw({ ...TRUST, id: 'dlg:ses_3430:own' }, onJump);
    card.querySelector<HTMLButtonElement>('[data-qc-toggle]')!.click();
    flushSync();
    card.querySelector<HTMLButtonElement>('[data-qc-head-open] [data-ap-jump]')!.click();
    flushSync();
    expect(onJump).toHaveBeenCalledTimes(1);
    expect(card.querySelector('[data-qc-toggle]')?.getAttribute('aria-expanded')).toBe('false');
  });
});

describe('a card answered in place', () => {
  test('keeps its fold toggle on the head', () => {
    const card = draw({ ...TRUST, id: 'dlg:ses_3430:keep' });
    const toggle = card.querySelector<HTMLButtonElement>('[data-qc-toggle]')!;
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    toggle.click();
    flushSync();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });
});

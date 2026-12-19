/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

let reply: { items: unknown[] } = { items: [] };
const calls: { path: string; method: string; body?: string }[] = [];

vi.mock('../../opscenter/api/auth.svelte', () => ({
  auth: { state: 'signed-in' },
  initAuth: async () => {},
  ApiError: class ApiError extends Error {},
  authFetch: async (path: string, init?: { method?: string; body?: string }) => {
    calls.push({ path, method: init?.method ?? 'GET', body: init?.body });
    return path === '/approvals' ? reply : { ok: true };
  },
}));

import QuestionModal from './QuestionModal.svelte';
import { approvals, refreshApprovals } from './approvals.svelte';
import { setLocale } from '../i18n/index.svelte';
import type { ApprovalItem } from './approvals-model';

setLocale('en');

const apps: ReturnType<typeof mount>[] = [];

afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
  reply = { items: [] };
  calls.length = 0;
  approvals.items = [];
  approvals.status = 'idle';
});

const FP = 'a'.repeat(64);
const ITEM: ApprovalItem = {
  id: 'rq:ses_1:aaaaaaaaaaaaaaaa',
  source: 'response_question',
  host: 'local',
  session_id: 'ses_1',
  session_name: 'AlphaBot (Home)',
  project: 'Home',
  family: 'claude',
  kind: 'decision',
  fingerprint: FP,
  question: '1. Say yes or no to the NAS writes.\n2. Say "go" once ready.',
  body: 'Full response context here.\n\n1. Say yes or no to the NAS writes.\n2. Say "go" once ready.',
};

describe('response_question card', () => {
  test('renders ask text, sends reply via /response-question/reply, and dismisses via /response-question/dismiss', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    apps.push(mount(QuestionModal, { target, props: { onClose: () => {}, onJump: () => {} } }));
    flushSync();

    reply = { items: [ITEM] };
    await refreshApprovals();
    await tick();

    const card = target.querySelector<HTMLElement>(`[data-approval-card="${ITEM.id}"]`);
    expect(card).not.toBeNull();
    expect(card?.dataset.source).toBe('response_question');
    expect(card?.querySelector('.ap-question')?.textContent).toContain('Say yes or no to the NAS writes');

    const input = card?.querySelector<HTMLInputElement>('[data-response-question-reply] input');
    expect(input).not.toBeNull();
    input!.value = 'yes to NAS, go';
    input!.dispatchEvent(new Event('input', { bubbles: true }));
    await tick();

    calls.length = 0;
    const form = card?.querySelector<HTMLFormElement>('[data-response-question-reply]');
    form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      expect(calls.some((c) => c.method === 'POST')).toBe(true);
    });
    await vi.waitFor(() => {
      expect(target.querySelector<HTMLButtonElement>('[data-response-question-dismiss]')?.disabled).toBe(false);
    });

    const post = calls.find((c) => c.method === 'POST');
    expect(post?.path).toBe('/sessions/ses_1/response-question/reply');
    expect(JSON.parse(post?.body ?? '{}')).toEqual({ fingerprint: FP, text: 'yes to NAS, go' });

    calls.length = 0;
    const dismissBtn = target.querySelector<HTMLButtonElement>('[data-response-question-dismiss]');
    expect(dismissBtn).not.toBeNull();
    dismissBtn?.click();
    await vi.waitFor(() => {
      expect(calls.some((c) => c.method === 'POST')).toBe(true);
    });

    const dis = calls.find((c) => c.method === 'POST');
    expect(dis?.path).toBe('/sessions/ses_1/response-question/dismiss');
    expect(JSON.parse(dis?.body ?? '{}')).toEqual({ fingerprint: FP });
  });
});

/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import AlertPanel from './AlertPanel.svelte';
import { refreshAlerts } from './alerts.svelte';
import type { AppAlert } from './alerts-model';

const UPDATE = {
  id: 'update_codex', label_key: 'app_alert.action.update_codex', done_key: 'app_alert.action.update_codex.done',
  done_keys: { current: 'app_alert.action.update_codex.current' }, method: 'POST',
  route: '/agents/codex/update',
  refusals: { codex_update_failed: 'app_alert.codex_update.failed', codex_update_running: 'app_alert.codex_update.running' },
};

function available(): AppAlert {
  return {
    id: 9, key: 'self_check.codex_update.0.174.0', source: 'self_check', severity: 'info', title_key: 'app_alert.self_check.codex_update.title',
    params: { version: '0.174.0', installed: '0.173.0' }, detail_key: 'app_alert.self_check.codex_update.detail', state: 'active',
    sticky: false, auto_resolve: true, first_seen: '2026-12-04T07:00:00+00:00', last_seen: '2026-12-04T07:00:00+00:00', count: 1,
    resolved_at: null, dismissed_at: null, snoozed_until: null, actions: [UPDATE], source_label_key: 'app_alert.source.self_check',
    source_icon: 'wrench', source_name: 'codex', kind: 'fyi',
  } as AppAlert;
}

let posts: string[] = [];
let failure = false;
let outcome = 'updated';
let mounted: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  document.body.innerHTML = '<div id="host"></div>';
  posts = [];
  failure = false;
  outcome = 'updated';
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      posts.push(String(url));
      return failure
        ? new Response(JSON.stringify({ detail: { code: 'codex_update_failed', detail: 'boom' } }), { status: 502 })
        : new Response(JSON.stringify({ outcome }), { status: 200 });
    }
    return new Response(JSON.stringify({ alerts: [available()], counts: { error: 0, warn: 0, info: 1 }, sources: [] }), { status: 200 });
  }));
});

afterEach(() => {
  if (mounted) unmount(mounted);
  mounted = null;
  vi.unstubAllGlobals();
});

async function pressUpdate(): Promise<string> {
  await refreshAlerts();
  mounted = mount(AlertPanel, { target: document.getElementById('host')!, props: { onClose: () => {} } });
  flushSync();
  (document.querySelector('[data-app-alert-action="update_codex"]') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(posts.length).toBe(1));
  await new Promise((r) => setTimeout(r, 30));
  flushSync();
  return document.querySelector('[data-app-alert-row="9"]')?.textContent ?? '';
}

test('the button posts to the update route and the done line warns that open sessions keep the old version', async () => {
  const row = await pressUpdate();
  expect(posts).toEqual(['/api/v1/agents/codex/update']);
  expect(row).toContain('codex updated and its helpers checked');
});

test('a failed update shows the refusal sentence and no done line', async () => {
  failure = true;
  const row = await pressUpdate();
  expect(row).toContain('the codex update did not finish');
  expect(row).not.toContain('codex updated and its helpers checked');
});

test('an update that found nothing to install says so and never asks to restart sessions', async () => {
  outcome = 'current';
  const row = await pressUpdate();
  expect(row).toContain('already the newest version');
  expect(row).not.toContain('codex updated and its helpers checked');
});

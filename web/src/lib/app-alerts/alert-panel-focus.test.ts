/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const h = vi.hoisted(() => ({ focusedAtOpen: null as null | Element }));
vi.mock('../attention-kinds/read.svelte', () => ({
  startAttentionSources: () => {},
  bellRows: () => [{ key: 'row:1', source: 'link', kindId: 'waiting', severity: 'warn', what: 'a question', target: { source: 'link', href: '#' } }],
  bellBadge: () => ({ count: 1, severity: 'warn' }),
}));
vi.mock('../attention-kinds/open', () => ({
  openAttention: async () => { h.focusedAtOpen = document.activeElement; return { failedKey: '', failedText: '' }; },
}));

import AlertPanel from './AlertPanel.svelte';

let app: ReturnType<typeof mount> | null = null;
afterEach(async () => {
  if (app) await unmount(app);
  app = null;
  document.body.innerHTML = '';
});

test('the bell key has focus when the row opens its place, so the pop-over gives focus back to it', async () => {
  document.body.innerHTML = '<button id="bell" aria-controls="app-alerts-panel"></button><div id="host"></div>';
  const onClose = vi.fn();
  app = mount(AlertPanel, { target: document.getElementById('host')!, props: { onClose } });
  flushSync();
  const row = document.querySelector<HTMLElement>('[data-bell-row]')!;
  row.focus();
  row.click();
  await vi.waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(h.focusedAtOpen).toBe(document.getElementById('bell'));
});

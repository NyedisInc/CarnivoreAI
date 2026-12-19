/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const gate = vi.hoisted(() => ({ row: undefined as { enabled: boolean } | undefined }));
const acquired = vi.hoisted(() => vi.fn());
vi.mock('../../sdk', async (original) => ({ ...(await original<typeof import('../../sdk')>()), cplugRow: (id: string) => (id === 'sessionchat' ? gate.row : undefined) }));
vi.mock('../registry.svelte', async (original) => ({
  ...(await original<typeof import('../registry.svelte')>()),
  acquireChat: (session: string) => { acquired(session); return null; },
  releaseChat: () => {},
}));
vi.mock('../../../opscenter/shell/frame-header.svelte', async (original) => {
  const real = await original<typeof import('../../../opscenter/shell/frame-header.svelte')>();
  return { ...real, useFrameHeader: () => ({ hostId: 'chat-host', takesBars: false }) };
});

import Cell from './Cell.svelte';
import { metaFor } from '../../../opscenter/engine/meta';

let host: HTMLElement;
let app: ReturnType<typeof mount> | null = null;

async function draw(): Promise<void> {
  app = mount(Cell, { target: host, props: { width: 480, height: 400, meta: metaFor('sessionchat'), instance: 'sessionchat-1', scope: { sessionId: 'ses_1' } } as never });
  flushSync();
  await tick();
}

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  acquired.mockClear();
  gate.row = undefined;
});
afterEach(() => {
  if (app) unmount(app, { outro: false });
  app = null;
  host.remove();
});

describe('the session chat widget and the feature switch', () => {
  test('known off: no store is acquired and the body says the feature is off', async () => {
    gate.row = { enabled: false };
    await draw();
    expect(acquired).not.toHaveBeenCalled();
    expect(host.textContent).toContain('session chat is off');
  });

  test('on: the store of the session is acquired', async () => {
    gate.row = { enabled: true };
    await draw();
    expect(acquired).toHaveBeenCalledWith('ses_1');
  });

  test('not read yet: the answer is not taken as off, the store is acquired', async () => {
    await draw();
    expect(acquired).toHaveBeenCalledWith('ses_1');
  });
});

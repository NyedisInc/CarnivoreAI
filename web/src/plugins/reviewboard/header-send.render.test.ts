/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { boardAnswer, revision } from './fixtures';

const api = vi.hoisted(() => ({
  fetchBoard: vi.fn(), fetchBoards: vi.fn(), rescan: vi.fn(), mintTicket: vi.fn(), clearScratch: vi.fn(),
  fetchDraft: vi.fn(), saveDraft: vi.fn(), deleteDraft: vi.fn(), sendRoundKept: vi.fn(), resendRound: vi.fn(), relinkTask: vi.fn(), fetchTasks: vi.fn(),
  savePayloadDraft: vi.fn(), sendLiveKept: vi.fn(),
  fetchAttachments: vi.fn(async (slug: string) => ({ slug, attachments: [] })), fetchAttachmentBlob: vi.fn(),
}));
vi.mock('./board-api', () => api);
vi.mock('../../lib/resource-push/boot', () => ({ resourcePush: () => ({ pushOrPoll: () => () => {}, onChange: () => () => {}, isLive: () => true }) }));

import BoardScreen from './BoardScreen.svelte';

let app: ReturnType<typeof mount> | null = null;
const DRAFT = { rev: 1, revision: 'r3', answers: [{ prompt: 'layout', option: 'a' }], anchor_notes: [], note: '', client_round_id: '00000000-0000-4000-8000-000000000009' };

async function settle(): Promise<void> {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
    await tick();
    flushSync();
  }
}
async function open(): Promise<void> {
  window.history.replaceState(null, '', '/static/popout.html?tab=reviewboard&board=20261013-bottom-bar');
  app = mount(BoardScreen, { target: document.body });
  await settle();
}
const key = (): HTMLButtonElement | null => document.querySelector('[data-header-send]');

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe(): void {} unobserve(): void {} disconnect(): void {} });
  api.fetchBoard.mockResolvedValue(boardAnswer());
  api.fetchBoards.mockResolvedValue({ boards: [] });
  api.fetchDraft.mockResolvedValue(null);
  api.fetchTasks.mockResolvedValue([]);
  api.mintTicket.mockImplementation(async (_s: string, r: string, v: string) => ({ url: `/v/${r}-${v}`, expires_in: 3600, view: v }));
});

afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe('the header send key', () => {
  it('is the last thing in the strip, after the tools, and reads send', async () => {
    await open();
    const strip = document.querySelector('[data-board-strip]')!;
    expect(key()).not.toBeNull();
    expect(strip.lastElementChild).toBe(key());
    expect(key()!.textContent!.trim()).toBe('send');
  });

  it('is disabled while the draft is empty and enabled once it holds an answer', async () => {
    await open();
    expect(key()!.disabled).toBe(true);
    await vi.waitFor(() => {});
    if (app) unmount(app);
    document.body.innerHTML = '';
    api.fetchDraft.mockResolvedValue(DRAFT);
    await open();
    expect(key()!.disabled).toBe(false);
  });

  it('sends the same draft through the same path as the tray', async () => {
    api.fetchDraft.mockResolvedValue(DRAFT);
    api.sendRoundKept.mockResolvedValue({ delivery: { state: 'posted' }, tell: 'queued' });
    await open();
    key()!.click();
    await settle();
    expect(api.sendRoundKept).toHaveBeenCalledTimes(1);
    expect(api.sendRoundKept.mock.calls[0]?.[0]).toBe('20261013-bottom-bar');
  });

  it('says what the send did beside the key while the prompts tray is folded', async () => {
    api.fetchDraft.mockResolvedValue(DRAFT);
    api.sendRoundKept.mockResolvedValue({ delivery: { state: 'posted' }, tell: 'queued' });
    await open();
    expect(document.querySelector('[data-tray]')).toBeNull();
    key()!.click();
    await settle();
    expect(document.querySelector('[data-board-strip] [data-confirm]')).not.toBeNull();
  });

  it('says the send failed beside the key while the tray is folded', async () => {
    api.fetchDraft.mockResolvedValue(DRAFT);
    api.sendRoundKept.mockRejectedValue(new Error('boom'));
    await open();
    key()!.click();
    await settle();
    expect(document.querySelector('[data-tray]')).toBeNull();
    expect(document.querySelector('[data-board-strip] [data-send-failed]')).not.toBeNull();
    expect(key()).toBe(document.querySelector('[data-board-strip]')!.lastElementChild);
  });

  it('is absent on a payload board, whose own header already has a send', async () => {
    api.fetchBoard.mockResolvedValue(boardAnswer({ revisions: [revision(1), revision(2), revision(3, { prompts: [], anchors: [], payload_mode: true })] }));
    await open();
    expect(key()).toBeNull();
    expect(document.querySelector('[data-payload-send]')).not.toBeNull();
  });

  it('is absent on a revision that is not the newest', async () => {
    api.fetchDraft.mockResolvedValue(DRAFT);
    window.history.replaceState(null, '', '/static/popout.html?tab=reviewboard&board=20261013-bottom-bar&rev=r1');
    app = mount(BoardScreen, { target: document.body });
    await settle();
    expect(key()).toBeNull();
  });
});

import { flushSync, mount } from 'svelte';
import ChatScreen from '../ChatScreen.svelte';
import { ChatStore } from '../store.svelte';
import { FakeApi, FakeFeed, UUID, cursorAt, frame, page, state } from './chat';
import type { OpenState } from '../open-state';
import type { StepDetail } from '../step-types';
import type { TimelineEvent } from '../types';

export const settle = async (): Promise<void> => {
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
};
export const det = (id: string, over: Partial<StepDetail> = {}): StepDetail => ({
  session_uuid: UUID, id, available: true, kind: 'command', name: 'Bash', target: 'ls', started: null, ended: null, state: 'done', failed: false,
  input: { command: 'ls' }, input_truncated: false, input_chars: 2, result: { text: 'ok', truncated: false, chars: 2 }, error: null, agent: null, ...over,
});

export interface Drawn { target: HTMLElement; store: ChatStore; api: FakeApi; feed: FakeFeed; app: ReturnType<typeof mount> }
export async function draw(events: TimelineEvent[], setup: (api: FakeApi) => void = () => {}, next = 100, row?: () => { activity_status: string }, opened?: OpenState): Promise<Drawn> {
  const api = new FakeApi();
  api.newest = page(events, { next: cursorAt(next) });
  api.stateAnswer = state(next);
  setup(api);
  const feed = new FakeFeed();
  const store = new ChatStore('ses_1', { api, feed, row } as never);
  store.start();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ChatScreen, { target, props: { store, level: 'work', ...(opened ? { opened } : {}) } });
  await settle();
  return { target, store, api, feed, app };
}
export const push = async (d: Drawn, seq: number, events: TimelineEvent[], offset: number): Promise<void> => {
  d.api.forward = [page(events, { next: cursorAt(offset) })];
  d.feed.push(frame(seq, offset));
  await settle();
};
export const strip = (t: HTMLElement): HTMLButtonElement | null => t.querySelector('.sc-wk-sum');
export const rows = (t: HTMLElement): HTMLButtonElement[] => [...t.querySelectorAll<HTMLButtonElement>('.sc-wk-row[data-sc-step-state="ready"]')];


import { sessionRow } from '../sdk';
import { httpApi } from './api';
import { pageFeed } from './feed';
import { ChatStore, type ChatDeps } from './store.svelte';

interface Held {
  store: ChatStore;
  users: number;
}

const held = new Map<string, Held>();
let override: ChatDeps | null = null;

export function chatDeps(): ChatDeps {
  return override ?? { api: httpApi, feed: pageFeed(), row: sessionRow };
}

export function acquireChat(session: string): ChatStore {
  const found = held.get(session);
  if (found) {
    found.users += 1;
    return found.store;
  }
  const store = new ChatStore(session, chatDeps());
  held.set(session, { store, users: 1 });
  store.start();
  return store;
}

export function releaseChat(session: string): void {
  const found = held.get(session);
  if (!found) return;
  found.users -= 1;
  if (found.users > 0) return;
  held.delete(session);
  found.store.dispose();
}

export function setChatDeps(next: ChatDeps | null): void {
  override = next;
}

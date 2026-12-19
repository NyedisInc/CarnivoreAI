import { untrack } from 'svelte';
import { acquireChat, releaseChat } from './registry.svelte';
import type { ChatStore, ChatViewer } from './store.svelte';

export interface ChatStoreHandle {
  readonly store: ChatStore | null;
}

export function useChatStore(session: () => string, visible: () => boolean): ChatStoreHandle {
  let store = $state.raw<ChatStore | null>(null);
  let viewer = $state.raw<ChatViewer | null>(null);
  $effect(() => {
    const id = session();
    if (!id) {
      store = null;
      return;
    }
    store = untrack(() => acquireChat(id));
    return () => releaseChat(id);
  });
  $effect(() => {
    const current = store;
    const mine = current ? untrack(() => current.addViewer()) : null;
    viewer = mine;
    return () => untrack(() => mine?.release());
  });
  $effect(() => {
    const mine = viewer;
    const shown = visible();
    untrack(() => mine?.setVisible(shown));
  });
  return { get store() { return store; } };
}
